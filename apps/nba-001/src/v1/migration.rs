//! WAL generation migration: moving to a strategy whose WAL is not replay-compatible with the old
//! one WITHOUT forgetting portfolio history.
//!
//! The old WAL, snapshots, archive and outbox are moved (never deleted) into a quarantine directory
//! under a manifest hash. Everything strategy-independent that the old state carried is imported
//! into the NEW generation's genesis (`wal_genesis.json`, schema `first79_genesis_v2`):
//! sizing epoch(s) with their completion-id sets (duplicate-completion protection), loss-breaker
//! state, fee-audit latch, portfolio authority incidents and the current session's filled-trade
//! count. A `MigrationRecord` binds the old terminal WAL hash/row count and the quarantine manifest
//! to the imported values, and its commitment hash becomes the `previous` of the new chain's first
//! row, so the new WAL cryptographically identifies the old terminal chain.
//!
//! Strategy-dependent state (per-game trades, signals, FIRST78 ownership, order books, the old
//! policy and its hash chain) stays historical in the quarantine and is never imported.

use std::collections::BTreeSet;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};

use momento_strategy_nba::live_v1::{Engine, FeeAudit, LossState, Policy, SessionImport};
use momento_strategy_nba::portfolio_v1::Authority;
use momento_strategy_nba::sizing_epoch::SizingEpochs;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

pub const GENESIS_SCHEMA: &str = "first79_genesis_v2";
pub const MIGRATION_SCHEMA: &str = "first79_migration_v1";
pub const GENESIS_FILE: &str = "wal_genesis.json";
pub const MIGRATION_FILE: &str = "wal_migration.json";

/// Input kinds of old WAL rows that cannot change any imported economic value. Any other kind after
/// the old snapshot (orders, completions, resizes, incidents) is refused: take a fresh snapshot.
const NON_ECONOMIC_KINDS: [&str; 9] = [
    "Register",
    "Sports",
    "Quote",
    "Depth",
    "MarketStatus",
    "Gap",
    "GameHistoryUncertain",
    "Account",
    "Tick",
];

fn hex(b: &[u8]) -> String {
    b.iter().map(|x| format!("{x:02x}")).collect()
}

pub fn sha256_hex(b: &[u8]) -> String {
    hex(&Sha256::digest(b))
}

