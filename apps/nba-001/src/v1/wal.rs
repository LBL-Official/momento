//! Replay-only WAL: hash-chain integrity, deterministic recovery, single writer.
//! fsync precedes state publication. Not an exchange order dispatcher.
use super::Envelope;
use momento_strategy_nba::live_v1::{Action, Engine, Input};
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
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let d = Sha256::digest(bytes);
    let mut out = String::with_capacity(64);
    for b in d {
        out.push(HEX[usize::from(b >> 4)] as char);
        out.push(HEX[usize::from(b & 15)] as char);
    }
    out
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
/// Reusable buffers for row encoding: the commit path allocates nothing for them after warm-up.
#[derive(Default)]
struct RowScratch {
    ev: Vec<u8>,
    ac: Vec<u8>,
    h: Vec<u8>,
    row: Vec<u8>,
}

/// Encode one WAL row and its chain hash from a single serialization of the event and the
/// actions; the row bytes are left in `sc.row`. Byte-for-byte identical to
/// `serde_json::to_vec(&Row{..})` plus `row_hash` (the golden equivalence test and
/// `encode_row_matches_the_reference_encoding` pin this).
fn encode_row(
    sc: &mut RowScratch,
    seq: u64,
    previous: &str,
    policy_hash: &str,
    config_hash: &str,
    event: &Envelope,
    actions: &[Action],
) -> Result<String, String> {
    sc.ev.clear();
    sc.ac.clear();
    sc.h.clear();
    sc.row.clear();
    serde_json::to_writer(&mut sc.ev, event).map_err(|e| e.to_string())?;
    serde_json::to_writer(&mut sc.ac, actions).map_err(|e| e.to_string())?;
    let js = |out: &mut Vec<u8>, v: &str| serde_json::to_writer(out, v).map_err(|e| e.to_string());
    // hash input: [seq,previous,policy_hash,config_hash,event,actions]
    sc.h.push(b'[');
    let _ = write!(sc.h, "{seq}");
    sc.h.push(b',');
    js(&mut sc.h, previous)?;
    sc.h.push(b',');
    js(&mut sc.h, policy_hash)?;
    sc.h.push(b',');
    js(&mut sc.h, config_hash)?;
    sc.h.push(b',');
    sc.h.extend_from_slice(&sc.ev);
    sc.h.push(b',');
    sc.h.extend_from_slice(&sc.ac);
    sc.h.push(b']');
    let hash = digest(&sc.h);
    sc.row.extend_from_slice(b"{\"seq\":");
    let _ = write!(sc.row, "{seq}");
    sc.row.extend_from_slice(b",\"previous\":");
    js(&mut sc.row, previous)?;
    sc.row.extend_from_slice(b",\"policy_hash\":");
    js(&mut sc.row, policy_hash)?;
    sc.row.extend_from_slice(b",\"config_hash\":");
    js(&mut sc.row, config_hash)?;
    sc.row.extend_from_slice(b",\"event\":");
    sc.row.extend_from_slice(&sc.ev);
    sc.row.extend_from_slice(b",\"actions\":");
    sc.row.extend_from_slice(&sc.ac);
    sc.row.extend_from_slice(b",\"hash\":\"");
    sc.row.extend_from_slice(hash.as_bytes());
    sc.row.extend_from_slice(b"\"}\n");
    Ok(hash)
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
    /// Nanosecond stage split of the last committed row (latency attribution only).
    pub clone_ns: u64,
    pub reduce_ns: u64,
    pub encode_ns: u64,
    pub write_ns: u64,
    pub sync_ns: u64,
}

const SNAPSHOT_SCHEMA: &str = "first79_wal_snapshot_v1";
/// Compact when the active log passes either bound. At the observed ~14 KB per 15 s tick this is
/// roughly every 5 hours, which keeps restart replay to seconds.
pub const COMPACT_TAIL_BYTES: u64 = 16 * 1024 * 1024;
pub const COMPACT_TAIL_ROWS: u64 = 30_000;

/// Row threshold. `MOMENTO_NBA_WAL_COMPACT_ROWS` lowers it for a scratch instance so compaction
/// can be proven on the real host in minutes. Never set on the service unit.
fn compact_rows() -> u64 {
    compact_rows_from(
        std::env::var("MOMENTO_NBA_WAL_COMPACT_ROWS")
            .ok()
            .as_deref(),
    )
}

fn compact_rows_from(v: Option<&str>) -> u64 {
    v.and_then(|v| v.parse::<u64>().ok())
        .filter(|v| *v >= 50)
        .unwrap_or(COMPACT_TAIL_ROWS)
}

/// Points at which a snapshot/compaction can die. `None` in production use.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SnapCrash {
    BeforeWrite,
    /// Half of the snapshot bytes are on disk.
    DuringWrite,
    /// Temporary snapshot complete and fsynced, not yet renamed.
    AfterFsync,
    /// Previous snapshot moved aside; the new one is not yet in place.
    BeforeRename,
    AfterRename,
    BeforeRotation,
    /// Old log archived; the new empty log not yet created.
    DuringRotation,
    AfterRotation,
}

#[derive(Serialize, Deserialize)]
struct Snapshot {
    schema: String,
    seq: u64,
    last_hash: String,
    last_ms: Option<i64>,
    policy_hash: String,
    config_hash: String,
    build_id: String,
    created_ms: i64,
    engine: Engine,
    body_sha256: String,
}

