//! Supervised FIRST78 Live V1 loop. Production orders stay compiled out.

use std::collections::VecDeque;
use std::path::Path;
use std::time::{Duration, Instant};

use momento_strategy_nba::live_v1::{Engine, Input, Mapping, Policy, Quote, Sport};
use momento_strategy_nba::p5::Manifest;
use momento_strategy_nba::portfolio_v1::{Incident, Priority};
use momento_strategy_nba::sizing_epoch::SizingEpochs;
use serde::Serialize;
use sha2::{Digest, Sha256};

use crate::config::Config;
use crate::journal::write_json_atomic;
use crate::ledger::Ledger;
use crate::public::Public;
use crate::recon::Reconciler;
use crate::v1::alerts::{Alert, AlertOutbox, JournalSink};
use crate::v1::discovery::pair_from_event;
use crate::v1::espn;
use crate::v1::evidence;
use crate::v1::ingest::{Caps, Class, IngestQueue, TelemetryQueue};
use crate::v1::mapping::{self, MappingStatus, PersistedMapping, TeamCatalog};
use crate::v1::pipeline::{Pipeline, ShadowBoundary};
use crate::venue;

const ORDER_CAP: usize = 1024;
const ESPN_PER_TICK: usize = 24;
const QUOTES_PER_TICK: usize = 24;
/// Wall-clock budget for one polling pass; leaves room in the tick for reconciliation.
const ESPN_TICK_BUDGET: Duration = Duration::from_secs(8);
const TELEMETRY_CAP: usize = 1024;

#[derive(Clone, Debug, Serialize)]
pub struct ControlRoom {
    pub mode: &'static str,
    pub production_orders_compiled: bool,
    pub armed: bool,
    pub executing: bool,
    pub policy_hash: String,
    pub config_hash: String,
    pub identity: serde_json::Value,
    pub authorization: serde_json::Value,
    pub latency: serde_json::Value,
    pub queue: serde_json::Value,
    pub durability: serde_json::Value,
    pub alert_delivery: serde_json::Value,
    pub account: serde_json::Value,
    pub authority: serde_json::Value,
    pub epochs: serde_json::Value,
    pub p5: serde_json::Value,
    pub drevo: &'static str,
    pub positman: &'static str,
    pub discovery: serde_json::Value,
    pub espn: serde_json::Value,
    pub emergency_ladder: serde_json::Value,
    pub owner_blanks: serde_json::Value,
    pub implemented: bool,
    pub tested: bool,
    pub connected: bool,
    pub reconciled: bool,
    pub deployed: bool,
    pub healthy: bool,
    pub ingest_queue: usize,
    pub outbox_len: usize,
    pub alerts_pending: usize,
    pub backpressure: Option<String>,
    pub fractional_fills: &'static str,
}