/// What the new generation starts from.
#[derive(Clone, Debug, Default, Serialize, Deserialize)]
pub struct Genesis {
    #[serde(default)]
    pub schema: String,
    pub epochs: Option<SizingEpochs>,
    #[serde(default)]
    pub loss: LossState,
    #[serde(default)]
    pub fee_audit: FeeAudit,
    #[serde(default)]
    pub authority: Authority,
    #[serde(default)]
    pub session_import: Option<SessionImport>,
    #[serde(default)]
    pub migration: Option<MigrationRecord>,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct Imported {
    pub sizing_epoch_id: u64,
    pub frozen_epoch_equity_cents: u64,
    pub trade_budget_cents: u64,
    pub completion_count: u64,
    pub active_epoch_completions: u64,
    pub completion_count_mod_10: u64,
    pub completion_ids_sha256: String,
    pub resizes: u64,
    pub session: String,
    pub session_filled_trades: u32,
    pub realized_pnl_state: serde_json::Value,
    pub loss_breaker_state: serde_json::Value,
    pub fee_audit_state: serde_json::Value,
    pub authority_incidents: serde_json::Value,
    /// Informational: re-observed from the exchange by the new generation, never trusted from here.
    pub account_state_at_migration: serde_json::Value,
}

#[derive(Clone, Debug, PartialEq, Serialize, Deserialize)]
pub struct MigrationRecord {
    pub schema: String,
    pub old_strategy_version: String,
    pub old_binary_sha256: String,
    pub old_policy_hash: String,
    pub old_config_hash: String,
    pub old_terminal_wal_hash: String,
    pub old_wal_row_count: u64,
    pub old_snapshot_seq: u64,
    pub quarantine_dir: String,
    pub quarantine_manifest_hash: String,
    pub migrated_at_ms: i64,
    pub new_strategy_version: String,
    pub imported: Imported,
    /// sha256 of this record with this field empty. Becomes the `previous` of the new chain's row 1.
    pub commitment_hash: String,
}

impl MigrationRecord {
    pub fn compute_commitment(&self) -> Result<String, String> {
        let mut c = self.clone();
        c.commitment_hash = String::new();
        Ok(sha256_hex(
            &serde_json::to_vec(&c).map_err(|e| e.to_string())?,
        ))
    }
}

// ------------------------------------------------------------------------------ genesis files

/// `wal_genesis.json` is either the legacy bare epochs value (written by earlier builds) or the v2
/// document. Both seed the engine identically on every start.
pub fn parse_genesis(bytes: &[u8]) -> Result<Option<Genesis>, String> {
    let v: serde_json::Value = serde_json::from_slice(bytes).map_err(|e| e.to_string())?;
    if v.get("schema").and_then(|s| s.as_str()) == Some(GENESIS_SCHEMA) {
        let g: Genesis = serde_json::from_value(v).map_err(|e| e.to_string())?;
        if let Some(ep) = &g.epochs {
            ep.validate()
                .map_err(|e| format!("GENESIS_EPOCHS_INVALID:{e:?}"))?;
        }
        if let Some(m) = &g.migration
            && m.compute_commitment()? != m.commitment_hash
        {
            return Err("GENESIS_MIGRATION_COMMITMENT_MISMATCH".into());
        }
        return Ok(Some(g));
    }
    // legacy: Option<SizingEpochs>
    match serde_json::from_value::<Option<SizingEpochs>>(v) {
        Ok(Some(ep)) if ep.validate().is_ok() => Ok(Some(Genesis {
            schema: String::new(),
            epochs: Some(ep),
            ..Default::default()
        })),
        Ok(_) => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

pub fn load_genesis(path: &Path) -> Result<Option<Genesis>, String> {
    match std::fs::read(path) {
        Ok(b) => parse_genesis(&b),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

pub fn apply(g: &Genesis, e: &mut Engine) {
    e.seed_economic_state(
        g.epochs.clone(),
        g.loss.clone(),
        g.fee_audit.clone(),
        g.authority.clone(),
        g.session_import.clone(),
    );
}

/// The commitment a new chain starts from (None for an ordinary, non-migrated state directory).
pub fn chain_start(dir: &Path) -> Result<Option<String>, String> {
    let p = dir.join(MIGRATION_FILE);
    match std::fs::read(&p) {
        Ok(b) => {
            let m: MigrationRecord = serde_json::from_slice(&b).map_err(|e| e.to_string())?;
            if m.compute_commitment()? != m.commitment_hash {
                return Err("WAL_INTEGRITY_FAILURE:migration commitment".into());
            }
            Ok(Some(m.commitment_hash))
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => Ok(None),
        Err(e) => Err(e.to_string()),
    }
}

// ------------------------------------------------------------------------------- old state

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Chain {
    pub rows: u64,
    pub terminal_hash: String,
    pub first_previous: String,
    pub files: Vec<String>,
}

#[derive(Deserialize)]
struct RowLite {
    seq: u64,
    previous: String,
    hash: String,
}

fn seg_start(name: &str) -> u64 {
    name.strip_prefix("replay.")
        .and_then(|r| r.split('-').next())
        .and_then(|n| n.parse().ok())
        .unwrap_or(u64::MAX)
}

/// Verify the old hash chain's LINKAGE across the archive and the active log: contiguous sequence
/// numbers and every row's `previous` equal to the preceding row's `hash`. (Row contents are not
/// re-hashed: the old row encoding belongs to the old binary.) Streams; never loads a file whole.
pub fn scan_chain(state_dir: &Path) -> Result<Chain, String> {
    let mut files: Vec<PathBuf> = Vec::new();
    let archive = state_dir.join("wal-archive");
    if archive.is_dir() {
        let mut a: Vec<PathBuf> = std::fs::read_dir(&archive)
            .map_err(|e| e.to_string())?
            .filter_map(|x| x.ok().map(|x| x.path()))
            .filter(|p| p.extension().is_some_and(|e| e == "jsonl"))
            .collect();
        a.sort_by_key(|p| seg_start(&p.file_name().unwrap_or_default().to_string_lossy()));
        files.extend(a);
    }
    let active = state_dir.join("replay.jsonl");
    if active.exists() {
        files.push(active);
    }
    let mut prev_hash: Option<String> = None;
    let mut last_seq: Option<u64> = None;
    let mut rows = 0u64;
    let mut first_previous = String::new();
    for f in &files {
        let rd = BufReader::new(std::fs::File::open(f).map_err(|e| e.to_string())?);
        for (n, line) in rd.lines().enumerate() {
            let line = line.map_err(|e| e.to_string())?;
            if line.is_empty() {
                continue;
            }
            let r: RowLite = serde_json::from_str(&line)
                .map_err(|e| format!("OLD_WAL_ROW_UNPARSEABLE {}:{}: {e}", f.display(), n + 1))?;
            match (&prev_hash, last_seq) {
                (None, _) => first_previous = r.previous.clone(),
                (Some(h), Some(s)) => {
                    if r.seq != s + 1 {
                        return Err(format!(
                            "OLD_WAL_GAP: seq {} follows {s} in {}",
                            r.seq,
                            f.display()
                        ));
                    }
                    if &r.previous != h {
                        return Err(format!(
                            "OLD_WAL_CHAIN_BROKEN at seq {} in {}",
                            r.seq,
                            f.display()
                        ));
                    }
                }
                _ => unreachable!(),
            }
            prev_hash = Some(r.hash);
            last_seq = Some(r.seq);
            rows += 1;
        }
    }
    let terminal = prev_hash.ok_or("OLD_WAL_EMPTY")?;
    Ok(Chain {
        rows,
        terminal_hash: terminal,
        first_previous,
        files: files
            .iter()
            .map(|p| {
                p.file_name()
                    .unwrap_or_default()
                    .to_string_lossy()
                    .into_owned()
            })
            .collect(),
    })
}

/// Everything strategy-independent the old state carries, extracted generically (the old engine's
/// Rust types are not required to match the new ones).
#[derive(Debug, Clone)]
pub struct OldEconomics {
    pub snapshot_seq: u64,
    pub policy_hash: String,
    pub config_hash: String,
    pub epochs: Option<SizingEpochs>,
    pub loss: LossState,
    pub fee_audit: FeeAudit,
    pub authority: Authority,
    pub completed_trades_in_session: u32,
    pub session_trades_total: u32,
    pub account: serde_json::Value,
}

pub fn read_old_economics(
    state_dir: &Path,
    session_key: &str,
    chain: &Chain,
) -> Result<OldEconomics, String> {
    let snap_p = state_dir.join("snapshot.json");
    let snap: serde_json::Value =
        serde_json::from_slice(&std::fs::read(&snap_p).map_err(|e| format!("snapshot.json: {e}"))?)
            .map_err(|e| e.to_string())?;
    let seq = snap["seq"].as_u64().ok_or("snapshot seq")?;
    let eng = &snap["engine"];
    let epochs: Option<SizingEpochs> =
        serde_json::from_value(eng["epochs"].clone()).map_err(|e| format!("epochs: {e}"))?;
    if let Some(e) = &epochs {
        e.validate()
            .map_err(|x| format!("OLD_EPOCHS_INVALID:{x:?}"))?;
    }
    // the durable epochs file must agree with the log's view
    if let Ok(b) = std::fs::read(state_dir.join("sizing_epochs.json")) {
        let file: SizingEpochs = serde_json::from_slice(&b).map_err(|e| e.to_string())?;
        if Some(&file) != epochs.as_ref() {
            return Err("SIZING_EPOCHS_FILE_DISAGREES_WITH_WAL".into());
        }
    }
    let loss: LossState = serde_json::from_value(eng["loss"].clone()).unwrap_or_default();
    let fee_audit: FeeAudit = serde_json::from_value(eng["fee_audit"].clone()).unwrap_or_default();
    let authority: Authority = serde_json::from_value(eng["authority"].clone()).unwrap_or_default();
    // trades: a live trade can never be migrated; completed ones only count toward the session
    let mut in_session = 0u32;
    let mut total = 0u32;
    if let Some(games) = eng["games"].as_object() {
        for (id, g) in games {
            let t = &g["trade"];
            if t.is_null() {
                continue;
            }
            total += 1;
            if t["completed"].as_bool() != Some(true) {
                return Err(format!("OLD_STATE_HAS_OPEN_TRADE:{id}"));
            }
            let filled = t["book"]["orders"].as_array().is_some_and(|o| {
                o.iter().any(|x| {
                    x["spec"]["role"] == "Entry"
                        && x["fills"].as_array().is_some_and(|f| !f.is_empty())
                })
            });
            if filled && t["session"].as_str() == Some(session_key) {
                in_session += 1;
            }
        }
    }
    // rows after the snapshot must not be able to change anything imported
    let mut account = serde_json::json!({
        "cash_centicents": eng["account_cash_centicents"],
        "clean": eng["account_clean"],
        "observed_ms": eng["account_observed_ms"],
    });
    let active = state_dir.join("replay.jsonl");
    if active.exists() && chain.rows > 0 {
        let rd = BufReader::new(std::fs::File::open(&active).map_err(|e| e.to_string())?);
        for line in rd.lines() {
            let line = line.map_err(|e| e.to_string())?;
            if line.is_empty() {
                continue;
            }
            let r: serde_json::Value = serde_json::from_str(&line).map_err(|e| e.to_string())?;
            if r["seq"].as_u64().unwrap_or(0) <= seq {
                continue;
            }
            let kind = r["event"]["input"]["kind"].as_str().unwrap_or("?");
            if !NON_ECONOMIC_KINDS.contains(&kind) {
                return Err(format!(
                    "OLD_TAIL_HAS_ECONOMIC_ROW:{kind}@{}: restart the OLD binary to take a fresh snapshot first",
                    r["seq"]
                ));
            }
            if kind == "Account" {
                let i = &r["event"]["input"];
                account = serde_json::json!({
                    "cash_centicents": i["cash_centicents"],
                    "clean": i["clean"],
                    "observed_ms": i["observed_ms"],
                });
            }
        }
    }
    Ok(OldEconomics {
        snapshot_seq: seq,
        policy_hash: snap["policy_hash"].as_str().unwrap_or_default().into(),
        config_hash: snap["config_hash"].as_str().unwrap_or_default().into(),
        epochs,
        loss,
        fee_audit,
        authority,
        completed_trades_in_session: in_session,
        session_trades_total: total,
        account,
    })
}

pub fn imported_values(
    epochs: &Option<SizingEpochs>,
    loss: &LossState,
    fee: &FeeAudit,
    auth: &Authority,
    session: &str,
    session_filled: u32,
    account: serde_json::Value,
) -> Result<Imported, String> {
    let ep = epochs.as_ref().ok_or("NO_SIZING_EPOCH")?;
    let a = ep.active();
    let ids: BTreeSet<&String> = a.completions.iter().collect();
    let all_ids = serde_json::to_vec(&ids).map_err(|e| e.to_string())?;
    let total_completions: u64 = serde_json::to_value(ep).map_err(|e| e.to_string())?["epochs"]
        .as_array()
        .map_or(0, |v| {
            v.iter()
                .map(|e| e["completions"].as_array().map_or(0, |c| c.len() as u64))
                .sum()
        });
    Ok(Imported {
        sizing_epoch_id: a.number,
        frozen_epoch_equity_cents: a.starting_equity_cents,
        trade_budget_cents: a.trade_budget_cents,
        completion_count: total_completions,
        active_epoch_completions: a.completions.len() as u64,
        completion_count_mod_10: a.completions.len() as u64 % 10,
        completion_ids_sha256: sha256_hex(&all_ids),
        resizes: serde_json::to_value(ep).map_err(|e| e.to_string())?["resizes"]
            .as_array()
            .map_or(0, |r| r.len() as u64),
        session: session.to_string(),
        session_filled_trades: session_filled,
        realized_pnl_state: serde_json::json!({
            "epoch_realized_cc": loss.epoch_realized_cc,
            "epoch_peak_cc": loss.epoch_peak_cc,
            "epoch_number": loss.epoch_number,
        }),
        loss_breaker_state: serde_json::to_value(loss).map_err(|e| e.to_string())?,
        fee_audit_state: serde_json::to_value(fee).map_err(|e| e.to_string())?,
        authority_incidents: serde_json::to_value(&auth.incidents).map_err(|e| e.to_string())?,
        account_state_at_migration: account,
    })
}

/// The live engine's view of the same values (what a restarted process holds).
pub fn live_values(e: &Engine, session: &str) -> Result<Imported, String> {
    let filled = e
        .session_import
        .as_ref()
        .filter(|s| s.session == session)
        .map_or(0, |s| s.filled);
    imported_values(
        &e.epochs,
        &e.loss,
        &e.fee_audit,
        &e.authority,
        session,
        filled,
        serde_json::json!({
            "cash_centicents": e.account_cash_centicents,
            "clean": e.account_clean,
            "observed_ms": e.account_observed_ms,
        }),
    )
}

// ------------------------------------------------------------------------------- the move

pub struct Options {
    pub state_dir: PathBuf,
    pub policy: Policy,
    pub new_strategy_version: String,
    pub old_strategy_version: String,
    pub old_binary_sha256: String,
    pub now_ms: i64,
    pub dry_run: bool,
}

const QUARANTINE_ITEMS: [&str; 6] = [
    "replay.jsonl",
    "snapshot.json",
    "snapshot.prev.json",
    "wal_genesis.json",
    "wal-archive",
    "outbox",
];

fn manifest_entry(path: &Path, rel: &str, out: &mut Vec<String>) -> Result<(), String> {
    if path.is_dir() {
        let mut names: Vec<PathBuf> = std::fs::read_dir(path)
            .map_err(|e| e.to_string())?
            .filter_map(|x| x.ok().map(|x| x.path()))
            .collect();
        names.sort();
        for n in names {
            let r = format!(
                "{rel}/{}",
                n.file_name().unwrap_or_default().to_string_lossy()
            );
            manifest_entry(&n, &r, out)?;
        }
    } else {
        let mut h = Sha256::new();
        let mut f = std::fs::File::open(path).map_err(|e| e.to_string())?;
        let n = std::io::copy(&mut f, &mut h).map_err(|e| e.to_string())?;
        out.push(format!("{rel} {n} {}", hex(&h.finalize())));
    }
    Ok(())
}

pub fn quarantine_manifest(state_dir: &Path) -> Result<(String, Vec<String>), String> {
    let mut lines = Vec::new();
    for item in QUARANTINE_ITEMS {
        let p = state_dir.join(item);
        if p.exists() {
            manifest_entry(&p, item, &mut lines)?;
        }
    }
    Ok((sha256_hex(lines.join("\n").as_bytes()), lines))
}

fn write_atomic(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let tmp = path.with_extension("tmp");
    {
        use std::io::Write;
        let mut f = std::fs::File::create(&tmp).map_err(|e| e.to_string())?;
        f.write_all(bytes).map_err(|e| e.to_string())?;
        f.sync_all().map_err(|e| e.to_string())?;
    }
    std::fs::rename(&tmp, path).map_err(|e| e.to_string())?;
    if let Some(d) = path.parent()
        && let Ok(df) = std::fs::File::open(d)
    {
        let _ = df.sync_all();
    }
    Ok(())
}

#[derive(Debug)]
pub struct Outcome {
    pub record: MigrationRecord,
    pub chain: Chain,
    pub moved: Vec<String>,
    pub executed: bool,
}

/// Plan (always) and, unless `dry_run`, execute the migration. Requires the single-writer lease, so
/// the service must be stopped; refuses anything that is not provably flat and economically inert.
pub fn migrate(o: &Options) -> Result<Outcome, String> {
    let dir = &o.state_dir;
    let _lease = crate::lease::Lease::acquire(dir)?;
    if dir.join(MIGRATION_FILE).exists() {
        return Err("ALREADY_MIGRATED: wal_migration.json exists".into());
    }
    // flat evidence written by the old binary (engine proof, not an assumption)
    let status: serde_json::Value = serde_json::from_slice(
        &std::fs::read(dir.join("status.json")).map_err(|e| format!("status.json: {e}"))?,
    )
    .map_err(|e| e.to_string())?;
    let guard = &status["deploy_guard"];
    if guard["state"] != "FLAT" || guard["engine"]["flat"] != true {
        return Err(format!("OLD_STATE_NOT_PROVABLY_FLAT: {}", guard));
    }
    let chain = scan_chain(dir)?;
    let engine = Engine::new(o.policy.clone(), 0)?;
    let session = engine.session_key(o.now_ms)?;
    let old = read_old_economics(dir, &session, &chain)?;
    let ep = old.epochs.as_ref().ok_or("OLD_STATE_HAS_NO_SIZING_EPOCH")?;
    // completed trades of this session would need their history imported as a count
    let session_filled = old.completed_trades_in_session;
    let imported = imported_values(
        &old.epochs,
        &old.loss,
        &old.fee_audit,
        &old.authority,
        &session,
        session_filled,
        old.account.clone(),
    )?;
    let _ = ep;
    let (manifest_hash, manifest_lines) = quarantine_manifest(dir)?;
    let qname = format!("quarantine-first79-v2-{}", o.now_ms);
    let mut record = MigrationRecord {
        schema: MIGRATION_SCHEMA.into(),
        old_strategy_version: o.old_strategy_version.clone(),
        old_binary_sha256: o.old_binary_sha256.clone(),
        old_policy_hash: old.policy_hash.clone(),
        old_config_hash: old.config_hash.clone(),
        old_terminal_wal_hash: chain.terminal_hash.clone(),
        old_wal_row_count: chain.rows,
        old_snapshot_seq: old.snapshot_seq,
        quarantine_dir: qname.clone(),
        quarantine_manifest_hash: manifest_hash,
        migrated_at_ms: o.now_ms,
        new_strategy_version: o.new_strategy_version.clone(),
        imported,
        commitment_hash: String::new(),
    };
    record.commitment_hash = record.compute_commitment()?;
    let genesis = Genesis {
        schema: GENESIS_SCHEMA.into(),
        epochs: old.epochs.clone(),
        loss: old.loss.clone(),
        fee_audit: old.fee_audit.clone(),
        authority: old.authority.clone(),
        session_import: (session_filled > 0).then(|| SessionImport {
            session: session.clone(),
            filled: session_filled,
        }),
        migration: Some(record.clone()),
    };
    let moved: Vec<String> = QUARANTINE_ITEMS
        .iter()
        .filter(|i| dir.join(i).exists())
        .map(|s| s.to_string())
        .collect();
    if o.dry_run {
        return Ok(Outcome {
            record,
            chain,
            moved,
            executed: false,
        });
    }
    let q = dir.join(&qname);
    std::fs::create_dir(&q).map_err(|e| e.to_string())?;
    write_atomic(
        &q.join("MANIFEST.txt"),
        manifest_lines.join("\n").as_bytes(),
    )?;
    for item in &moved {
        std::fs::rename(dir.join(item), q.join(item)).map_err(|e| format!("move {item}: {e}"))?;
    }
    // new generation: genesis (full imported state) + the migration record the chain starts from
    write_atomic(
        &dir.join(GENESIS_FILE),
        &serde_json::to_vec_pretty(&genesis).map_err(|e| e.to_string())?,
    )?;
    write_atomic(
        &dir.join(MIGRATION_FILE),
        &serde_json::to_vec_pretty(&record).map_err(|e| e.to_string())?,
    )?;
    Ok(Outcome {
        record,
        chain,
        moved,
        executed: true,
    })
}

/// `v1-migrate-wal --state-dir D --contract C --old-binary-sha256 H [--old-strategy S] [--dry-run]`
pub fn cli(args: &[String]) -> Result<(), (i32, String)> {
    let run = || -> Result<(), String> {
        let mut get = std::collections::BTreeMap::new();
        let mut dry = false;
        let mut it = args.iter();
        while let Some(a) = it.next() {
            if a == "--dry-run" {
                dry = true;
            } else if let Some(k) = a.strip_prefix("--") {
                get.insert(
                    k.to_string(),
                    it.next().ok_or(format!("--{k} needs a value"))?.clone(),
                );
            }
        }
        let need = |k: &str| get.get(k).cloned().ok_or(format!("missing --{k}"));
        let contract: serde_json::Value =
            serde_json::from_slice(&std::fs::read(need("contract")?).map_err(|e| e.to_string())?)
                .map_err(|e| e.to_string())?;
        let policy: Policy = serde_json::from_value(contract["v1_runtime_policy"].clone())
            .map_err(|e| e.to_string())?;
        let now_ms = get
            .get("now-ms")
            .and_then(|s| s.parse().ok())
            .unwrap_or_else(crate::engine::now_ms);
        let out = migrate(&Options {
            state_dir: PathBuf::from(need("state-dir")?),
            policy,
            new_strategy_version: get
                .get("new-strategy")
                .cloned()
                .unwrap_or_else(|| momento_strategy_nba::live_v1::STRATEGY_VERSION.to_string()),
            old_strategy_version: get
                .get("old-strategy")
                .cloned()
                .unwrap_or_else(|| "FIRST78_LIVE_V5".into()),
            old_binary_sha256: need("old-binary-sha256")?,
            now_ms,
            dry_run: dry,
        })?;
        println!(
            "{}",
            serde_json::json!({
                "executed": out.executed,
                "moved": out.moved,
                "old_chain": {"rows": out.chain.rows, "terminal_hash": out.chain.terminal_hash, "files": out.chain.files.len()},
                "record": out.record,
            })
        );
        Ok(())
    };
    run().map_err(|e| (78, e))
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v1::pipeline::Pipeline;
    use crate::v1::testkit::{self, Rests};
    use chrono::TimeZone;
    use momento_strategy_nba::live_v1::Input;
    use std::time::Instant;

    const NOW: i64 = 1_791_182_000_000; // 2026-10-05 05:53Z = session 2026-10-04 (LA)

    fn h(n: u64) -> String {
        sha256_hex(format!("row{n}").as_bytes())
    }

    fn row(n: u64, kind: &str) -> String {
        serde_json::json!({
            "seq": n, "previous": if n == 1 { String::new() } else { h(n - 1) },
            "policy_hash": "oldpolicy", "config_hash": "oldconfig",
            "event": {"at_ms": n, "input": {"kind": kind}}, "actions": [], "hash": h(n)
        })
        .to_string()
    }

    fn epochs_with(completions: &[&str]) -> SizingEpochs {
        let at = chrono::Utc
            .with_ymd_and_hms(2026, 9, 30, 14, 58, 33)
            .unwrap();
        let mut e = SizingEpochs::new(5797, at, "recon-1".into()).unwrap();
        for c in completions {
            e.record_completion(c, true).unwrap();
        }
        e
    }

    struct Old {
        dir: PathBuf,
        epochs: SizingEpochs,
    }

    /// A previous-generation state directory as the old binary leaves it, hash chain included.
    fn old_dir(tag: &str, completions: &[&str], trades: serde_json::Value) -> Old {
        let dir = testkit::tmp(tag);
        std::fs::create_dir_all(dir.join("wal-archive")).unwrap();
        std::fs::create_dir_all(dir.join("outbox")).unwrap();
        std::fs::write(
            dir.join("wal-archive/replay.1-1.jsonl"),
            row(1, "Register") + "\n",
        )
        .unwrap();
        std::fs::write(
            dir.join("replay.jsonl"),
            [row(2, "Quote"), row(3, "Sports"), row(4, "Account")].join("\n") + "\n",
        )
        .unwrap();
        let epochs = epochs_with(completions);
        let loss = serde_json::json!({"session": "2026-10-04", "session_tripped": null, "epoch_number": 1,
            "epoch_realized_cc": -1234, "epoch_peak_cc": 777, "epoch_tripped": null});
        let snap = serde_json::json!({
            "schema": "first79_wal_snapshot_v1", "seq": 3, "last_hash": h(3), "last_ms": 3,
            "policy_hash": "oldpolicy", "config_hash": "oldconfig", "build_id": "old", "created_ms": 3,
            "engine": {
                "loss": loss, "fee_audit": {"compared": 4, "mismatches": 0, "unread": 1, "last": null, "last_mismatch": null},
                "policy": {}, "authority": {"incidents": {}}, "epochs": epochs,
                "games": trades, "account_clean": true, "account_observed_ms": 3, "account_cash_centicents": 575682
            }, "body_sha256": "x"
        });
        std::fs::write(dir.join("snapshot.json"), snap.to_string()).unwrap();
        std::fs::write(
            dir.join("sizing_epochs.json"),
            serde_json::to_vec(&epochs).unwrap(),
        )
        .unwrap();
        std::fs::write(
            dir.join("wal_genesis.json"),
            serde_json::to_vec(&epochs).unwrap(),
        )
        .unwrap();
        std::fs::write(dir.join("outbox/order_outbox.jsonl"), "").unwrap();
        std::fs::write(
            dir.join("status.json"),
            serde_json::json!({"deploy_guard": {"state": "FLAT", "engine": {"flat": true}}})
                .to_string(),
        )
        .unwrap();
        Old { dir, epochs }
    }

    fn opts(dir: &Path, dry: bool) -> Options {
        Options {
            state_dir: dir.to_path_buf(),
            policy: testkit::policy(),
            new_strategy_version: "FIRST79_LIVE_V2".into(),
            old_strategy_version: "FIRST78_LIVE_V5".into(),
            old_binary_sha256: "dcb3f080".into(),
            now_ms: NOW,
            dry_run: dry,
        }
    }

    fn open_new(dir: &Path) -> Pipeline<Rests> {
        let mut e = Engine::new(testkit::policy(), 0).unwrap();
        let g = load_genesis(&dir.join(GENESIS_FILE)).unwrap().unwrap();
        apply(&g, &mut e);
        Pipeline::open(dir, e, "newcfg", Rests, false, 4096, NOW).unwrap()
    }

    fn session() -> String {
        Engine::new(testkit::policy(), 0)
            .unwrap()
            .session_key(NOW)
            .unwrap()
    }

    #[test]
    fn migration_preserves_every_economic_value_chains_the_new_wal_and_survives_restart() {
        let completions: Vec<String> = (0..13).map(|i| format!("settle-{i}")).collect();
        let cs: Vec<&str> = completions.iter().map(String::as_str).collect();
        let old = old_dir("mig1", &cs, serde_json::json!({}));
        let before = migrate(&opts(&old.dir, true)).unwrap();
        assert!(
            !before.executed && old.dir.join("replay.jsonl").exists(),
            "dry run changes nothing"
        );
        let out = migrate(&opts(&old.dir, false)).unwrap();
        assert!(out.executed);
        let r = &out.record;
        assert_eq!(r.old_wal_row_count, 4);
        assert_eq!(r.old_terminal_wal_hash, h(4));
        assert_eq!(r.imported.sizing_epoch_id, 1);
        assert_eq!(r.imported.frozen_epoch_equity_cents, 5797);
        assert_eq!(r.imported.completion_count, 13);
        assert_eq!(r.imported.completion_count_mod_10, 3);
        assert_eq!(r.imported.realized_pnl_state["epoch_realized_cc"], -1234);
        // the old generation is preserved exactly, with a manifest
        let q = old.dir.join(&r.quarantine_dir);
        for f in [
            "replay.jsonl",
            "snapshot.json",
            "wal-archive",
            "outbox",
            "wal_genesis.json",
            "MANIFEST.txt",
        ] {
            assert!(q.join(f).exists(), "{f} preserved");
        }
        let (mh, _) = {
            // re-hash the quarantine: the manifest hash must reproduce from what was moved
            let mut lines = Vec::new();
            for item in QUARANTINE_ITEMS {
                if q.join(item).exists() {
                    manifest_entry(&q.join(item), item, &mut lines).unwrap();
                }
            }
            (sha256_hex(lines.join("\n").as_bytes()), lines)
        };
        assert_eq!(mh, r.quarantine_manifest_hash);
        // the new generation: the live engine holds the identical imported values, across restarts
        let imp = r.imported.clone();
        let p = open_new(&old.dir);
        assert_eq!(
            live_values(p.engine(), &session()).unwrap().sizing_epoch_id,
            imp.sizing_epoch_id
        );
        let mut p = p;
        let _ = p.feed(NOW + 1, Input::Tick, Instant::now());
        drop(p);
        let mut p = open_new(&old.dir);
        let _ = p.feed(NOW + 2, Input::Tick, Instant::now());
        let live = live_values(p.engine(), &session()).unwrap();
        for (a, b) in [
            (live.sizing_epoch_id, imp.sizing_epoch_id),
            (
                live.frozen_epoch_equity_cents,
                imp.frozen_epoch_equity_cents,
            ),
            (live.completion_count, imp.completion_count),
            (live.completion_count_mod_10, imp.completion_count_mod_10),
        ] {
            assert_eq!(a, b);
        }
        assert_eq!(live.completion_ids_sha256, imp.completion_ids_sha256);
        assert_eq!(live.realized_pnl_state, imp.realized_pnl_state);
        assert_eq!(live.fee_audit_state, imp.fee_audit_state);
        assert_eq!(live.authority_incidents, imp.authority_incidents);
        assert_eq!(p.engine().epochs.as_ref().unwrap(), &old.epochs);
        // the new chain's first row points at the migration commitment
        let first = std::fs::read_to_string(old.dir.join("replay.jsonl")).unwrap();
        let first: serde_json::Value = serde_json::from_str(first.lines().next().unwrap()).unwrap();
        assert_eq!(first["previous"], r.commitment_hash);
        assert_eq!(chain_start(&old.dir).unwrap().unwrap(), r.commitment_hash);
    }

    #[test]
    fn a_completed_trade_in_the_current_session_becomes_an_imported_session_count() {
        let trade = serde_json::json!({"G": {"trade": {"completed": true, "session": session(),
            "book": {"orders": [{"spec": {"role": "Entry"}, "fills": [{"count": 1}]}]}}}});
        let old = old_dir("mig2", &[], trade);
        let out = migrate(&opts(&old.dir, false)).unwrap();
        assert_eq!(out.record.imported.session_filled_trades, 1);
        let g = load_genesis(&old.dir.join(GENESIS_FILE)).unwrap().unwrap();
        assert_eq!(g.session_import.unwrap().filled, 1);
        // a trade of an EARLIER session does not count
        let t2 = serde_json::json!({"G": {"trade": {"completed": true, "session": "2020-01-01",
            "book": {"orders": [{"spec": {"role": "Entry"}, "fills": [{"count": 1}]}]}}}});
        let old2 = old_dir("mig2b", &[], t2);
        assert_eq!(
            migrate(&opts(&old2.dir, true))
                .unwrap()
                .record
                .imported
                .session_filled_trades,
            0
        );
    }

    #[test]
    fn refusals_fail_closed_and_change_nothing() {
        // an open trade can never be migrated
        let open = serde_json::json!({"G": {"trade": {"completed": false, "session": "x", "book": {"orders": []}}}});
        let o = old_dir("mig3a", &[], open);
        assert!(
            migrate(&opts(&o.dir, false))
                .unwrap_err()
                .starts_with("OLD_STATE_HAS_OPEN_TRADE")
        );
        assert!(o.dir.join("replay.jsonl").exists() && !o.dir.join(MIGRATION_FILE).exists());
        // a broken hash chain
        let o = old_dir("mig3b", &[], serde_json::json!({}));
        let text = std::fs::read_to_string(o.dir.join("replay.jsonl")).unwrap();
        let mut lines: Vec<String> = text.lines().map(String::from).collect();
        lines[1] = lines[1].replace(&h(2), &h(99)); // row 3 no longer points at row 2
        std::fs::write(o.dir.join("replay.jsonl"), lines.join("\n") + "\n").unwrap();
        assert!(
            migrate(&opts(&o.dir, false))
                .unwrap_err()
                .contains("OLD_WAL_CHAIN_BROKEN")
        );
        // a missing row whose neighbours still link (a gap, not a break)
        let o = old_dir("mig3g", &[], serde_json::json!({}));
        let text = std::fs::read_to_string(o.dir.join("replay.jsonl")).unwrap();
        let mut lines: Vec<String> = text.lines().map(String::from).collect();
        lines.remove(1); // drop seq 3
        lines[1] = lines[1].replace(&h(3), &h(2)); // seq 4 now claims to follow seq 2
        std::fs::write(o.dir.join("replay.jsonl"), lines.join("\n") + "\n").unwrap();
        assert!(
            migrate(&opts(&o.dir, false))
                .unwrap_err()
                .contains("OLD_WAL_GAP")
        );
        // an economic row after the snapshot
        let o = old_dir("mig3c", &[], serde_json::json!({}));
        let t = std::fs::read_to_string(o.dir.join("replay.jsonl"))
            .unwrap()
            .replace("Account", "Complete");
        std::fs::write(o.dir.join("replay.jsonl"), t).unwrap();
        assert!(
            migrate(&opts(&o.dir, false))
                .unwrap_err()
                .starts_with("OLD_TAIL_HAS_ECONOMIC_ROW")
        );
        // not provably flat
        let o = old_dir("mig3d", &[], serde_json::json!({}));
        std::fs::write(
            o.dir.join("status.json"),
            r#"{"deploy_guard":{"state":"EXPOSED","engine":{"flat":false}}}"#,
        )
        .unwrap();
        assert!(
            migrate(&opts(&o.dir, false))
                .unwrap_err()
                .starts_with("OLD_STATE_NOT_PROVABLY_FLAT")
        );
        // the durable epochs file disagrees with the log
        let o = old_dir("mig3e", &[], serde_json::json!({}));
        std::fs::write(
            o.dir.join("sizing_epochs.json"),
            serde_json::to_vec(&epochs_with(&["z"])).unwrap(),
        )
        .unwrap();
        assert_eq!(
            migrate(&opts(&o.dir, false)).unwrap_err(),
            "SIZING_EPOCHS_FILE_DISAGREES_WITH_WAL"
        );
        // a running service holds the lease
        let o = old_dir("mig3f", &[], serde_json::json!({}));
        let _held = crate::lease::Lease::acquire(&o.dir).unwrap();
        assert!(
            migrate(&opts(&o.dir, false))
                .unwrap_err()
                .starts_with("ALREADY_RUNNING")
        );
    }

    #[test]
    fn it_cannot_run_twice_and_a_tampered_record_is_refused() {
        let o = old_dir("mig4", &["a"], serde_json::json!({}));
        migrate(&opts(&o.dir, false)).unwrap();
        assert_eq!(
            migrate(&opts(&o.dir, false)).unwrap_err(),
            "ALREADY_MIGRATED: wal_migration.json exists"
        );
        let p = o.dir.join(GENESIS_FILE);
        let t = std::fs::read_to_string(&p)
            .unwrap()
            .replace("\"sizing_epoch_id\": 1", "\"sizing_epoch_id\": 2");
        assert!(
            parse_genesis(t.as_bytes())
                .unwrap_err()
                .contains("COMMITMENT_MISMATCH")
        );
        let m = o.dir.join(MIGRATION_FILE);
        let t = std::fs::read_to_string(&m)
            .unwrap()
            .replace("\"old_wal_row_count\": 4", "\"old_wal_row_count\": 5");
        std::fs::write(&m, t).unwrap();
        assert!(
            chain_start(&o.dir)
                .unwrap_err()
                .contains("migration commitment")
        );
    }
}