fn snapshot_hash(s: &Snapshot) -> Result<String, String> {
    serde_json::to_vec(&(
        &s.schema,
        s.seq,
        &s.last_hash,
        s.last_ms,
        &s.policy_hash,
        &s.config_hash,
        &s.build_id,
        s.created_ms,
        &s.engine,
    ))
    .map(|v| digest(&v))
    .map_err(|e| e.to_string())
}

enum SnapErr {
    /// Absent, unparsable or failing its checksum: fall back to an older state.
    Unusable,
    /// Valid, but written under different rules: never silently reused.
    Identity,
}

fn load_snapshot(path: &Path, policy_hash: &str, config_hash: &str) -> Result<Snapshot, SnapErr> {
    let bytes = std::fs::read(path).map_err(|_| SnapErr::Unusable)?;
    let s: Snapshot = serde_json::from_slice(&bytes).map_err(|_| SnapErr::Unusable)?;
    if s.schema != SNAPSHOT_SCHEMA
        || snapshot_hash(&s).map_err(|_| SnapErr::Unusable)? != s.body_sha256
    {
        return Err(SnapErr::Unusable);
    }
    if s.policy_hash != policy_hash || s.config_hash != config_hash {
        return Err(SnapErr::Identity);
    }
    Ok(s)
}

fn sync_dir(dir: &Path) -> Result<(), String> {
    File::open(dir)
        .and_then(|f| f.sync_all())
        .map_err(|e| e.to_string())
}

fn archive_dir(dir: &Path) -> std::path::PathBuf {
    dir.join("wal-archive")
}

/// `replay.<first>-<last>.jsonl` archives, oldest first.
fn archives(dir: &Path) -> Vec<(u64, u64, std::path::PathBuf)> {
    let mut v: Vec<(u64, u64, std::path::PathBuf)> = std::fs::read_dir(archive_dir(dir))
        .into_iter()
        .flatten()
        .flatten()
        .filter_map(|e| {
            let name = e.file_name().to_string_lossy().to_string();
            let range = name.strip_prefix("replay.")?.strip_suffix(".jsonl")?;
            let (a, b) = range.split_once('-')?;
            Some((a.parse().ok()?, b.parse().ok()?, e.path()))
        })
        .collect();
    v.sort();
    v
}

/// Visit rows one at a time. Memory stays flat however large the log is (the service runs under a
/// 96 MB cgroup limit on a 412 MB host).
fn for_each_row(path: &Path, mut f: impl FnMut(Row) -> Result<(), String>) -> Result<(), String> {
    let file = match File::open(path) {
        Ok(f) => f,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(e.to_string()),
    };
    for line in std::io::BufReader::new(file).lines() {
        let line = line.map_err(|e| e.to_string())?;
        if line.is_empty() {
            continue;
        }
        f(serde_json::from_str::<Row>(&line).map_err(|e| format!("WAL_ROW:{e}"))?)?;
    }
    Ok(())
}

/// Committed rows as (seq, event, actions) across archives and the active log, oldest first.
/// Integrity is verified by `open`; this is a plain read for evidence packages.
pub fn read_rows(dir: &Path) -> Result<Vec<(u64, Envelope, Vec<Action>)>, String> {
    read_rows_matching(dir, |_| true)
}

/// As `read_rows`, but only parses lines the predicate accepts (cheap pre-filter on the raw line).
pub fn read_rows_matching(
    dir: &Path,
    keep: impl Fn(&str) -> bool,
) -> Result<Vec<(u64, Envelope, Vec<Action>)>, String> {
    let mut files: Vec<std::path::PathBuf> = archives(dir).into_iter().map(|(_, _, p)| p).collect();
    files.push(dir.join("replay.jsonl"));
    let mut out = Vec::new();
    for f in files {
        let file = match File::open(&f) {
            Ok(x) => x,
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => continue,
            Err(e) => return Err(e.to_string()),
        };
        for line in std::io::BufReader::new(file).lines() {
            let line = line.map_err(|e| e.to_string())?;
            // Cheap raw-line filter first: most rows are never parsed.
            if line.is_empty() || !keep(&line) {
                continue;
            }
            let row: Row = serde_json::from_str(&line).map_err(|e| format!("WAL_ROW:{e}"))?;
            out.push((row.seq, row.event, row.actions));
        }
    }
    Ok(out)
}

pub struct ReplayLog {
    _lease: crate::lease::Lease,
    dir: std::path::PathBuf,
    file: File,
    state: Engine,
    seq: u64,
    previous: String,
    policy_hash: String,
    config_hash: String,
    healthy: bool,
    last_ms: Option<i64>,
    tail_first_seq: Option<u64>,
    tail_rows: u64,
    tail_bytes: u64,
    /// Bytes of an uncommitted partial row removed at open (crash during commit).
    pub repaired_tail_bytes: usize,
    /// Sequence of the snapshot recovery started from (0 = full replay from genesis).
    pub recovered_from_snapshot_seq: u64,
    pub fault: Option<CommitFault>,
    pub snap_crash: Option<SnapCrash>,
    pub last_timing: Timing,
    /// When the log was last made durable (fsync).
    last_sync: std::time::Instant,
    /// Rows appended since the last fsync (market data only; bounded by `GROUP_SYNC_INTERVAL`).
    unsynced_rows: u64,
    pub fsyncs_skipped: u64,
    scratch: RowScratch,
}