pub fn run_supervised(cfg: &Config, state_dir: &Path, secret: Option<&Path>) -> Result<(), String> {
    if venue::PRODUCTION_ORDERS_COMPILED {
        return Err("V1_REFUSES_COMPILED_PRODUCTION_UNTIL_GATES".into());
    }
    let policy = load_policy(&cfg.contract_path)?;
    policy.validate()?;
    let policy_hash = hex(&serde_json::to_vec(&policy).map_err(|e| e.to_string())?);
    let config_hash = hex(&std::fs::read(
        std::env::var("MOMENTO_NBA_CONFIG")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|_| std::path::PathBuf::from("config/nba-001.toml")),
    )
    .unwrap_or_default());
    // V1 never reads Config.capital / FIRST78_67 reference bankrolls.
    let _ = &cfg.capital;
    let mut public = Public::production();
    let mappings = load_explicit_mappings(state_dir);
    let mut exec = Ledger::open(state_dir, "execution.jsonl")?;
    let mut port = Ledger::open(state_dir, "portfolio.jsonl")?;
    let mut dev = Ledger::open(state_dir, "development.jsonl")?;
    let mut alerts = AlertOutbox::open(&state_dir.join("alerts"), TELEMETRY_CAP)?;
    let mut recon = Reconciler::from_secret_file(secret);
    let p5 = load_p5(state_dir);
    let now0 = crate::engine::now_ms();

    // Durable pipeline: the same path production will use, with the shadow boundary. Everything
    // the engine decides is committed (fsync) before it is published or acted on.
    let (mut pipe, wal_recovery) = open_pipeline(state_dir, &policy, &config_hash, now0)?;
    if let Some(reason) = &wal_recovery {
        alerts
            .raise(Alert::new(
                "wal-quarantined",
                now0,
                Priority::P0,
                "WAL_QUARANTINED_SHADOW_RESTARTED_FRESH",
                reason,
            ))
            .ok();
    }
    let mut queue = IngestQueue::new(Caps::default());
    let mut telemetry = TelemetryQueue::new(256);
    let mut staged: VecDeque<Input> = VecDeque::new();
    let mut ticks = 0u64;
    let mut evidence_error: Option<String> = None;
    let mut evidence_written = 0usize;
    let tick = Duration::from_secs(cfg.tick_seconds.max(5));
    let binary_sha256 = std::env::current_exe()
        .ok()
        .and_then(|exe| std::fs::read(exe).ok())
        .map(|b| hex(&b))
        .unwrap_or_else(|| "UNAVAILABLE".into());
    loop {
        ticks += 1;
        let now = crate::engine::now_ms();
        if queue.pressure() {
            let evidence = format!("q={}", queue.len());
            let _ = queue.push(
                Input::Incident {
                    incident: Incident {
                        id: "ingest-backpressure".into(),
                        priority: Priority::P1,
                        state: momento_strategy_nba::portfolio_v1::PortfolioState::NoNewEntries,
                        evidence_id: evidence.clone(),
                        first_seen_ms: now,
                    },
                },
                Instant::now(),
            );
            alerts
                .raise(Alert::new(
                    "ingest-backpressure",
                    now,
                    Priority::P1,
                    "INGEST_BACKPRESSURE",
                    &evidence,
                ))
                .ok();
        }
        if ticks == 1 || ticks % 4 == 0 {
            let started = Instant::now();
            let report = recon.reconcile(now, format!("recon-{now}"));
            if report.ok {
                pipe.metrics.recon_succeeded(started.elapsed());
            }
            if let Some(snap) = report.snapshot.clone() {
                if let Ok(eq) = snap.equity() {
                    let equity_cents = u64::try_from(eq / 100).unwrap_or(0);
                    staged.push_back(Input::Account {
                        clean: report.ok,
                        cash_centicents: snap.cash,
                        equity_cents,
                        snapshot_id: snap.id.clone(),
                        observed_ms: snap.observed_ms,
                    });
                }
            } else {
                staged.push_back(Input::Account {
                    clean: false,
                    cash_centicents: 0,
                    equity_cents: 0,
                    snapshot_id: String::new(),
                    observed_ms: now,
                });
            }
            port.append(
                now,
                "ACCOUNT_RECON",
                serde_json::to_value(&report).unwrap_or_default(),
                &policy_hash,
                &config_hash,
                "nba-001",
            )?;
        }
        let espn_obs = poll_espn(pipe.engine(), now, ticks, &mut staged);
        if ticks == 1 || ticks % 2 == 0 {
            refresh_quotes(&mut public, pipe.engine(), now, ticks, &mut staged);
        }
        if ticks == 1 || ticks % 20 == 0 {
            let discovered = discover_and_register(
                &mut public,
                pipe.engine(),
                &cfg.series,
                &mappings,
                &p5,
                now,
                &mut staged,
                &state_dir.join("espn_mappings.json"),
            );
            dev.append(
                now,
                "V1_DISCOVERY",
                discovered,
                &policy_hash,
                &config_hash,
                "nba-001",
            )?;
        }
        staged.push_back(Input::Tick);
        // Receipt time is taken when the data enters the queue.
        let exposed: Vec<String> = pipe
            .engine()
            .games
            .iter()
            .filter(|(_, g)| {
                g.trade.as_ref().is_some_and(|t| {
                    t.book.orders.iter().any(|o| !o.is_settled())
                        || t.book.exposure().original_long > 0
                })
            })
            .map(|(id, _)| id.clone())
            .collect();
        queue.set_exposed(exposed);
        for input in staged.drain(..) {
            queue
                .push(input, Instant::now())
                .map_err(|e| format!("INGEST_CRITICAL_OVERFLOW:{e:?}"))?;
        }
        while let Some((input, recv)) = queue.pop() {
            pipe.metrics.queue_age.record(recv.elapsed());
            pipe.feed(now, input, recv)?;
            persist_epochs(pipe.engine(), state_dir)?;
        }
        pipe.reconcile_orders(now)?;
        for (at, action) in pipe.action_log.drain(..) {
            exec.append(
                at,
                "V1_ACTION",
                serde_json::to_value(&action).unwrap_or_default(),
                &policy_hash,
                &config_hash,
                "nba-001",
            )?;
        }
        telemetry.push(serde_json::json!({"tick": ticks, "queue": queue.len()}));
        let _ = telemetry.drain_some(64);
        let (delivered, failed) = alerts.deliver_pending(&mut JournalSink, now);
        let ctx = evidence::Context {
            mode: "FIRST78_LIVE_V1_SHADOW",
            build_id: option_env!("NBA001_BUILD_ID").unwrap_or("local"),
            binary_sha256: &binary_sha256,
            policy_hash: &policy_hash,
            config_hash: &config_hash,
            latency: pipe.metrics.snapshot(),
        };
        match evidence::write_due(state_dir, pipe.engine(), &ctx) {
            Ok(w) => evidence_written += w.len(),
            Err(e) => evidence_error = Some(e),
        }
        let engine = pipe.engine();
        let room = ControlRoom {
            mode: "FIRST78_LIVE_V1_SHADOW",
            production_orders_compiled: venue::PRODUCTION_ORDERS_COMPILED,
            armed: false,
            executing: false,
            policy_hash: policy_hash.clone(),
            config_hash: config_hash.clone(),
            identity: serde_json::json!({
                "git_sha": option_env!("NBA001_GIT_SHA").unwrap_or("UNAVAILABLE"),
                "build_id": option_env!("NBA001_BUILD_ID").unwrap_or("local"),
                "binary_sha256": binary_sha256,
                "service_version": env!("CARGO_PKG_VERSION"),
                "unit": "momento-nba-001.service",
                "host": std::fs::read_to_string("/etc/hostname").map(|h| h.trim().to_string()).unwrap_or_else(|_| "UNAVAILABLE".into()),
                "mode": "FIRST78_LIVE_V1_SHADOW",
            }),
            authorization: serde_json::json!({
                "PRODUCTION_CAPABLE_BUILD": venue::PRODUCTION_ORDERS_COMPILED,
                "PRODUCTION_ADAPTER_ON_HOST": false,
                "RUNTIME_AUTHORIZED": false,
                "ORCHESTRA_AUTHORIZED": false,
                "ARMED": false,
                "EXECUTING": false,
                "note": "all authorization fields are constants in this build; none can be set by config or controls",
            }),
            latency: pipe.metrics.snapshot(),
            queue: serde_json::json!({
                "depth": queue.len(),
                "critical": queue.depth(Class::Critical),
                "risk": queue.depth(Class::Risk),
                "exposed": queue.depth(Class::Exposed),
                "market": queue.depth(Class::Market),
                "accepted": queue.stats.accepted,
                "coalesced": queue.stats.coalesced,
                "dropped": queue.stats.dropped,
                "gaps_injected": queue.stats.gaps_injected,
                "max_depth": queue.stats.max_depth,
                "telemetry_dropped": telemetry.dropped,
            }),
            durability: serde_json::json!({
                "wal_seq": pipe.wal.seq(),
                "wal_healthy": pipe.wal.is_healthy(),
                "repaired_tail_bytes": pipe.recovery.repaired_tail_bytes,
                "recovery_requeued_intents": pipe.recovery.requeued_intents,
                "recovery_reconciled_orders": pipe.recovery.reconciled_orders,
                "recovery_unknown_left": pipe.recovery.unknown_left,
                "wal_quarantine": wal_recovery,
                "evidence_packages_written": evidence_written,
                "evidence_error": evidence_error,
            }),
            alert_delivery: serde_json::json!({
                "channel": "journald",
                "delivered_now": delivered,
                "failed_now": failed,
            }),
            account: serde_json::json!({
                "clean": engine.account_clean,
                "cash_centicents": engine.account_cash_centicents,
                "epochs": engine.epochs.is_some(),
            }),
            authority: serde_json::to_value(&engine.authority).unwrap_or_default(),
            epochs: serde_json::to_value(&engine.epochs).unwrap_or_default(),
            p5: serde_json::to_value(&p5).unwrap_or_default(),
            drevo: "UNAVAILABLE",
            positman: "UNAVAILABLE",
            discovery: serde_json::json!({
                "explicit_mappings": mappings.len(),
                "name_join": "REFUSED",
            }),
            espn: espn_obs.clone(),
            emergency_ladder: serde_json::json!({
                "status": "RESOLVED_OWNER",
                "start_cents": 25,
                "floor_cents": 1,
                "rule": "residual original A YES reduce-only IOC 25 then 24 … 1",
            }),
            owner_blanks: serde_json::json!([
                "session_boundary_and_eight_trade_count",
                "entry_reprice_timing",
                "deterioration_comparator",
                "hedge_timeout_retry_limits",
                "exposure_drawdown_limits"
            ]),
            implemented: true,
            tested: true,
            connected: engine.account_clean
                || espn_obs.get("polled").and_then(|v| v.as_u64()).unwrap_or(0) > 0,
            reconciled: engine.account_clean,
            deployed: true,
            healthy: engine.account_clean && pipe.wal.is_healthy() && !queue.pressure(),
            ingest_queue: queue.len(),
            fractional_fills: "HUNDREDTHS_LEDGER",
            outbox_len: pipe.outbox.len(),
            alerts_pending: alerts.pending(),
            backpressure: queue.pressure().then(|| "INGEST_NEAR_CAPACITY".to_string()),
        };
        let room_v = serde_json::to_value(&room).map_err(|e| e.to_string())?;
        write_json_atomic(&state_dir.join("v1_control_room.json"), &room_v)?;
        let contract_file_sha = hex(&std::fs::read(&cfg.contract_path).unwrap_or_default());
        write_json_atomic(
            &state_dir.join("status.json"),
            &serde_json::json!({
                "heartbeat_at": now / 1000,
                "binary_sha256": binary_sha256,
                "config_mode": "first78_live_v1",
                "contract_sha256": contract_file_sha,
                "submits": false,
                "production_orders_compiled": venue::PRODUCTION_ORDERS_COMPILED,
                "mode": "FIRST78_LIVE_V1_SHADOW",
                "armed": false,
                "executing": false,
            }),
        )?;
        if ticks == 1 {
            dev.append(
                now,
                "V1_SUPERVISOR_START",
                serde_json::json!({
                    "production_orders_compiled": false,
                    "wal_seq": pipe.wal.seq(),
                    "repaired_tail_bytes": pipe.recovery.repaired_tail_bytes,
                    "wal_quarantine": wal_recovery,
                }),
                &policy_hash,
                &config_hash,
                "nba-001",
            )?;
        }
        if std::env::var("MOMENTO_NBA_V1_ONCE").ok().as_deref() == Some("1") {
            return Ok(());
        }
        std::thread::sleep(tick);
    }
}

