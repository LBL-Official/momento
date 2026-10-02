//! Replay-only WAL: hash-chain integrity, deterministic recovery, single writer.
//! fsync precedes state publication. Not an exchange order dispatcher.
use super::Envelope;
use momento_strategy_nba::live_v1::{Action, Engine};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{File, OpenOptions};
use std::io::{BufRead, Write};
use std::path::Path;
#[derive(Serialize, Deserialize)]
struct Row {
    seq: u64,
    previous: String,
    policy_hash: String,
    #[serde(default)]
    config_hash: String,
    event: Envelope,
    actions: Vec<Action>,
    hash: String,
}
fn digest(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}
fn row_hash(r: &Row) -> Result<String, String> {
    serde_json::to_vec(&(
        r.seq,
        &r.previous,
        &r.policy_hash,
        &r.config_hash,
        &r.event,
        &r.actions,
    ))
    .map(|v| digest(&v))
    .map_err(|e| e.to_string())
}
/// Injected durable-write failures for fault testing. `None` in production use.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum CommitFault {
    /// write() fails (disk full): nothing reaches the file.
    WriteFails,
    /// Bytes are written but fsync fails: durability unknown.
    FsyncFails,
    /// Process dies mid-write: only this many bytes of the row reach the file.
    TornAfter(usize),
}

#[derive(Clone, Copy, Debug, Default)]
pub struct Timing {
    pub apply_us: u64,
    pub commit_us: u64,
}

/// Committed rows as (seq, event, actions). The log's integrity is verified by `open`; this is a
/// plain read for evidence packages.
pub fn read_rows(dir: &Path) -> Result<Vec<(u64, Envelope, Vec<Action>)>, String> {
    let bytes = match std::fs::read(dir.join("replay.jsonl")) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Vec::new()),
        Err(e) => return Err(e.to_string()),
    };
    let mut out = Vec::new();
    for line in bytes.split(|b| *b == b'\n').filter(|l| !l.is_empty()) {
        let row: Row = serde_json::from_slice(line).map_err(|e| format!("WAL_ROW:{e}"))?;
        out.push((row.seq, row.event, row.actions));
    }
    Ok(out)
}