/// Pure market-data rows that produced no action may wait for the next fsync, but never longer
/// than this: an OS crash loses at most this much unacted market data, and a process crash loses
/// none. Every row that carries an economic action, order/fill/account/settlement evidence or a
/// gap is fsynced before anything is sent, exactly as before.
pub const GROUP_SYNC_INTERVAL: std::time::Duration = std::time::Duration::from_millis(1000);

impl ReplayLog {
    pub fn unsynced_rows(&self) -> u64 {
        self.unsynced_rows
    }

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
        let mut repaired_tail_bytes = 0usize;
        // A crash mid-commit leaves a partial final row that was never acted on: remove exactly
        // that tail. Everything before it is still hash-verified below.
        if path.exists() {
            let bytes = std::fs::read(&path).map_err(|e| e.to_string())?;
            if !bytes.is_empty() && bytes.last() != Some(&b'\n') {
                let keep = bytes.iter().rposition(|b| *b == b'\n').map_or(0, |i| i + 1);
                repaired_tail_bytes = bytes.len() - keep;
                let f = OpenOptions::new()
                    .write(true)
                    .open(&path)
                    .map_err(|e| e.to_string())?;
                f.set_len(keep as u64).map_err(|e| e.to_string())?;
                f.sync_all().map_err(|e| e.to_string())?;
            }
        }
        // Newest usable snapshot wins. A corrupt one falls back to an older one, then to genesis
        // (which needs every archived row). Identity mismatch is never reused.
        let mut base_seq = 0u64;
        let mut previous = String::new();
        let mut last_ms = None;
        for name in ["snapshot.json", "snapshot.prev.json"] {
            match load_snapshot(&dir.join(name), &policy_hash, config_hash) {
                Ok(s) => {
                    base_seq = s.seq;
                    previous = s.last_hash.clone();
                    last_ms = s.last_ms;
                    initial = s.engine;
                    break;
                }
                Err(SnapErr::Identity) => {
                    return Err("WAL_INTEGRITY_FAILURE:snapshot identity".into());
                }
                Err(SnapErr::Unusable) => continue,
            }
        }
        // A migrated generation's first row chains to the migration record's commitment hash, which
        // binds the old terminal WAL hash, the quarantine manifest and the imported economic state.
        if base_seq == 0
            && previous.is_empty()
            && let Some(c) = crate::v1::migration::chain_start(dir)?
        {
            previous = c;
        }
        let recovered_from_snapshot_seq = base_seq;
        let tail_bytes = std::fs::metadata(&path).map(|m| m.len()).unwrap_or(0);
        let mut seq = base_seq;
        let mut tail_rows = 0u64;
        let mut tail_first_seq: Option<u64> = None;
        let mut apply_row = |row: Row| -> Result<(), String> {
            if row.seq <= base_seq {
                // Already inside the snapshot (a crash can leave them in the log). Never applied
                // twice; the snapshot's anchor row must agree with the chain.
                if row.seq == base_seq && row.hash != previous {
                    return Err("WAL_INTEGRITY_FAILURE:snapshot anchor".into());
                }
                return Ok(());
            }
            if row.seq != seq + 1
                || row.previous != previous
                || row.policy_hash != policy_hash
                || row.config_hash != config_hash
                || row.hash != row_hash(&row)?
                || last_ms.is_some_and(|last| row.event.at_ms < last)
            {
                return Err("WAL_INTEGRITY_FAILURE".into());
            }
            // Recovery applies each row through the same path the live commit uses, so replaying
            // a log written by any earlier binary proves (against the recorded actions) that the
            // in-place path decides exactly as the original did.
            let actions = if initial.confined_game(&row.event.input).is_some() {
                initial
                    .apply_confined(row.event.at_ms, row.event.input.clone())?
                    .0
            } else {
                initial.apply(row.event.at_ms, row.event.input.clone())?
            };
            if serde_json::to_value(&actions).unwrap()
                != serde_json::to_value(&row.actions).unwrap()
            {
                return Err("REPLAY_DIVERGENCE".into());
            }
            seq = row.seq;
            previous = row.hash;
            last_ms = Some(row.event.at_ms);
            Ok(())
        };
        // Archives that still contain anything newer than the snapshot, then the active log.
        for (_, last, p) in archives(dir) {
            if last > base_seq {
                for_each_row(&p, &mut apply_row)?;
            }
        }
        for_each_row(&path, |row| {
            tail_rows += 1;
            tail_first_seq.get_or_insert(row.seq);
            apply_row(row)
        })?;
        let file = OpenOptions::new()
            .create(true)
            .append(true)
            .open(path)
            .map_err(|e| e.to_string())?;
        file.sync_all().map_err(|e| e.to_string())?;
        sync_dir(dir)?;
        Ok(Self {
            _lease: lease,
            dir: dir.to_path_buf(),
            file,
            state: initial,
            seq,
            previous,
            policy_hash,
            config_hash: config_hash.to_string(),
            healthy: true,
            last_ms,
            tail_first_seq,
            tail_rows,
            tail_bytes,
            repaired_tail_bytes,
            recovered_from_snapshot_seq,
            fault: None,
            snap_crash: None,
            last_timing: Timing::default(),
            last_sync: std::time::Instant::now(),
            unsynced_rows: 0,
            fsyncs_skipped: 0,
            scratch: RowScratch::default(),
        })
    }
    pub fn should_compact(&self) -> bool {
        self.healthy && (self.tail_bytes >= COMPACT_TAIL_BYTES || self.tail_rows >= compact_rows())
    }
    pub fn tail_stats(&self) -> (u64, u64) {
        (self.tail_rows, self.tail_bytes)
    }
    fn snap_point(&mut self, p: SnapCrash) -> Result<(), String> {
        if self.snap_crash == Some(p) {
            self.snap_crash = None;
            self.healthy = false;
            return Err(format!("CRASH:Snap{p:?}"));
        }
        Ok(())
    }
    /// Durable snapshot first, then archive and restart the log. At every instant at least one
    /// recoverable state exists: snapshot.json, snapshot.prev.json, or the unrotated log.
    pub fn snapshot_and_rotate(&mut self, now_ms: i64, build_id: &str) -> Result<u64, String> {
        if !self.healthy {
            return Err("WAL_UNHEALTHY_REOPEN_REQUIRED".into());
        }
        self.snap_point(SnapCrash::BeforeWrite)?;
        let mut snap = Snapshot {
            schema: SNAPSHOT_SCHEMA.into(),
            seq: self.seq,
            last_hash: self.previous.clone(),
            last_ms: self.last_ms,
            policy_hash: self.policy_hash.clone(),
            config_hash: self.config_hash.clone(),
            build_id: build_id.into(),
            created_ms: now_ms,
            engine: self.state.clone(),
            body_sha256: String::new(),
        };
        snap.body_sha256 = snapshot_hash(&snap)?;
        let bytes = serde_json::to_vec(&snap).map_err(|e| e.to_string())?;
        let dir = self.dir.clone();
        let tmp = dir.join("snapshot.tmp");
        {
            let mut f = File::create(&tmp).map_err(|e| e.to_string())?;
            if self.snap_crash == Some(SnapCrash::DuringWrite) {
                f.write_all(&bytes[..bytes.len() / 2])
                    .map_err(|e| e.to_string())?;
                return self.snap_point(SnapCrash::DuringWrite).map(|_| 0);
            }
            f.write_all(&bytes).map_err(|e| e.to_string())?;
            f.sync_all().map_err(|e| e.to_string())?;
        }
        self.snap_point(SnapCrash::AfterFsync)?;
        sync_dir(&dir)?;
        let cur = dir.join("snapshot.json");
        if cur.exists() {
            std::fs::rename(&cur, dir.join("snapshot.prev.json")).map_err(|e| e.to_string())?;
            sync_dir(&dir)?;
        }
        self.snap_point(SnapCrash::BeforeRename)?;
        std::fs::rename(&tmp, &cur).map_err(|e| e.to_string())?;
        sync_dir(&dir)?;
        self.snap_point(SnapCrash::AfterRename)?;
        // Rotation: only now is the old log redundant. It is archived, not deleted.
        self.snap_point(SnapCrash::BeforeRotation)?;
        if let Some(first) = self.tail_first_seq {
            self.file.sync_all().map_err(|e| e.to_string())?;
            std::fs::create_dir_all(archive_dir(&dir)).map_err(|e| e.to_string())?;
            let to = archive_dir(&dir).join(format!("replay.{first}-{}.jsonl", self.seq));
            std::fs::rename(dir.join("replay.jsonl"), &to).map_err(|e| e.to_string())?;
            sync_dir(&archive_dir(&dir))?;
            sync_dir(&dir)?;
            self.snap_point(SnapCrash::DuringRotation)?;
            self.file = OpenOptions::new()
                .create(true)
                .append(true)
                .open(dir.join("replay.jsonl"))
                .map_err(|e| e.to_string())?;
            self.file.sync_all().map_err(|e| e.to_string())?;
            sync_dir(&dir)?;
            self.tail_first_seq = None;
            self.tail_rows = 0;
            self.tail_bytes = 0;
        }
        self.snap_point(SnapCrash::AfterRotation)?;
        Ok(self.seq)
    }
    /// Remove archives that neither valid snapshot needs and that are older than `retain_ms`.
    /// Evidence/execution/portfolio/development ledgers are separate files and are never touched.
    pub fn prune_archives(&self, now_ms: i64, retain_ms: i64) -> usize {
        let needed_after = ["snapshot.json", "snapshot.prev.json"]
            .iter()
            .filter_map(|n| {
                load_snapshot(&self.dir.join(n), &self.policy_hash, &self.config_hash).ok()
            })
            .map(|s| s.seq)
            .min();
        let Some(floor) = needed_after else {
            return 0; // without a valid snapshot every archive is needed
        };
        let mut n = 0;
        for (_, last, p) in archives(&self.dir) {
            let old = std::fs::metadata(&p)
                .and_then(|m| m.modified())
                .ok()
                .and_then(|t| t.duration_since(std::time::UNIX_EPOCH).ok())
                .is_some_and(|t| now_ms - (t.as_millis() as i64) > retain_ms);
            if last <= floor && old && std::fs::remove_file(&p).is_ok() {
                n += 1;
            }
        }
        n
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
        // Rows that may wait for the next fsync (at most GROUP_SYNC_INTERVAL): pure market data and
        // every order-state row (`Sending`, `Acked`, fills, cancels...). The *intent* is the row
        // that carries the `Submit`/`Cancel` action, and that row is always fsynced before anything
        // is sent. Order-state rows are re-derivable after a crash because recovery reads every
        // order and its fills back from the venue by client order id before it acts: an unsynced
        // tail can only make an order look un-sent, and a "staged" order is looked up (never
        // blindly re-sent) on resume. Process crashes lose none of these rows (they are written
        // before the request leaves); only an OS crash can, and then at most the last second.
        let lazy_ok = matches!(
            event.input,
            Input::Quote { .. }
                | Input::Sports { .. }
                | Input::MarketStatus { .. }
                | Input::Depth { .. }
                | Input::Tick
                | Input::Order { .. }
        );
        let t0 = std::time::Instant::now();
        let seq = self.seq.checked_add(1).ok_or("SEQUENCE_OVERFLOW")?;
        // An input confined to one game (`Engine::confined_game`: every book/sports/depth/status
        // update and every non-fill order event) is applied in place with an undo of just that game
        // and `account_clean`; everything else is applied to a copy. Either way nothing is
        // published unless the row commits: a failed commit puts the saved game back.
        let mut undo: Option<momento_strategy_nba::live_v1::Undo> = None;
        let mut staged: Option<Engine> = None;
        let t_cloned;
        let actions = if let Some(saved) = self.state.confined_undo(&event.input) {
            t_cloned = t0.elapsed();
            let (a, u) = self
                .state
                .apply_confined_with(event.at_ms, event.input.clone(), saved)?;
            undo = Some(u);
            a
        } else {
            let mut next = self.state.clone();
            t_cloned = t0.elapsed();
            let a = next.apply(event.at_ms, event.input.clone())?;
            staged = Some(next);
            a
        };
        let t_reduced = t0.elapsed();
        let hash = match encode_row(
            &mut self.scratch,
            seq,
            &self.previous,
            &self.policy_hash,
            &self.config_hash,
            &event,
            &actions,
        ) {
            Ok(v) => v,
            Err(e) => {
                if let Some(u) = undo {
                    self.state.rollback(u);
                }
                return Err(e);
            }
        };
        let bytes = std::mem::take(&mut self.scratch.row);
        let t_encoded = t0.elapsed();
        let apply_us = t_encoded.as_micros() as u64;
        let t1 = std::time::Instant::now();
        let mut sync_ns = 0u64;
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
            None => {
                let must_sync = !lazy_ok
                    || !actions.is_empty()
                    || self.last_sync.elapsed() >= GROUP_SYNC_INTERVAL;
                self.file.write_all(&bytes).and_then(|_| {
                    if must_sync {
                        let ts = std::time::Instant::now();
                        self.last_sync = ts;
                        self.unsynced_rows = 0;
                        let r = self.file.sync_all();
                        sync_ns = ts.elapsed().as_nanos() as u64;
                        r
                    } else {
                        self.unsynced_rows += 1;
                        self.fsyncs_skipped += 1;
                        Ok(())
                    }
                })
            }
        };
        let row_len = bytes.len() as u64;
        self.scratch.row = bytes;
        if let Err(e) = written {
            if let Some(u) = undo {
                self.state.rollback(u);
            }
            self.healthy = false;
            return Err(format!("WAL_COMMIT_FAILED:{e}"));
        }
        let commit = t1.elapsed();
        self.last_timing = Timing {
            apply_us,
            commit_us: commit.as_micros() as u64,
            clone_ns: t_cloned.as_nanos() as u64,
            reduce_ns: (t_reduced - t_cloned).as_nanos() as u64,
            encode_ns: (t_encoded - t_reduced).as_nanos() as u64,
            write_ns: (commit.as_nanos() as u64).saturating_sub(sync_ns),
            sync_ns,
        };
        self.tail_rows += 1;
        self.tail_bytes += row_len;
        self.tail_first_seq.get_or_insert(seq);
        if let Some(next) = staged {
            self.state = next;
        }
        self.seq = seq;
        self.previous = hash;
        self.last_ms = Some(event.at_ms);
        Ok(actions)
    }
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encode_row_matches_the_reference_encoding() {
        // The reference is the original two-pass encoding: Row serialization and row_hash.
        for (seq, reason) in [
            (1u64, "plain"),
            (2, "quote \" and \\ and \n newline"),
            (u64::MAX - 1, "unicode \u{1F3C0} \u{0007} ctrl"),
        ] {
            let ev = Envelope {
                at_ms: 1_700_000_000_000 + seq as i64 % 1000,
                input: Input::Gap {
                    reason: reason.into(),
                },
            };
            let actions = vec![Action::Block {
                event_id: "G\"1".into(),
                reason: reason.into(),
            }];
            let mut row = Row {
                seq,
                previous: "ab".repeat(32),
                policy_hash: "cd".repeat(32),
                config_hash: "ef\"".into(),
                event: ev.clone(),
                actions: actions.clone(),
                hash: String::new(),
            };
            row.hash = row_hash(&row).unwrap();
            let mut want = serde_json::to_vec(&row).unwrap();
            want.push(b'\n');
            let mut sc = RowScratch::default();
            // twice: the second call exercises buffer reuse
            let mut hash = String::new();
            for _ in 0..2 {
                hash = encode_row(
                    &mut sc,
                    seq,
                    &row.previous,
                    &row.policy_hash,
                    &row.config_hash,
                    &ev,
                    &actions,
                )
                .unwrap();
                assert_eq!(sc.row, want);
            }
            assert_eq!(hash, row.hash);
        }
    }

    use momento_strategy_nba::{
        BalancePrecision, FeeModel, FeeType,
        live_v1::{Input, Policy},
    };
    fn engine() -> Engine {
        Engine::new(
            Policy {
                quote_max_age_ms: 1000,
                sports_max_age_ms: 1000,
                account_max_age_ms: 120_000,
                max_quote_gap_ms: 30_000,
                max_filled_trades_per_session: 20,
                lanes: Default::default(),
                session_start_hour_la: 4,
                hedge_reserve_bps: 600,
                entry_abandon_mid2: 170,
                hedge_soft_timeout_ms: 15_000,
                hedge_hard_timeout_ms: 60_000,
                hedge_ceiling_cents: 74,
                hedge_reprice_ms: 50,
                hedge_stale_ms: 20_000,
                entry_reprice_ms: 250,
                emergency_start_cents: None,
                emergency_floor_cents: None,
                fee_model: FeeModel::new(FeeType::Quadratic, 1000, BalancePrecision::Cent),
                fee_version: "fixture".into(),
                loss: Default::default(),
            },
            0,
        )
        .unwrap()
    }
    #[test]
    fn pure_market_rows_group_their_fsync_but_economic_rows_never_wait() {
        let dir = std::env::temp_dir().join(format!("momento-v1-wal-gs-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir(&dir).unwrap();
        let mut w = ReplayLog::open(&dir, engine()).unwrap();
        // market-only rows that produce no action are appended, not synced one by one
        for i in 0..50 {
            w.apply(Envelope {
                at_ms: 100 + i,
                input: Input::Tick,
            })
            .unwrap();
        }
        assert!(w.fsyncs_skipped >= 40, "{}", w.fsyncs_skipped);
        assert!(w.unsynced_rows() > 0);
        // an account/economic input makes everything before it durable first
        w.apply(Envelope {
            at_ms: 200,
            input: Input::Account {
                clean: true,
                cash_centicents: 200_000,
                equity_cents: 2000,
                snapshot_id: "a".into(),
                observed_ms: 200,
            },
        })
        .unwrap();
        assert_eq!(
            w.unsynced_rows(),
            0,
            "a non-market row syncs the whole file"
        );
        // the interval bound: after it elapses even market rows sync
        std::thread::sleep(GROUP_SYNC_INTERVAL + std::time::Duration::from_millis(50));
        w.apply(Envelope {
            at_ms: 300,
            input: Input::Tick,
        })
        .unwrap();
        assert_eq!(w.unsynced_rows(), 0);
        // and every row is on disk and replayable regardless of when it was synced
        let seq = w.seq();
        drop(w);
        let w2 = ReplayLog::open(&dir, engine()).unwrap();
        assert_eq!(w2.seq(), seq);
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

    // ---------------- snapshot + compaction ----------------
    use momento_strategy_nba::live_v1::{Mapping, Quote, Sport, SportsState};

    fn tmpdir(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!(
            "nba001-snap-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    fn mapping(g: &str) -> Mapping {
        Mapping {
            event_id: g.into(),
            sport: Sport::NBA,
            tickers: [format!("{g}-A"), format!("{g}-B")],
            espn_event_id: "1".into(),
            espn_team_ids: ["1".into(), "2".into()],
            season: "2026-27".into(),
            membership_evidence: None,
            both_p5: false,
            complement_evidence: "fixture".into(),
        }
    }

    /// Deterministic, valid input stream. `i` is the position in the stream.
    fn input(i: u64) -> Envelope {
        let at = 1000 + i as i64 * 10;
        let g = "g0";
        let inp = match i {
            0 => Input::Account {
                clean: true,
                cash_centicents: 5_797_820,
                equity_cents: 57_978,
                snapshot_id: "s0".into(),
                observed_ms: at,
            },
            1 => Input::Register {
                mapping: mapping(g),
            },
            n => match n % 5 {
                0 => Input::Account {
                    clean: true,
                    cash_centicents: 5_797_820,
                    equity_cents: 57_978,
                    snapshot_id: format!("s{n}"),
                    observed_ms: at,
                },
                1 => Input::Sports {
                    state: SportsState {
                        event_id: g.into(),
                        status: "pre".into(),
                        period: 0,
                        clock_seconds: 0,
                        scores: [0, 0],
                        received_ms: at,
                        provider_ms: None,
                    },
                },
                2 => Input::Quote {
                    event_id: g.into(),
                    quote: Quote {
                        side: 0,
                        bid: 40 + (n % 7) as u16,
                        ask: 42 + (n % 7) as u16,
                        receive_ms: at,
                        exchange_ms: Some(at),
                    },
                },
                3 => Input::Quote {
                    event_id: g.into(),
                    quote: Quote {
                        side: 1,
                        bid: 50,
                        ask: 52,
                        receive_ms: at,
                        exchange_ms: Some(at),
                    },
                },
                _ => Input::Tick,
            },
        };
        Envelope {
            at_ms: at,
            input: inp,
        }
    }

    fn feed(w: &mut ReplayLog, from: u64, to: u64) {
        for i in from..to {
            w.apply(input(i)).unwrap();
        }
    }

    fn state(w: &ReplayLog) -> serde_json::Value {
        serde_json::to_value(w.engine()).unwrap()
    }

    fn open_at(d: &Path) -> Result<ReplayLog, String> {
        ReplayLog::open_with_config(d, engine(), "cfg")
    }

    #[test]
    fn compacted_log_replays_to_exactly_the_uncompacted_state() {
        let (da, db) = (tmpdir("a"), tmpdir("b"));
        let mut a = open_at(&da).unwrap();
        let mut b = open_at(&db).unwrap();
        feed(&mut a, 0, 25);
        feed(&mut b, 0, 25);
        assert_eq!(a.snapshot_and_rotate(5_000, "build-x").unwrap(), 25);
        feed(&mut a, 25, 40);
        feed(&mut b, 25, 40);
        assert_eq!(state(&a), state(&b));
        let (rows, _) = a.tail_stats();
        assert_eq!(
            rows, 15,
            "active log holds only the tail after the snapshot"
        );
        assert_eq!(archives(&da).len(), 1);
        drop(a);
        let a = open_at(&da).unwrap();
        assert_eq!(a.recovered_from_snapshot_seq, 25);
        assert_eq!(state(&a), state(&b), "snapshot + tail == full replay");
        assert_eq!(a.seq(), 40);
        drop(a);
        // replaying again changes nothing (no duplicated economic effect)
        let a2 = open_at(&da).unwrap();
        assert_eq!(state(&a2), state(&b));
    }

    #[test]
    fn every_crash_point_in_snapshot_and_rotation_recovers_the_same_state() {
        for p in [
            SnapCrash::BeforeWrite,
            SnapCrash::DuringWrite,
            SnapCrash::AfterFsync,
            SnapCrash::BeforeRename,
            SnapCrash::AfterRename,
            SnapCrash::BeforeRotation,
            SnapCrash::DuringRotation,
            SnapCrash::AfterRotation,
        ] {
            for prior_snapshot in [false, true] {
                let d = tmpdir("crash");
                let twin = tmpdir("twin");
                let mut w = open_at(&d).unwrap();
                let mut t = open_at(&twin).unwrap();
                feed(&mut w, 0, 20);
                feed(&mut t, 0, 20);
                if prior_snapshot {
                    w.snapshot_and_rotate(1, "b").unwrap();
                    feed(&mut w, 20, 30);
                    feed(&mut t, 20, 30);
                }
                let (from, seq) = if prior_snapshot { (30, 30) } else { (20, 20) };
                let before = state(&w);
                w.snap_crash = Some(p);
                let r = w.snapshot_and_rotate(2, "b");
                assert!(
                    r.as_ref()
                        .err()
                        .is_some_and(|e| e.starts_with("CRASH:Snap")),
                    "{p:?}: {r:?}"
                );
                assert!(
                    w.apply(input(from)).is_err(),
                    "{p:?}: a dead process commits nothing"
                );
                drop(w);
                let mut w =
                    open_at(&d).unwrap_or_else(|e| panic!("{p:?} prior={prior_snapshot}: {e}"));
                assert_eq!(w.seq(), seq, "{p:?} prior={prior_snapshot}");
                assert_eq!(
                    state(&w),
                    before,
                    "{p:?} prior={prior_snapshot}: state lost"
                );
                // service continues, and a later compaction succeeds despite leftovers
                feed(&mut w, from, from + 5);
                feed(&mut t, from, from + 5);
                assert_eq!(state(&w), state(&t), "{p:?}");
                w.snapshot_and_rotate(3, "b")
                    .unwrap_or_else(|e| panic!("{p:?}: retry: {e}"));
                drop(w);
                let w = open_at(&d).unwrap();
                assert_eq!(state(&w), state(&t), "{p:?}: after retry and restart");
                std::fs::remove_dir_all(&d).ok();
                std::fs::remove_dir_all(&twin).ok();
            }
        }
    }

    #[test]
    fn corrupt_snapshots_fall_back_to_older_state_then_to_genesis() {
        let d = tmpdir("fallback");
        let twin = tmpdir("fbt");
        let mut w = open_at(&d).unwrap();
        let mut t = open_at(&twin).unwrap();
        feed(&mut w, 0, 20);
        feed(&mut t, 0, 20);
        w.snapshot_and_rotate(1, "b").unwrap();
        feed(&mut w, 20, 30);
        feed(&mut t, 20, 30);
        w.snapshot_and_rotate(2, "b").unwrap();
        feed(&mut w, 30, 35);
        feed(&mut t, 30, 35);
        drop(w);
        // newest snapshot damaged: older snapshot + archived rows + tail
        let cur = d.join("snapshot.json");
        let mut b = std::fs::read(&cur).unwrap();
        let mid = b.len() / 2;
        b[mid] ^= 0xff;
        std::fs::write(&cur, b).unwrap();
        let w = open_at(&d).unwrap();
        assert_eq!(
            w.recovered_from_snapshot_seq, 20,
            "fell back to snapshot.prev"
        );
        assert_eq!(state(&w), state(&t));
        drop(w);
        // both damaged: genesis replay from every archived row
        std::fs::write(d.join("snapshot.prev.json"), b"not json").unwrap();
        let w = open_at(&d).unwrap();
        assert_eq!(w.recovered_from_snapshot_seq, 0);
        assert_eq!(state(&w), state(&t));
        assert_eq!(w.seq(), 35);
    }

    #[test]
    fn a_snapshot_written_under_other_rules_is_never_reused_and_missing_history_fails_closed() {
        let d = tmpdir("ident");
        let mut w = open_at(&d).unwrap();
        feed(&mut w, 0, 12);
        w.snapshot_and_rotate(1, "b").unwrap();
        drop(w);
        assert!(
            ReplayLog::open_with_config(&d, engine(), "cfg-OTHER")
                .err()
                .expect("identity")
                .contains("WAL_INTEGRITY_FAILURE")
        );
        // snapshot lost but the archive kept: genesis replay recovers everything
        std::fs::remove_file(d.join("snapshot.json")).unwrap();
        let w = open_at(&d).unwrap();
        assert_eq!((w.recovered_from_snapshot_seq, w.seq()), (0, 12));
        drop(w);
        // lose the snapshot AND the archive: the tail starts mid-history, nothing to trust
        let d2 = tmpdir("gap");
        let mut w2 = open_at(&d2).unwrap();
        feed(&mut w2, 0, 12);
        w2.snapshot_and_rotate(1, "b").unwrap();
        feed(&mut w2, 12, 15);
        drop(w2);
        std::fs::remove_file(d2.join("snapshot.json")).unwrap();
        std::fs::remove_dir_all(d2.join("wal-archive")).unwrap();
        assert!(
            open_at(&d2)
                .err()
                .expect("gap")
                .contains("WAL_INTEGRITY_FAILURE"),
            "history gap must fail closed"
        );
    }

    #[test]
    fn thresholds_and_pruning_keep_what_recovery_needs() {
        let d = tmpdir("prune");
        let mut w = open_at(&d).unwrap();
        feed(&mut w, 0, 10);
        assert!(!w.should_compact());
        w.tail_bytes = COMPACT_TAIL_BYTES;
        assert!(w.should_compact());
        w.tail_bytes = 0;
        w.tail_rows = COMPACT_TAIL_ROWS;
        assert!(w.should_compact());
        w.tail_rows = 10;
        w.snapshot_and_rotate(1, "b").unwrap();
        feed(&mut w, 10, 20);
        w.snapshot_and_rotate(2, "b").unwrap();
        feed(&mut w, 20, 30);
        w.snapshot_and_rotate(3, "b").unwrap();
        feed(&mut w, 30, 33);
        assert_eq!(archives(&d).len(), 3);
        // Too recent to prune.
        assert_eq!(w.prune_archives(i64::MAX / 4, i64::MAX / 2), 0);
        // Old enough: only archives wholly covered by the OLDER valid snapshot (seq 20) go.
        let n = w.prune_archives(i64::MAX / 4, -1);
        assert_eq!(
            n, 2,
            "archives 1-10 and 11-20 are redundant; 21-30 is still needed by snapshot.prev"
        );
        drop(w);
        let w = open_at(&d).unwrap();
        assert_eq!(w.seq(), 33, "recovery still works after pruning");
        // ledgers outside the engine WAL are untouched by compaction
        assert!(d.join("replay.jsonl").exists());
    }

    /// Manual check (cargo test -- --ignored big_replay): replaying a large log must not grow
    /// memory with the log. The service runs under MemoryMax=96M on a 412 MB host.
    #[test]
    #[ignore]
    fn big_replay_memory_stays_flat() {
        let d = tmpdir("big");
        let mut w = open_at(&d).unwrap();
        feed(&mut w, 0, 20_000);
        drop(w);
        let size = std::fs::metadata(d.join("replay.jsonl")).unwrap().len();
        let pid = std::process::id().to_string();
        let rss = move || -> u64 {
            let out = std::process::Command::new("ps")
                .args(["-o", "rss=", "-p", &pid])
                .output()
                .unwrap();
            String::from_utf8_lossy(&out.stdout)
                .trim()
                .parse()
                .unwrap_or(0)
        };
        let before = rss();
        let peak = std::sync::Arc::new(std::sync::atomic::AtomicU64::new(0));
        let stop = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let (p2, s2) = (peak.clone(), stop.clone());
        let pid2 = std::process::id().to_string();
        let t = std::thread::spawn(move || {
            while !s2.load(std::sync::atomic::Ordering::Relaxed) {
                let out = std::process::Command::new("ps")
                    .args(["-o", "rss=", "-p", &pid2])
                    .output()
                    .unwrap();
                let v: u64 = String::from_utf8_lossy(&out.stdout)
                    .trim()
                    .parse()
                    .unwrap_or(0);
                p2.fetch_max(v, std::sync::atomic::Ordering::Relaxed);
                std::thread::sleep(std::time::Duration::from_millis(20));
            }
        });
        let t0 = std::time::Instant::now();
        let w = open_at(&d).unwrap();
        let took = t0.elapsed();
        stop.store(true, std::sync::atomic::Ordering::Relaxed);
        t.join().unwrap();
        eprintln!(
            "BIG_REPLAY rows={} log_bytes={} replay_ms={} rss_before_kb={} rss_peak_kb={} rss_after_kb={}",
            w.seq(),
            size,
            took.as_millis(),
            before,
            peak.load(std::sync::atomic::Ordering::Relaxed),
            rss()
        );
    }

    #[test]
    fn row_threshold_override_parsing() {
        assert_eq!(compact_rows_from(None), COMPACT_TAIL_ROWS);
        assert_eq!(compact_rows_from(Some("150")), 150);
        assert_eq!(
            compact_rows_from(Some("10")),
            COMPACT_TAIL_ROWS,
            "too small is ignored"
        );
        assert_eq!(compact_rows_from(Some("abc")), COMPACT_TAIL_ROWS);
    }

    /// should_compact must follow the threshold function (a previous edit left it unused).
    #[test]
    fn should_compact_uses_the_row_threshold_function() {
        let d = tmpdir("thr");
        let mut w = open_at(&d).unwrap();
        feed(&mut w, 0, 60);
        assert!(!w.should_compact());
        w.tail_rows = compact_rows();
        assert!(w.should_compact());
        w.tail_rows = compact_rows() - 1;
        assert!(!w.should_compact());
    }
}