/// Open the durable pipeline. Replay needs the same starting engine every time, so epochs are
/// seeded from `wal_genesis.json`, captured when the log is first created. In shadow, a log that
/// cannot be trusted (hash/policy/config mismatch, divergence) is set aside, never deleted, and the
/// supervisor restarts fresh with a P0 alert. A lease conflict or any other error always fails.
fn open_pipeline(
    state_dir: &Path,
    policy: &Policy,
    config_hash: &str,
    now_ms: i64,
) -> Result<(Pipeline<ShadowBoundary>, Option<String>), String> {
    let wal_path = state_dir.join("replay.jsonl");
    let genesis_path = state_dir.join("wal_genesis.json");
    let make_engine = |regenerate: bool| -> Result<Engine, String> {
        let mut e = Engine::new(policy.clone(), 0)?;
        if regenerate {
            restore_epochs(&mut e, state_dir);
            let v = serde_json::to_value(&e.epochs).map_err(|x| x.to_string())?;
            write_json_atomic(&genesis_path, &v)?;
        } else if let Ok(bytes) = std::fs::read(&genesis_path) {
            if let Ok(Some(ep)) = serde_json::from_slice::<Option<SizingEpochs>>(&bytes) {
                if ep.validate().is_ok() {
                    e.epochs = Some(ep);
                }
            }
        }
        Ok(e)
    };
    let fresh = !wal_path.exists()
        || std::fs::metadata(&wal_path)
            .map(|m| m.len() == 0)
            .unwrap_or(true);
    let open = |e: Engine| {
        Pipeline::open(
            state_dir,
            e,
            config_hash,
            ShadowBoundary,
            true,
            ORDER_CAP,
            now_ms,
        )
    };
    match open(make_engine(fresh)?) {
        Ok(p) => Ok((p, None)),
        Err(e) => {
            let integrity = ["WAL_INTEGRITY_FAILURE", "REPLAY_DIVERGENCE", "WAL_ROW:"]
                .iter()
                .any(|k| e.contains(k));
            if !integrity || venue::PRODUCTION_ORDERS_COMPILED {
                return Err(e);
            }
            let stamp = now_ms;
            for name in ["replay.jsonl", "wal_genesis.json"] {
                let from = state_dir.join(name);
                if from.exists() {
                    std::fs::rename(&from, state_dir.join(format!("{name}.quarantined-{stamp}")))
                        .map_err(|x| x.to_string())?;
                }
            }
            let outbox_dir = state_dir.join("outbox");
            if outbox_dir.exists() {
                std::fs::rename(
                    &outbox_dir,
                    state_dir.join(format!("outbox.quarantined-{stamp}")),
                )
                .map_err(|x| x.to_string())?;
            }
            let p = open(make_engine(true)?)?;
            Ok((p, Some(e)))
        }
    }
}