pub struct ReplayLog {
    _lease: crate::lease::Lease,
    file: File,
    state: Engine,
    seq: u64,
    previous: String,
    policy_hash: String,
    config_hash: String,
    healthy: bool,
    last_ms: Option<i64>,
    /// Bytes of an uncommitted partial row removed at open (crash during commit).
    pub repaired_tail_bytes: usize,
    pub fault: Option<CommitFault>,
    pub last_timing: Timing,
}
impl ReplayLog {
    pub fn open(dir: &Path, initial: Engine) -> Result<Self, String> {
        Self::open_with_config(dir, initial, "")
    }
    pub fn open_with_config(
        dir: &Path,
        mut initial: Engine,
        config_hash: &str,
    ) -> Result<Self, String> {
        std::fs::create_dir_all(dir).map_err(|e| e.to_string())?;
        let lease = crate::lease::Lease::acquire(dir)?;
        let policy_hash = digest(&serde_json::to_vec(&initial.policy).map_err(|e| e.to_string())?);
        let path = dir.join("replay.jsonl");
        let mut seq = 0;
        let mut previous = String::new();
        let mut last_ms = None;
        let mut repaired_tail_bytes = 0usize;
        if path.exists() {
            let mut bytes = std::fs::read(&path).map_err(|e| e.to_string())?;
            if !bytes.is_empty() && bytes.last() != Some(&b'\n') {
                // A row is written and fsynced before its state is published, so a partial final
                // row was never acted on. Remove exactly that tail; everything before it is
                // still hash-verified below.
                let keep = bytes.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
                repaired_tail_bytes = bytes.len() - keep;
                bytes.truncate(keep);
                let f = OpenOptions::new()
                    .write(true)
                    .open(&path)
                    .map_err(|e| e.to_string())?;
                f.set_len(keep as u64).map_err(|e| e.to_string())?;
                f.sync_all().map_err(|e| e.to_string())?;
            }
            for line in std::io::BufReader::new(bytes.as_slice()).lines() {
                let row: Row = serde_json::from_str(&line.map_err(|e| e.to_string())?)
                    .map_err(|e| e.to_string())?;
                if row.seq != seq + 1
                    || row.previous != previous
                    || row.policy_hash != policy_hash
                    || row.config_hash != config_hash
                    || row.hash != row_hash(&row)?
                    || last_ms.is_some_and(|last| row.event.at_ms < last)
                {
                    return Err("WAL_INTEGRITY_FAILURE".into());
                }
                let actions = initial.apply(row.event.at_ms, row.event.input.clone())?;
                if serde_json::to_value(&actions).unwrap()
                    != serde_json::to_value(&row.actions).unwrap()
                {
                    return Err("REPLAY_DIVERGENCE".into());
                }
                seq = row.seq;
                previous = row.hash;
                last_ms = Some(row.event.at_ms);
            }
        }
        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
            .map_err(|e| e.to_string())?;
        file.sync_all().map_err(|e| e.to_string())?;
        File::open(dir)
            .and_then(|f| f.sync_all())
            .map_err(|e| e.to_string())?;
        Ok(Self {
            _lease: lease,
            file,
            state: initial,
            seq,
            previous,
            policy_hash,
            config_hash: config_hash.to_string(),
            healthy: true,
            last_ms,
            repaired_tail_bytes,
            fault: None,
            last_timing: Timing::default(),
        })
    }
    pub fn engine(&self) -> &Engine {
        &self.state
    }
    pub fn seq(&self) -> u64 {
        self.seq
    }
    pub fn is_healthy(&self) -> bool {
        self.healthy
    }
    pub fn apply(&mut self, event: Envelope) -> Result<Vec<Action>, String> {
        if !self.healthy {
            return Err("WAL_UNHEALTHY_REOPEN_REQUIRED".into());
        }
        if self.last_ms.is_some_and(|last| event.at_ms < last) {
            return Err("EVENT_TIME_REGRESSION".into());
        }
        let t0 = std::time::Instant::now();
        let mut next = self.state.clone();
        let actions = next.apply(event.at_ms, event.input.clone())?;
        let mut row = Row {
            seq: self.seq.checked_add(1).ok_or("SEQUENCE_OVERFLOW")?,
            previous: self.previous.clone(),
            policy_hash: self.policy_hash.clone(),
            config_hash: self.config_hash.clone(),
            event,
            actions: actions.clone(),
            hash: String::new(),
        };
        row.hash = row_hash(&row)?;
        let mut bytes = serde_json::to_vec(&row).map_err(|e| e.to_string())?;
        bytes.push(b'\n');
        let apply_us = t0.elapsed().as_micros() as u64;
        let t1 = std::time::Instant::now();
        let written = match self.fault.take() {
            Some(CommitFault::WriteFails) => Err(std::io::Error::other("injected: no space left")),
            Some(CommitFault::TornAfter(n)) => self
                .file
                .write_all(&bytes[..n.min(bytes.len().saturating_sub(1))])
                .and_then(|_| Err(std::io::Error::other("injected: process died mid-write"))),
            Some(CommitFault::FsyncFails) => self
                .file
                .write_all(&bytes)
                .and_then(|_| Err(std::io::Error::other("injected: fsync failed"))),
            None => self
                .file
                .write_all(&bytes)
                .and_then(|_| self.file.sync_all()),
        };
        if let Err(e) = written {
            self.healthy = false;
            return Err(format!("WAL_COMMIT_FAILED:{e}"));
        }
        self.last_timing = Timing {
            apply_us,
            commit_us: t1.elapsed().as_micros() as u64,
        };
        self.state = next;
        self.seq = row.seq;
        self.previous = row.hash;
        self.last_ms = Some(row.event.at_ms);
        Ok(actions)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::{
        BalancePrecision, FeeModel, FeeType,
        live_v1::{Input, Policy},
    };
    fn engine() -> Engine {
        Engine::new(
            Policy {
                quote_max_age_ms: 1000,
                sports_max_age_ms: 1000,
                entry_reprice_ms: 1000,
                emergency_start_cents: None,
                emergency_floor_cents: None,
                fee_model: FeeModel::new(FeeType::Quadratic, 1000, BalancePrecision::Cent),
                fee_version: "fixture".into(),
            },
            0,
        )
        .unwrap()
    }
    #[test]
    fn restart_replays_and_corruption_fails_closed() {
        let dir = std::env::temp_dir().join(format!("momento-v1-wal-{}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        {
            let mut w = ReplayLog::open(&dir, engine()).unwrap();
            assert!(ReplayLog::open(&dir, engine()).is_err());
            w.apply(Envelope {
                at_ms: 100,
                input: Input::Account {
                    clean: true,
                    cash_centicents: 200_000,
                    equity_cents: 2000,
                    snapshot_id: "a".into(),
                    observed_ms: 100,
                },
            })
            .unwrap();
        }
        {
            let w = ReplayLog::open(&dir, engine()).unwrap();
            assert_eq!(
                w.state.epochs.as_ref().unwrap().active().trade_budget_cents,
                120
            );
        }
        OpenOptions::new()
            .append(true)
            .open(dir.join("replay.jsonl"))
            .unwrap()
            .write_all(b"{torn")
            .unwrap();
        // A partial final row was never committed: it is removed and the log reopens.
        let w = ReplayLog::open(&dir, engine()).unwrap();
        assert_eq!(w.repaired_tail_bytes, 5);
        drop(w);
        // Corruption before the tail is never repaired.
        let p = dir.join("replay.jsonl");
        let mut raw = std::fs::read_to_string(&p).unwrap();
        raw = raw.replacen("\"seq\":1", "\"seq\":9", 1);
        std::fs::write(&p, raw).unwrap();
        assert!(ReplayLog::open(&dir, engine()).is_err());
        std::fs::remove_dir_all(dir).unwrap();
    }
}