fn load_policy(path: &Path) -> Result<Policy, String> {
    let raw = std::fs::read(path).map_err(|e| e.to_string())?;
    let v: serde_json::Value = serde_json::from_slice(&raw).map_err(|e| e.to_string())?;
    if let Some(p) = v.get("v1_runtime_policy") {
        return serde_json::from_value(p.clone()).map_err(|e| e.to_string());
    }
    Err("V1_RUNTIME_POLICY_MISSING".into())
}

fn load_p5(state_dir: &Path) -> serde_json::Value {
    let candidates = [
        state_dir.join("p5_membership_2026_27.json"),
        Path::new("research/vital/bots/nba-001/ncaab/p5_membership_2026_27.json").to_path_buf(),
    ];
    for p in candidates {
        if let Ok(raw) = std::fs::read_to_string(&p) {
            return match Manifest::parse(&raw) {
                Ok(m) => match m.validate() {
                    Ok(()) => {
                        serde_json::json!({"status":"VERIFIED","path":p.display().to_string()})
                    }
                    Err(e) => {
                        serde_json::json!({"status":format!("{e:?}"),"path":p.display().to_string()})
                    }
                },
                Err(e) => serde_json::json!({"status":"PARSE_ERROR","error":e}),
            };
        }
    }
    serde_json::json!({"status":"EVIDENCE_INCOMPLETE"})
}

fn restore_epochs(engine: &mut Engine, state_dir: &Path) {
    let path = state_dir.join("sizing_epochs.json");
    let Ok(bytes) = std::fs::read(&path) else {
        return;
    };
    let Ok(state) = serde_json::from_slice::<SizingEpochs>(&bytes) else {
        return;
    };
    if state.validate().is_ok() {
        engine.epochs = Some(state);
    }
}

/// Games to service this tick. Games that are live or hold exposure are always first; the rest
/// rotate so no game is starved by sort order. (A fixed 8-game cut-off used to leave the later
/// half of a slate permanently unpolled.)
fn service_order(engine: &Engine, ticks: u64, cap: usize) -> Vec<String> {
    let (mut hot, mut cold): (Vec<String>, Vec<String>) = (Vec::new(), Vec::new());
    for (id, g) in &engine.games {
        let live = g.sports.as_ref().is_some_and(|s| s.status == "in") || g.trade.is_some();
        if live {
            hot.push(id.clone());
        } else {
            cold.push(id.clone());
        }
    }
    if !cold.is_empty() {
        let n = cold.len();
        cold.rotate_left((ticks as usize).wrapping_mul(cap.max(1)) % n);
    }
    hot.extend(cold);
    hot.truncate(cap);
    hot
}

fn poll_espn(
    engine: &Engine,
    now: i64,
    ticks: u64,
    ingest: &mut VecDeque<Input>,
) -> serde_json::Value {
    let mut polled = 0u32;
    let mut applied = 0u32;
    let mut season: Vec<serde_json::Value> = Vec::new();
    let mut errors = 0u32;
    let mut skipped_empty = 0u32;
    let started = Instant::now();
    for id in service_order(engine, ticks, ESPN_PER_TICK) {
        let Some(game) = engine.games.get(&id) else {
            continue;
        };
        if started.elapsed() > ESPN_TICK_BUDGET {
            break;
        }
        if game.mapping.espn_event_id.is_empty() {
            skipped_empty += 1;
            continue;
        }
        let event_id = game.mapping.espn_event_id.as_str();
        match espn::fetch(&game.mapping) {
            Ok(raw) => {
                polled += 1;
                if let Some(label) = espn::season_type(&raw) {
                    season.push(serde_json::json!({
                        "event_id": game.mapping.event_id,
                        "espn_event_id": event_id,
                        "season_type": label,
                    }));
                }
                match espn::parse_summary(&raw, &game.mapping, now) {
                    Ok(state) => {
                        ingest.push_back(Input::Sports { state });
                        applied += 1;
                    }
                    Err(_) => errors += 1,
                }
            }
            Err(_) => errors += 1,
        }
    }
    serde_json::json!({
        "authority": "ESPN_SPORTS_CLOCK",
        "exchange_authority": "KALSHI",
        "name_join": "REFUSED",
        "polled": polled,
        "applied": applied,
        "errors": errors,
        "skipped_empty_espn_id": skipped_empty,
        "season_observation": season,
        "calendar_switch": "REFUSED",
        "note": "PRESEASON and REGULAR use the same Q3 window. October 20 is not a rule change.",
    })
}

fn refresh_quotes(
    public: &mut crate::public::Public,
    engine: &Engine,
    now: i64,
    ticks: u64,
    ingest: &mut VecDeque<Input>,
) {
    let started = Instant::now();
    for id in service_order(engine, ticks, QUOTES_PER_TICK) {
        let Some(game) = engine.games.get(&id) else {
            continue;
        };
        if started.elapsed() > ESPN_TICK_BUDGET {
            break;
        }
        let Ok(ev) = public.event(&game.mapping.event_id, now) else {
            continue;
        };
        for (side, ticker) in game.mapping.tickers.iter().enumerate() {
            let Some(m) = ev.markets.iter().find(|m| m.desc.ticker == *ticker) else {
                continue;
            };
            let (Some(bid), Some(ask)) = (m.yes_bid_cents, m.yes_ask_cents) else {
                continue;
            };
            ingest.push_back(Input::Quote {
                event_id: game.mapping.event_id.clone(),
                quote: Quote {
                    side,
                    bid,
                    ask,
                    receive_ms: now,
                    exchange_ms: None,
                },
            });
        }
    }
}

fn persist_epochs(engine: &Engine, state_dir: &Path) -> Result<(), String> {
    let Some(epochs) = engine.epochs.as_ref() else {
        return Ok(());
    };
    let value = serde_json::to_value(epochs).map_err(|e| e.to_string())?;
    write_json_atomic(&state_dir.join("sizing_epochs.json"), &value)
}

fn load_explicit_mappings(state_dir: &Path) -> Vec<PersistedMapping> {
    let candidates = [
        state_dir.join("espn_mappings.json"),
        Path::new("research/vital/bots/nba-001/strategy/espn_mappings.json").to_path_buf(),
    ];
    for p in candidates {
        let rows = mapping::load_store(&p);
        if !rows.is_empty() || p.exists() {
            return rows
                .into_iter()
                .filter(|m| m.status == MappingStatus::Verified)
                .filter(|m| {
                    !m.event_id.is_empty()
                        && !m.espn_event_id.is_empty()
                        && m.espn_team_ids[0] != m.espn_team_ids[1]
                })
                .collect();
        }
    }
    Vec::new()
}

fn discover_and_register(
    public: &mut Public,
    engine: &Engine,
    series: &str,
    mappings: &[PersistedMapping],
    p5: &serde_json::Value,
    now: i64,
    ingest: &mut VecDeque<Input>,
    store_path: &Path,
) -> serde_json::Value {
    let now_s = now / 1000;
    let events = match public.open_events(series, now_s) {
        Ok(v) => v,
        Err(e) => {
            return serde_json::json!({
                "availability": "UNAVAILABLE",
                "series": series,
                "error": e,
            });
        }
    };
    let catalog = TeamCatalog::load();
    let catalog_error = catalog.as_ref().err().cloned();
    let mut scoreboard_errors = 0u32;
    let catalog = catalog.ok();
    let mut store = mapping::load_store(store_path);
    let p5_verified = p5.get("status").and_then(|s| s.as_str()) == Some("VERIFIED");
    let mut accepted = 0u32;
    let mut refused = 0u32;
    let mut proposed = 0u32;
    let mut ambiguous = 0u32;
    for ev in &events {
        let payload = serde_json::json!({
            "event_ticker": ev.desc.event_ticker,
            "mutually_exclusive": ev.desc.mutually_exclusive.unwrap_or(false),
            "markets": ev.markets.iter().map(|m| serde_json::json!({
                "ticker": m.desc.ticker,
                "exchange_index": m.desc.exchange_index,
            })).collect::<Vec<_>>(),
        });
        let Ok(pair) = pair_from_event(&payload) else {
            refused += 1;
            continue;
        };
        if !pair.complement_ok {
            refused += 1;
            continue;
        }
        if let (Some(cat), Ok(parsed)) = (
            catalog.as_ref(),
            mapping::parse_kxnbagame_ticker(&pair.event_ticker),
        ) {
            let ymd = mapping::scoreboard_date(parsed.date);
            let fetched = espn::fetch_scoreboard("nba", &ymd);
            if fetched.is_err() {
                scoreboard_errors += 1;
            }
            if let Ok(raw) = fetched {
                if let Ok(board) = mapping::parse_scoreboard(&raw) {
                    let row = mapping::propose(
                        &parsed,
                        pair.tickers.clone(),
                        cat,
                        &board,
                        now,
                        ev.markets
                            .first()
                            .and_then(|m| m.desc.expected_expiration_time.as_deref()),
                    );
                    if row.status == MappingStatus::Ambiguous {
                        ambiguous += 1;
                    } else {
                        proposed += 1;
                    }
                    mapping::upsert(&mut store, row);
                }
            }
        }
        let Some(map) = mappings
            .iter()
            .chain(store.iter())
            .find(|m| m.event_id == pair.event_ticker && m.status == MappingStatus::Verified)
        else {
            refused += 1;
            continue;
        };
        if engine.games.contains_key(&pair.event_ticker) {
            continue;
        }
        let sport = match map.sport.as_str() {
            "NBA" => Sport::NBA,
            "NCAAB" => Sport::NCAAB,
            _ => {
                refused += 1;
                continue;
            }
        };
        let both_p5 = sport == Sport::NCAAB && p5_verified;
        if sport == Sport::NCAAB && !both_p5 {
            refused += 1;
            continue;
        }
        ingest.push_back(Input::Register {
            mapping: Mapping {
                event_id: pair.event_ticker,
                sport,
                tickers: pair.tickers,
                espn_event_id: map.espn_event_id.clone(),
                espn_team_ids: map.espn_team_ids.clone(),
                season: map.season.clone(),
                membership_evidence: if both_p5 {
                    Some("p5_membership_2026_27".into())
                } else {
                    None
                },
                both_p5,
                complement_evidence: "kalshi_mutually_exclusive_two_market_same_route".into(),
            },
        });
        accepted += 1;
    }
    let _ = mapping::save_store(store_path, &store);
    serde_json::json!({
        "availability": "OBSERVED",
        "series": series,
        "events": events.len(),
        "accepted": accepted,
        "proposed": proposed,
        "ambiguous": ambiguous,
        "refused_without_verified_espn_or_complement": refused,
        "team_catalog_error": catalog_error,
        "scoreboard_errors": scoreboard_errors,
        "name_similarity_join": false,
        "calendar_switch": "REFUSED",
    })
}

fn hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::live_v1::SportsState;
    use momento_strategy_nba::{BalancePrecision, FeeModel, FeeType};

    fn policy() -> Policy {
        Policy {
            quote_max_age_ms: 5000,
            sports_max_age_ms: 5000,
            entry_reprice_ms: 1000,
            emergency_start_cents: Some(25),
            emergency_floor_cents: Some(1),
            fee_model: FeeModel::new(
                FeeType::QuadraticWithMakerFees,
                1000,
                BalancePrecision::Cent,
            ),
            fee_version: "TEST_ONLY".into(),
        }
    }

    fn engine_with(n: usize, live: &[usize]) -> Engine {
        let mut e = Engine::new(policy(), 0).unwrap();
        for i in 0..n {
            let id = format!("g{i:02}");
            e.apply(
                1,
                Input::Register {
                    mapping: Mapping {
                        event_id: id.clone(),
                        sport: Sport::NBA,
                        tickers: [format!("{id}-A"), format!("{id}-B")],
                        espn_event_id: format!("{i}"),
                        espn_team_ids: ["1".into(), "2".into()],
                        season: "2026-27".into(),
                        membership_evidence: None,
                        both_p5: false,
                        complement_evidence: "fixture".into(),
                    },
                },
            )
            .unwrap();
            if live.contains(&i) {
                e.apply(
                    1,
                    Input::Sports {
                        state: SportsState {
                            event_id: id,
                            status: "in".into(),
                            period: 2,
                            clock_seconds: 100,
                            scores: [0, 0],
                            received_ms: 1,
                            provider_ms: None,
                        },
                    },
                )
                .unwrap();
            }
        }
        e
    }

    #[test]
    fn rotation_never_starves_a_game_and_live_games_are_always_first() {
        let e = engine_with(16, &[13]);
        let mut seen = std::collections::BTreeSet::new();
        for tick in 1..=4u64 {
            let order = service_order(&e, tick, 8);
            assert!(order.len() <= 8);
            assert_eq!(order[0], "g13", "live game first every tick");
            seen.extend(order);
        }
        assert_eq!(
            seen.len(),
            16,
            "every game serviced within a few ticks: {seen:?}"
        );
    }

    fn tmp(tag: &str) -> std::path::PathBuf {
        let d = std::env::temp_dir().join(format!(
            "nba001-rt-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ));
        std::fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn untrusted_log_is_set_aside_not_deleted_and_a_lease_conflict_never_quarantines() {
        let dir = tmp("quarantine");
        let (p, q) = open_pipeline(&dir, &policy(), "cfg-A", 10).unwrap();
        assert!(q.is_none());
        drop(p);
        // seed the log with one committed row, then reopen with a different config hash
        let (mut p, _) = open_pipeline(&dir, &policy(), "cfg-A", 11).unwrap();
        p.feed(12, Input::Tick, Instant::now()).unwrap();
        drop(p);
        let (p, q) = open_pipeline(&dir, &policy(), "cfg-B", 13).unwrap();
        assert!(
            q.as_ref()
                .is_some_and(|e| e.contains("WAL_INTEGRITY_FAILURE")),
            "{q:?}"
        );
        assert!(
            std::fs::read_dir(&dir).unwrap().any(|e| e
                .unwrap()
                .file_name()
                .to_string_lossy()
                .starts_with("replay.jsonl.quarantined-")),
            "old log kept"
        );
        assert_eq!(p.wal.seq(), 0, "fresh log");
        // a second process on the same directory must fail, not quarantine the live one
        let r = open_pipeline(&dir, &policy(), "cfg-B", 14);
        assert!(r.err().expect("lease").contains("ALREADY_RUNNING"));
        drop(p);
        assert!(!std::fs::read_dir(&dir).unwrap().any(|e| {
            e.unwrap()
                .file_name()
                .to_string_lossy()
                .contains("quarantined-14")
        }));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn restart_replays_state_and_epochs_from_genesis() {
        let dir = tmp("genesis");
        let (mut p, _) = open_pipeline(&dir, &policy(), "cfg-A", 10).unwrap();
        p.feed(
            11,
            Input::Account {
                clean: true,
                cash_centicents: 5_797_820,
                equity_cents: 57_978,
                snapshot_id: "s1".into(),
                observed_ms: 11,
            },
            Instant::now(),
        )
        .unwrap();
        let before = serde_json::to_value(&p.engine().epochs).unwrap();
        assert!(before.is_object());
        drop(p);
        let (p, q) = open_pipeline(&dir, &policy(), "cfg-A", 20).unwrap();
        assert!(q.is_none());
        assert_eq!(
            serde_json::to_value(&p.engine().epochs).unwrap(),
            before,
            "epoch state recovered by replay"
        );
        assert_eq!(p.wal.seq(), 1);
        std::fs::remove_dir_all(&dir).ok();
    }
}
