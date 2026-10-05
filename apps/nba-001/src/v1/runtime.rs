//! Supervised FIRST79 Live V1 loop. Production orders stay compiled out.

use std::collections::{BTreeMap, VecDeque};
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
use crate::v1::alerts::{Alert, AlertOutbox, AlertSink, HumanSink};
use crate::v1::authz;
use crate::v1::discovery::pair_from_event;
use crate::v1::espn;
use crate::v1::evidence;
use crate::v1::fastpoll::{self, Intervals, ReadBudget, Tier};
use crate::v1::feedcmp::{self, Counters, GameCmp, Source, TapeRow};
use crate::v1::feedtape::{self, FeedTapes};
use crate::v1::ingest::{Caps, Class, IngestQueue, TelemetryQueue};
use crate::v1::mapping::{self, MappingStatus, PersistedMapping, TeamCatalog};
use crate::v1::pipeline::Pipeline;
use crate::v1::settlement::{self, Verdict};
use crate::v1::venue_switch::VenueSwitch;
use crate::v1::ws_shadow::{self, KalshiConnector, WsMsg, WsStatus};
use crate::venue;

/// systemd watchdog ping. A no-op when not started by systemd or when no watchdog is configured.
fn sd_notify(msg: &str) {
    use std::os::unix::net::UnixDatagram;
    let Ok(path) = std::env::var("NOTIFY_SOCKET") else {
        return;
    };
    let Ok(sock) = UnixDatagram::unbound() else {
        return;
    };
    if let Some(name) = path.strip_prefix('@') {
        #[cfg(target_os = "linux")]
        {
            use std::os::linux::net::SocketAddrExt;
            if let Ok(addr) = std::os::unix::net::SocketAddr::from_abstract_name(name.as_bytes()) {
                let _ = sock.send_to_addr(msg.as_bytes(), &addr);
            }
        }
        #[cfg(not(target_os = "linux"))]
        let _ = name;
    } else {
        let _ = sock.send_to(msg.as_bytes(), path);
    }
}

/// Non-economic persistence (audit projections, evidence, dashboards, alerts) degrades visibly
/// instead of stopping observation. Economic state (WAL, order outbox, execution ledger) never
/// goes through this macro: it fails closed.
macro_rules! degrade {
    ($faults:expr, $name:expr, $res:expr) => {
        match $res {
            Ok(_) => {
                $faults.remove($name);
            }
            Err(e) => {
                $faults.insert(
                    $name.to_string(),
                    format!("{e}").chars().take(200).collect(),
                );
            }
        }
    };
}

const ORDER_CAP: usize = 1024;
const ESPN_PER_TICK: usize = 24;
const TELEMETRY_CAP: usize = 1024;
/// Concurrent Kalshi readers and ESPN readers.
const KALSHI_WORKERS: usize = 4;
const ESPN_WORKERS: usize = 6;
/// Non-entry-window games served per cycle while any game is in fast mode.
const FAST_MODE_OTHER_QUOTA: usize = 6;
const RECON_EVERY_MS: i64 = 20_000;
const DISCOVERY_EVERY_MS: i64 = 100_000;
const ORDER_RECON_EVERY_MS: i64 = 1_000;
const PROJECTION_EVERY_MS: i64 = 1_000;
/// Longest the supervisor pauses after a 429. Must stay well under `max_quote_gap_ms` (30 s).
const BACKOFF_MAX_MS: u64 = 8_000;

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
    pub settlement: serde_json::Value,
    pub runtime: serde_json::Value,
    pub polling: serde_json::Value,
    pub games: serde_json::Value,
    pub execution: serde_json::Value,
    pub risk: serde_json::Value,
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
    pub fast_poll: serde_json::Value,
    pub write_governor: serde_json::Value,
    pub loss_breaker: serde_json::Value,
    pub fees: serde_json::Value,
    pub economic_comparison: serde_json::Value,
    pub fleet: serde_json::Value,
    /// FIRST79_LIVE_V2 identity and the fixed economic parameters this build enforces.
    pub strategy: serde_json::Value,
    /// Market-data trust and account trust, independent (a price-feed fault never dirties the account).
    #[serde(rename = "MARKET_TRUST")]
    pub market_trust: serde_json::Value,
    #[serde(rename = "ACCOUNT_TRUST")]
    pub account_trust: serde_json::Value,
    pub fill_price_report: serde_json::Value,
    /// Eligible-window availability accounting (the 99.99% SLO is an operational target).
    pub availability: serde_json::Value,
    pub feed: serde_json::Value,
    pub emergency: serde_json::Value,
    pub quantity: serde_json::Value,
    pub deploy_guard: serde_json::Value,
    pub ws_shadow: serde_json::Value,
}

pub fn run_supervised(cfg: &Config, state_dir: &Path, secret: Option<&Path>) -> Result<(), String> {
    let policy = load_policy(&cfg.contract_path)?;
    policy.validate()?;
    let policy_hash = hex(&serde_json::to_vec(&policy).map_err(|e| e.to_string())?);
    let config_hash = hex(&std::fs::read(
        std::env::var("MOMENTO_NBA_CONFIG")
            .map(std::path::PathBuf::from)
            .unwrap_or_else(|_| std::path::PathBuf::from("config/nba-001.toml")),
    )
    .unwrap_or_default());
    // V1 never reads Config.capital / FIRST79_67 reference bankrolls.
    let _ = &cfg.capital;
    let mut public: Option<Public> = Some(Public::production());
    let mut disc_handle: Option<std::thread::JoinHandle<DiscOut>> = None;
    let mut pending_fee_read: Option<Result<crate::public::SeriesInfo, String>> = None;
    let mappings = load_explicit_mappings(state_dir);
    let mut exec = Ledger::open(state_dir, "execution.jsonl")?;
    let mut port = Ledger::open(state_dir, "portfolio.jsonl")?;
    let mut dev = Ledger::open(state_dir, "development.jsonl")?;
    let mut alerts = AlertOutbox::open(&state_dir.join("alerts"), TELEMETRY_CAP)?;
    let (mut human_sink, destination_error) = match crate::v1::alerts::load_destination(state_dir) {
        Ok(d) => (HumanSink { dest: d }, None::<String>),
        Err(e) => (HumanSink { dest: None }, Some(e)),
    };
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
    // A restart is unobserved time. Replayed games must not keep claiming complete history:
    // pregame games re-establish at their next observed pregame state, in-game games cannot.
    pipe.venue.set_secret(secret);
    mark_restart_gap(&mut pipe, now0)?;
    let mut queue = IngestQueue::new(Caps::default());
    let mut telemetry = TelemetryQueue::new(256);
    let mut staged: VecDeque<Input> = VecDeque::new();
    let mut ticks = 0u64;
    // Whatever the contract still lists as unresolved is what blocks ARMED. Read, never assumed.
    let owner_blanks: serde_json::Value = std::fs::read(&cfg.contract_path)
        .ok()
        .and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok())
        .and_then(|v| {
            v.get("unresolved_owner_input")
                .and_then(|u| u.as_object().map(|o| o.keys().cloned().collect::<Vec<_>>()))
        })
        .map(|k| serde_json::json!(k))
        .unwrap_or_else(|| serde_json::json!(["CONTRACT_UNREADABLE"]));
    let mut book = PollBook::default();
    let mut faults: BTreeMap<String, String> = BTreeMap::new();
    let mut last_at = 0i64;
    let process_started = Instant::now();
    let mut last_phase: BTreeMap<String, (String, u8)> = BTreeMap::new();
    let mut transitions = Ledger::open(state_dir, "game_transitions.jsonl")?;
    let mut snapshots_taken = 0u64;
    let mut last_snapshot: Option<(u64, i64)> = None;
    let mut last_recon = serde_json::json!({"state": "UNAVAILABLE"});
    let force_fast_n: usize = std::env::var("MOMENTO_NBA_V1_FORCE_FAST_POLL")
        .ok()
        .and_then(|v| v.parse().ok())
        .unwrap_or(0);
    // ---- WebSocket shadow feed + REST-vs-WS comparison (telemetry only).
    let ws_enabled = secret.is_some()
        && std::env::var("MOMENTO_NBA_V1_WS_SHADOW").ok().as_deref() != Some("off");
    let ws_stop = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let ws_resync = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let (ws_tx, ws_rx) = std::sync::mpsc::sync_channel::<WsMsg>(200_000);
    let (tick_tx, tick_rx) = std::sync::mpsc::channel::<std::collections::BTreeSet<String>>();
    let _ws_thread = match (ws_enabled, secret) {
        (true, Some(path)) => Some(ws_shadow::spawn(
            KalshiConnector {
                secret: path.to_path_buf(),
            },
            ws_shadow::Timing::default(),
            tick_rx,
            ws_tx,
            ws_stop.clone(),
            ws_resync.clone(),
        )),
        _ => None,
    };
    // Feed authority: REST unless the (hash-bound) authorization file says WS AND the stream is healthy.
    let mut ws_authoritative: bool;
    let mut ws_state: crate::v1::wsauth::WsState;
    let mut ws_last_gap_ms: Option<i64> = None;
    let mut ws_last_untrusted_ms: Option<i64> = None;
    let mut ws_failover = crate::v1::wsauth::Failover::default();
    // Set by a failure event: leave the wait loop at once so the REST fallback polls NOW, not at
    // the end of the 250 ms housekeeping pause.
    let mut ws_break = false;
    let mut ws_seq: BTreeMap<String, u64> = BTreeMap::new();
    let mut ws_status_at: Option<Instant> = None;
    let mut ws_book_state: BTreeMap<String, WsBookState> = BTreeMap::new();
    let mut ws_fed_at: BTreeMap<(String, usize), i64> = BTreeMap::new();
    let mut ws_hot_lat = crate::v1::pipeline::Hist::default();
    let mut ws_fed_total = 0u64;
    let mut ws_fed_refresh = 0u64;
    let mut ws_subcent = 0u64;
    let mut ws_gap_fed = false;
    let mut ws_rest_converged = 0u64;
    let mut ws_rest_diverged = 0u64;
    // Convergence evidence is per market and diagnostic: it never reconnects the socket.
    let mut convergence = crate::v1::convergence::Convergence::default();
    let mut ws_top_gen: BTreeMap<String, u64> = BTreeMap::new();
    let mut verify_gen_before: BTreeMap<String, [u64; 2]> = BTreeMap::new();
    let mut ws_conn_gen = 0u64;
    let mut verify_conn_gen_before: u64;
    let mut ws_failures_book_corruption = 0u64;
    let mut ws_market_faults: VecDeque<String> = VecDeque::new();
    // Eligible-window availability (cumulative across restarts; a restart gap is service downtime for
    // the games that were eligible at the last persisted heartbeat).
    let mut avail = crate::v1::availability::Availability::default();
    let mut avail_persisted_ms = 0i64;
    if let Ok(b) = std::fs::read(state_dir.join("availability.json"))
        && let Ok(v) = serde_json::from_slice::<serde_json::Value>(&b)
    {
        if let Some(a) = v
            .get("availability")
            .and_then(|a| serde_json::from_value(a.clone()).ok())
        {
            avail = a;
        }
        if let Some(last) = v.get("last_ms").and_then(|x| x.as_i64()) {
            let gap = crate::engine::now_ms() - last;
            let n = v
                .get("eligible_games")
                .and_then(|x| x.as_u64())
                .unwrap_or(0) as usize;
            if (1_000..24 * 3_600_000).contains(&gap) {
                avail.service_gap(n, gap);
            }
        }
    }
    let mut ws_failures_seq_gap = 0u64;
    let mut ws_failures_transport = 0u64;
    let mut ws_verify_at: BTreeMap<String, i64> = BTreeMap::new();
    let mut ws_model_row_at: BTreeMap<String, i64> = BTreeMap::new();
    let mut feed_switches = 0u64;
    let mut last_authority = "REST";
    let mut cmp: BTreeMap<String, GameCmp> = BTreeMap::new();
    let mut ticker_map: BTreeMap<String, (String, usize)> = BTreeMap::new();
    let mut last_ws_tickers: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
    let mut ws_status: Option<WsStatus> = None;
    let mut ws_parse_lat = crate::v1::pipeline::Hist::default();
    let mut ws_book_lat = crate::v1::pipeline::Hist::default();
    let mut ws_decision_lat = crate::v1::pipeline::Hist::default();
    let mut ws_updates_total = 0u64;
    let mut ws_events: VecDeque<String> = VecDeque::new();
    let mut cmp_counters = Counters::default();
    let mut tapes = FeedTapes::open(state_dir);
    let mut last_report_ms: i64 = 0;
    let mut last_report_day = String::new();
    let mut last_recon_ms: i64 = 0;
    let mut last_disc_ms: i64 = 0;
    let mut fee_verifier = crate::v1::feeverify::FeeVerifier::default();
    let mut last_recon_fractional = serde_json::json!("NONE_OBSERVED");
    let mut econ_last: BTreeMap<String, serde_json::Value> = BTreeMap::new();
    let mut last_alert_delivery_ms: Option<i64> = None;
    let mut econ_counts: BTreeMap<String, u64> = BTreeMap::new();
    let mut last_order_recon_ms: i64 = 0;
    let mut last_projection_ms: i64 = 0;
    let mut backoff_ms: u64 = 0;
    let mut intervals = Intervals::default();
    let mut kalshi_latency = crate::v1::pipeline::Hist::default();
    let mut espn_latency = crate::v1::pipeline::Hist::default();
    let mut missed_cycles: u64 = 0;
    let mut cycles: u64 = 0;
    let mut fed_quotes: BTreeMap<(String, usize), (u16, u16, i64)> = BTreeMap::new();
    let mut fed_status: BTreeMap<(String, usize), (bool, i64)> = BTreeMap::new();
    let mut rest_tape_last: BTreeMap<(String, usize), (i64, i64, i64)> = BTreeMap::new();
    let mut touch_seen: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
    let mut pool: Vec<Public> = (0..KALSHI_WORKERS)
        .map(|_| {
            let mut p = Public::production();
            p.call_delay = Duration::ZERO;
            p
        })
        .collect();
    let (limits, costs) = match recon.account_limits() {
        Ok((l, c)) => (Some(l), c),
        Err(_) => (None, None),
    };
    // Every create/cancel goes through one governor sized from the account's own write limits.
    pipe.gov = match &limits {
        Some(l) => {
            crate::v1::writegov::WriteGovernor::from_account(l, costs.as_ref(), Instant::now())
        }
        None => crate::v1::writegov::WriteGovernor::unknown(Instant::now()),
    };
    let mut budget = {
        let (read, cost) = limits
            .as_ref()
            .map(|l| fastpoll::parse_limits(l, costs.as_ref()))
            .unwrap_or((None, fastpoll::DEFAULT_COST));
        if let Some(l) = &limits {
            let _ = write_json_atomic(
                &state_dir.join("account_limits.json"),
                &serde_json::json!({"read_at_ms": crate::engine::now_ms(), "limits": l, "endpoint_costs": costs}),
            );
        }
        ReadBudget::new(
            read.unwrap_or(fastpoll::FALLBACK_READ_TOKENS_PER_S),
            read.is_some(),
            cost,
        )
    };
    // Account reconciliation and ESPN reads run on their own threads. Only the supervisor thread
    // owns the engine, the WAL and the venue; workers send back plain results.
    let (recon_req_tx, recon_req_rx) = std::sync::mpsc::channel::<(i64, i64)>();
    let (recon_res_tx, recon_res_rx) =
        std::sync::mpsc::channel::<(i64, Duration, crate::recon::ReconReport)>();
    {
        let mut worker_recon = recon;
        std::thread::spawn(move || {
            for (req_now, min_ts) in recon_req_rx {
                worker_recon.settlement_min_ts = Some(min_ts);
                let started = Instant::now();
                let report = worker_recon.reconcile(req_now, format!("recon-{req_now}"));
                if recon_res_tx
                    .send((req_now, started.elapsed(), report))
                    .is_err()
                {
                    break;
                }
            }
        });
    }
    let mut recon_in_flight = false;
    let (espn_req_tx, espn_req_rx) = std::sync::mpsc::channel::<EspnJob>();
    let (espn_res_tx, espn_res_rx) = std::sync::mpsc::channel::<EspnResult>();
    std::thread::spawn(move || espn_worker(espn_req_rx, espn_res_tx));
    let mut espn_in_flight = false;
    let mut last_board_ids: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
    let mut last_recon_positions: Vec<(String, i64)> = Vec::new();
    let mut last_recon_resting: usize = 0;
    let mut auth: authz::Authorization;
    let mut last_discovery = serde_json::json!({"state": "UNAVAILABLE"});
    let mut completed_fp = settlement::completed_fingerprints(state_dir);
    let mut settlement_status =
        serde_json::json!({"state": "UNAVAILABLE", "note": "no clean reconciliation yet"});
    let mut evidence_error: Option<String>;
    let mut evidence_written = 0usize;
    let mut rejected_inputs = 0u64;
    let mut last_rejection: Option<String> = None;
    let tick = Duration::from_secs(cfg.tick_seconds.max(5));
    let binary_sha256 = std::env::current_exe()
        .ok()
        .and_then(|exe| std::fs::read(exe).ok())
        .map(|b| hex(&b))
        .unwrap_or_else(|| "UNAVAILABLE".into());
    macro_rules! drain {
        () => {
        while let Some((input, recv)) = queue.pop() {
            pipe.metrics.queue_age.record(recv.elapsed());
            // Market data cannot change sizing epochs; only account/settlement inputs can.
            let may_change_epochs = !matches!(
                input,
                Input::Quote { .. }
                    | Input::Sports { .. }
                    | Input::MarketStatus { .. }
                    | Input::Depth { .. }
                    | Input::Tick
            );
            // Feed time is the present moment (never earlier than data already received, never
            // earlier than the previous feed); the WAL requires non-decreasing time.
            let at = crate::engine::now_ms().max(last_at);
            last_at = at;
            match pipe.feed(at, input, recv) {
                Ok(()) => {}
                // Refused before commit: nothing changed. Record it and keep observing.
                Err(e) if e.starts_with("INPUT_REJECTED:") => {
                    rejected_inputs += 1;
                    last_rejection = Some(e.chars().take(200).collect());
                    degrade!(
                        faults,
                        "development_ledger",
                        dev.append(
                            at,
                            "V1_INPUT_REJECTED",
                            serde_json::json!({"reason": e.chars().take(200).collect::<String>()}),
                            &policy_hash,
                            &config_hash,
                            "nba-001",
                        )
                    );
                }
                Err(e) => return Err(e),
            }
            if may_change_epochs {
                persist_epochs(pipe.engine(), state_dir)?;
            }
        }
        };
    }
    // One WebSocket message, handled the moment it is read. While the stream is the authority a
    // synchronized book change becomes a Quote input and goes straight into the reducer: no polling
    // timer sits between the exchange event and the decision.
    macro_rules! ws_handle {
        ($msg:expr) => {
            match $msg {
                WsMsg::Update {
                    u,
                    wall_ms,
                    parse_us,
                    book_us,
                    recv,
                } => {
                    ws_parse_lat.record(Duration::from_micros(parse_us));
                    ws_book_lat.record(Duration::from_micros(book_us));
                    ws_updates_total += 1;
                    ws_seq.insert(u.ticker.clone(), u.seq);
                    if u.top_changed || u.kind == crate::v1::ws_book::Kind::Snapshot {
                        *ws_top_gen.entry(u.ticker.clone()).or_insert(0) += 1;
                    }
                    upsert_ws_book(&mut ws_book_state, &u.ticker, u.bid_cc, u.ask_cc, u.synced);
                    if let Some((ev, side)) = ticker_map.get(&u.ticker).cloned() {
                        let short = crate::v1::wsauth::short_event(&ev);
                        let t0 = Instant::now();
                        if let Some(c) = cmp.get_mut(&short) {
                            c.on_ws(wall_ms, side, u.bid_cc, u.ask_cc, u.synced);
                        }
                        ws_decision_lat.record(t0.elapsed());
                        let changed = u.top_changed || u.kind == crate::v1::ws_book::Kind::Snapshot;
                        if changed {
                            let sp = pipe.engine().games.get(&ev).and_then(|g| g.sports.clone());
                            tapes.row(&TapeRow {
                                t: wall_ms,
                                src: Source::Ws,
                                game: short.clone(),
                                side,
                                bid_cc: u.bid_cc,
                                ask_cc: u.ask_cc,
                                mid2: match (u.bid_cc, u.ask_cc) {
                                    (Some(b), Some(a)) => Some(crate::v1::ws_book::mid2(b, a)),
                                    _ => None,
                                },
                                seq: Some(u.seq),
                                synced: u.synced,
                                period: sp.as_ref().map(|s| s.period),
                                clock: sp.as_ref().map(|s| s.clock_seconds),
                                status: sp.as_ref().map(|s| s.status.clone()),
                                history: None,
                            });
                        }
                        if ws_authoritative && u.synced && changed {
                            if let (Some(b), Some(a)) = (u.bid_cc, u.ask_cc)
                                && let Some((bc, ac, sub)) = cents_conservative(b, a)
                            {
                                if sub {
                                    ws_subcent += 1;
                                }
                                let at = crate::engine::now_ms().max(last_at);
                                last_at = at;
                                let acts_before = pipe.action_log.len();
                                let input = crate::v1::wsauth::ws_quote_input(&ev, side, bc, ac, wall_ms, at);
                                match pipe.feed(at, input, recv) {
                                    Ok(()) => {
                                        ws_fed_total += 1;
                                        ws_hot_lat.record(recv.elapsed());
                                        ws_fed_at.insert((ev.clone(), side), at);
                                    }
                                    Err(e) if e.starts_with("INPUT_REJECTED:") => {
                                        rejected_inputs += 1;
                                        last_rejection = Some(e.chars().take(200).collect());
                                    }
                                    Err(e) => return Err(e),
                                }
                                let new_actions = pipe.action_log.len() > acts_before;
                                if new_actions
                                    || at - ws_model_row_at.get(&short).copied().unwrap_or(0) >= 1_000
                                {
                                    ws_model_row_at.insert(short.clone(), at);
                                    book.tape_push(tape_model_row(
                                        pipe.engine(),
                                        &ev,
                                        &short,
                                        "ws_book_event",
                                        &pipe.action_log[acts_before.min(pipe.action_log.len())..],
                                    ));
                                }
                            }
                        }
                    }
                }
                WsMsg::Event { wall_ms, event } => {
                    use crate::v1::ws_shadow::WsEvent;
                    let label = format!("{event:?}");
                    // Failure classes. Only CONNECTION-level faults take authority from the stream
                    // fleet-wide: transport (disconnect/subscribe), sequence gap, and a protocol fault
                    // that names no market. A fault naming one market is that market's alone.
                    let reason: Option<&'static str> = match &event {
                        WsEvent::Disconnected { .. } => Some("WS_DISCONNECT"),
                        WsEvent::Gap { .. } => Some("WS_GAP"),
                        WsEvent::Malformed { ticker: None, .. } => Some("WS_MALFORMED"),
                        WsEvent::SubscribeError { .. } => Some("WS_SUBSCRIBE_ERROR"),
                        _ => None,
                    };
                    if let WsEvent::Connected { .. } = &event {
                        ws_conn_gen += 1;
                    }
                    // Per-market book fault (class WS_LOCAL_BOOK_CORRUPTION): quarantine that market,
                    // block that game's entry only if a touch could have been hidden, keep managing any
                    // position from REST. No other market and no socket is touched.
                    let market_fault: Option<(&String, &String, bool)> = match &event {
                        WsEvent::Malformed {
                            ticker: Some(t),
                            why,
                        } => Some((t, why, true)),
                        WsEvent::BookCorrected { ticker, why } => Some((ticker, why, false)),
                        _ => None,
                    };
                    if let Some((t, why, quarantine)) = market_fault {
                        ws_failures_book_corruption += 1;
                        ws_market_faults.push_back(format!("{wall_ms} {t}: {why}"));
                        while ws_market_faults.len() > 40 {
                            ws_market_faults.pop_front();
                        }
                        if quarantine && let Some(b) = ws_book_state.get_mut(t) {
                            // out of stream authority until a fresh snapshot makes it synced again
                            b.synced = false;
                        }
                        if let Some((ev, _)) = ticker_map.get(t).cloned() {
                            let (in_game, consumed, live) = pipe
                                .engine()
                                .games
                                .get(&ev)
                                .map_or((false, true, false), |g| {
                                    (
                                        g.sports.as_ref().is_some_and(|s| s.status == "in"),
                                        g.first_touch.is_some(),
                                        g.trade.as_ref().is_some_and(|t| !t.completed),
                                    )
                                });
                            let resp = crate::v1::convergence::respond_market_fault(
                                in_game, consumed, live,
                            );
                            if resp.block_entry {
                                let at = crate::engine::now_ms().max(last_at);
                                last_at = at;
                                match pipe.feed(
                                    at,
                                    Input::GameHistoryUncertain {
                                        event_id: ev.clone(),
                                        reason: "WS_LOCAL_BOOK_CORRUPTION".into(),
                                    },
                                    Instant::now(),
                                ) {
                                    Ok(()) => {}
                                    Err(e) if e.starts_with("INPUT_REJECTED:") => {
                                        rejected_inputs += 1
                                    }
                                    Err(e) => return Err(e),
                                }
                            }
                        }
                    }
                    match &event {
                        WsEvent::Gap { .. } => ws_failures_seq_gap += 1,
                        WsEvent::Disconnected { .. }
                        | WsEvent::Malformed { ticker: None, .. }
                        | WsEvent::SubscribeError { .. } => ws_failures_transport += 1,
                        _ => {}
                    }
                    match &event {
                        WsEvent::Gap { .. } => ws_last_gap_ms = Some(wall_ms),
                        WsEvent::Malformed { ticker: None, .. } | WsEvent::SubscribeError { .. } => {
                            ws_last_untrusted_ms = Some(wall_ms)
                        }
                        _ => {}
                    }
                    if let Some(r) = reason {
                        // Authority leaves the stream the instant the failure is read: new entries
                        // stop using it, the REST fallback takes over, existing exposure keeps being
                        // managed from the fallback (the reducer keeps its last books).
                        let was_authoritative = ws_authoritative;
                        if ws_authoritative {
                            ws_failover.on_failure(crate::engine::now_ms(), r);
                            ws_authoritative = false;
                            ws_break = true;
                        }
                        for c in cmp.values_mut() {
                            c.on_ws_uncertain(r);
                        }
                        for b in ws_book_state.values_mut() {
                            b.synced = false;
                        }
                        // The stream the model was reading just lost continuity: whatever happened
                        // inside the gap is unknowable. The reducer marks every game's FIRST79
                        // history uncertain (in-game games stay blocked; pre-game re-establishes).
                        if was_authoritative && !ws_gap_fed {
                            ws_gap_fed = true;
                            let at = crate::engine::now_ms().max(last_at);
                            last_at = at;
                            match pipe.feed(at, Input::Gap { reason: r.to_string() }, Instant::now()) {
                                Ok(()) => {}
                                Err(e) if e.starts_with("INPUT_REJECTED:") => rejected_inputs += 1,
                                Err(e) => return Err(e),
                            }
                        }
                    }
                    ws_events.push_back(format!(
                        "{wall_ms} {}",
                        label.chars().take(220).collect::<String>()
                    ));
                    while ws_events.len() > 60 {
                        ws_events.pop_front();
                    }
                    tapes.event(
                        wall_ms,
                        &serde_json::json!({"kind": "WS_EVENT", "t": wall_ms, "event": label.chars().take(400).collect::<String>()}),
                    );
                }
                WsMsg::Status(st) => {
                    if st.uncertain == 0 && st.synced > 0 {
                        ws_gap_fed = false;
                    }
                    ws_status = Some(*st);
                    ws_status_at = Some(Instant::now());
                }
            }
        };
    }
    // The model's view of an unchanged, synchronized book is still "true now". Re-feed it on a
    // schedule (1 s with open risk, 2 s in game, 4 s otherwise) so freshness bounds hold and a quiet
    // side never looks like a feed gap. Only while the stream is healthy and both books are synced.
    macro_rules! ws_refresh {
        () => {
            if ws_authoritative {
                let now_r = crate::engine::now_ms();
                let mut due: Vec<(String, usize, i64, i64)> = Vec::new();
                for (id, g) in &pipe.engine().games {
                    if !ws_game_ok(pipe.engine(), &ws_book_state, id, true) {
                        continue;
                    }
                    let every = if g.trade.as_ref().is_some_and(|t| !t.completed) {
                        1_000
                    } else if g.sports.as_ref().is_some_and(|s| s.status == "in") {
                        2_000
                    } else {
                        4_000
                    };
                    for (side, t) in g.mapping.tickers.iter().enumerate() {
                        let last = ws_fed_at.get(&(id.clone(), side)).copied().unwrap_or(0);
                        if now_r - last < every {
                            continue;
                        }
                        if let Some(b) = ws_book_state.get(t)
                            && let (Some(bc), Some(ac)) = (b.bid_cc, b.ask_cc)
                        {
                            due.push((id.clone(), side, bc, ac));
                        }
                    }
                }
                for (id, side, bc, ac) in due {
                    let Some((b, a, _)) = cents_conservative(bc, ac) else {
                        continue;
                    };
                    let at = crate::engine::now_ms().max(last_at);
                    last_at = at;
                    let started = Instant::now();
                    let input = Input::Quote {
                        event_id: id.clone(),
                        quote: Quote {
                            side,
                            bid: b,
                            ask: a,
                            receive_ms: at,
                            exchange_ms: None,
                        },
                    };
                    match pipe.feed(at, input, started) {
                        Ok(()) => {
                            ws_fed_refresh += 1;
                            ws_fed_at.insert((id, side), at);
                        }
                        Err(e) if e.starts_with("INPUT_REJECTED:") => rejected_inputs += 1,
                        Err(e) => return Err(e),
                    }
                }
            }
        };
    }
    loop {
        ticks += 1;
        let now = crate::engine::now_ms();
        {
            let fault_names: Vec<String> = faults.keys().cloned().collect();
            let failing_feeds = book.espn.values().filter(|g| g.last_err.is_some()).count()
                + book
                    .quotes
                    .values()
                    .filter(|g| g.last_err.is_some())
                    .count();
            let open_trade_feed_bad = {
                let e = pipe.engine();
                e.games.iter().any(|(id, g)| {
                    g.trade.as_ref().is_some_and(|t| !t.completed)
                        && (book.espn.get(id).is_some_and(|p| p.last_err.is_some())
                            || book.quotes.get(id).is_some_and(|p| p.last_err.is_some()))
                })
            };
            let feeds_ok = !open_trade_feed_bad
                && failing_feeds * 4 <= (book.espn.len() + book.quotes.len()).max(1);
            let mut inp = authz_inputs(
                pipe.engine(),
                &cfg.contract_path,
                &policy_hash,
                &config_hash,
                &binary_sha256,
                now,
                fault_names,
                pipe.wal.is_healthy(),
                feeds_ok,
            );
            inp.foreign_account_state =
                foreign_state(pipe.engine(), &last_recon_positions, last_recon_resting);
            auth = authz::evaluate(&inp);
            ws_state = crate::v1::wsauth::classify(&crate::v1::wsauth::StreamView {
                status: ws_status.clone(),
                status_age_ms: ws_status_at.map(|t| t.elapsed().as_millis() as u64),
                last_gap_ms: ws_last_gap_ms,
                last_untrusted_ms: ws_last_untrusted_ms,
                now_ms: crate::engine::now_ms(),
            });
            ws_authoritative =
                ws_enabled && auth.feed_authority == "WS" && ws_state.authoritative();
            let now_f = crate::engine::now_ms();
            if ws_enabled && auth.feed_authority == "WS" {
                if !ws_authoritative {
                    ws_failover.on_failure(now_f, ws_state.name());
                    ws_failover.on_rest_active(now_f);
                } else {
                    ws_failover.on_recovered();
                }
            }
            let authority_now = if ws_authoritative { "WS" } else { "REST" };
            if authority_now != last_authority {
                feed_switches += 1;
                last_authority = authority_now;
                ws_events.push_back(format!(
                    "{} FEED_AUTHORITY {authority_now}",
                    crate::engine::now_ms()
                ));
            }
            // A real boundary is built only from a permit, and only when it is needed: for a new
            // armed entry, or to keep managing trades that already went live.
            if !pipe.venue.live_ready()
                && (auth.entries_armed
                    || (auth.live_boundary_allowed && pipe.venue.has_live_trades()))
                && let Ok(permit) = authz::issue_permit(&inp, auth.entries_armed)
            {
                pipe.venue.connect_live(permit);
            }
            pipe.venue.authority = crate::v1::venue_switch::Authority {
                manage_live: auth.live_boundary_allowed && pipe.venue.live_ready(),
                entries_armed: auth.entries_armed && pipe.venue.live_ready(),
            };
        }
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
                .map_err(|e| faults.insert("alert_outbox".into(), e))
                .ok();
        }
        if !recon_in_flight && (last_recon_ms == 0 || now - last_recon_ms >= RECON_EVERY_MS) {
            last_recon_ms = now;
            recon_in_flight = true;
            let _ = recon_req_tx.send((now, now / 1000 - 7 * 86_400));
        }
        if let Ok((req_now, took, report)) = recon_res_rx.try_recv() {
            recon_in_flight = false;
            let now = req_now;
            if report.ok {
                pipe.metrics.recon_succeeded(took);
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
            last_recon = serde_json::json!({
                "observed_ms": report.observed_ms,
                "ok": report.ok,
                "error": report.error,
                "cash_centicents": report.cash_centicents,
                "portfolio_value_cents": report.portfolio_value_cents,
                "equity_centicents": report.equity_centicents,
                "positions": report.position_rows,
                "resting_orders": report.resting_orders,
                "fills_read": report.fills,
                "settlements_read": report.settlements,
                "pages_read": report.pages_read,
                "non_get_sent": report.non_get_sent,
            });
            last_recon_positions = report.positions.clone();
            last_recon_resting = report.resting_orders;
            if report.fractional_holdings {
                last_recon_fractional =
                    serde_json::json!({"at_ms": now, "positions_hundredths": report.positions});
                // V1 is whole-contract only (quantity policy B): a fractional holding cannot be
                // sized, hedged or exited exactly, so it is a P0 incident and blocks new entries.
                let evidence = "FRACTIONAL_HOLDINGS_UNSUPPORTED".to_string();
                staged.push_back(Input::Incident {
                    incident: Incident {
                        id: "fractional-holdings".into(),
                        priority: Priority::P0,
                        state: momento_strategy_nba::portfolio_v1::PortfolioState::NoNewEntries,
                        evidence_id: evidence.clone(),
                        first_seen_ms: now,
                    },
                });
                let _ = alerts.raise(Alert::new(
                    &format!("fractional-holdings-{now}"),
                    now,
                    Priority::P0,
                    &evidence,
                    "positions",
                ));
            }
            degrade!(
                faults,
                "portfolio_ledger",
                port.append(
                    now,
                    "ACCOUNT_RECON",
                    serde_json::to_value(&report).unwrap_or_default(),
                    &policy_hash,
                    &config_hash,
                    "nba-001",
                )
            );
            if report.ok {
                let genesis_ms = pipe
                    .engine()
                    .epochs
                    .as_ref()
                    .and_then(|e| serde_json::to_value(e).ok())
                    .and_then(|v| {
                        v["epochs"][0]["effective_at"]
                            .as_str()
                            .and_then(|t| chrono::DateTime::parse_from_rfc3339(t).ok())
                            .map(|d| d.timestamp_millis())
                    })
                    .unwrap_or(now);
                let mut pending: Vec<serde_json::Value> = Vec::new();
                let mut completed_now = 0usize;
                let mut incident =
                    |id: &str, reason: &str, p0: bool, staged: &mut VecDeque<Input>| {
                        let (priority, state) = if p0 {
                            (
                                Priority::P0,
                                momento_strategy_nba::portfolio_v1::PortfolioState::NoNewEntries,
                            )
                        } else {
                            (
                                Priority::P1,
                                momento_strategy_nba::portfolio_v1::PortfolioState::Caution,
                            )
                        };
                        staged.push_back(Input::Incident {
                            incident: Incident {
                                id: id.into(),
                                priority,
                                state,
                                evidence_id: reason.chars().take(160).collect(),
                                first_seen_ms: now,
                            },
                        });
                        let _ = alerts.raise(Alert::new(id, now, priority, reason, id));
                    };
                match settlement::parse_rows(&report.settlement_rows) {
                    Err(e) => incident("settle-response-malformed", &e, false, &mut staged),
                    Ok(rows) => {
                        let finalized: std::collections::BTreeSet<String> = book
                            .market_status
                            .iter()
                            .filter(|(_, s)| s.as_str() == "finalized")
                            .map(|(t, _)| t.clone())
                            .collect();
                        let ev = settlement::Evidence {
                            rows: &rows,
                            positions: &report.positions,
                            genesis_ms,
                            finalized: &finalized,
                        };
                        for v in settlement::evaluate(pipe.engine(), &ev, &completed_fp) {
                            match v {
                                Verdict::Complete { event_id, input } => {
                                    if let Input::Complete {
                                        reconciliation_id, ..
                                    } = &input
                                        && let Some(fp) = reconciliation_id.rsplit(':').next()
                                    {
                                        completed_fp.insert(event_id, fp.to_string());
                                    }
                                    staged.push_back(input);
                                    completed_now += 1;
                                }
                                Verdict::Pending { event_id, reason } => {
                                    pending.push(
                                        serde_json::json!({"event_id": event_id, "reason": reason}),
                                    );
                                }
                                Verdict::Incident { id, reason, p0 } => {
                                    incident(&id, &reason, p0, &mut staged)
                                }
                            }
                        }
                    }
                }
                if let Some(snap) = report.snapshot.as_ref()
                    && let Ok(eq) = snap.equity()
                    && let Some(r) = settlement::resize_due(
                        pipe.engine(),
                        now,
                        u64::try_from(eq / 100).unwrap_or(0),
                        &snap.id,
                        snap.observed_ms,
                        report.ok,
                    )
                {
                    staged.push_back(r);
                }
                settlement_status = serde_json::json!({
                    "state": "OBSERVED",
                    "rows_seen": report.settlements,
                    "completed_this_cycle": completed_now,
                    "pending": pending,
                });
            } else {
                settlement_status = serde_json::json!({"state": "UNAVAILABLE", "note": "last reconciliation was not clean"});
            }
        }
        // Account/settlement/resize inputs from reconciliation go in first.
        for input in staged.drain(..) {
            queue
                .push(input, Instant::now())
                .map_err(|e| format!("INGEST_CRITICAL_OVERFLOW:{e:?}"))?;
        }
        drain!();
        // ---- Market-data phase. Tiers decide cadence and concurrency; the engine sees exactly
        // the same inputs as before. Open risk first, then the entry window, then the rest.
        book.espn_this_cycle.clear();
        book.quotes_this_cycle.clear();
        let mut espn_stats = EspnStats::default();
        let cycle_started = Instant::now();
        let tiers = fastpoll::classify_forcing(pipe.engine(), force_fast_n);
        let tier_of: BTreeMap<String, Tier> = tiers.iter().cloned().collect();
        let any_exposure = tiers.iter().any(|t| t.1 == Tier::Exposure);
        let any_fast = tiers.iter().any(|t| t.1.fast());
        book.urgent_mode = any_exposure;
        book.fast_mode = any_fast;
        book.tier_counts = tiers.iter().fold(BTreeMap::new(), |mut m, (_, t)| {
            *m.entry(t.name()).or_insert(0usize) += 1;
            m
        });
        let mut wanted: Vec<(String, Tier)> =
            tiers.iter().filter(|t| t.1.fast()).cloned().collect();
        let fast_n = wanted.len();
        let quota = if any_fast {
            FAST_MODE_OTHER_QUOTA
        } else {
            ESPN_PER_TICK
        };
        let mut cold_ids: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        for (id, hot) in service_order(pipe.engine(), book.cursor, ESPN_PER_TICK) {
            if tier_of.get(&id).is_some_and(|t| t.fast()) {
                continue;
            }
            if wanted.len() - fast_n >= quota {
                break;
            }
            if !hot {
                cold_ids.insert(id.clone());
            }
            wanted.push((id, Tier::Other));
        }
        // While the stream is the authority, a game whose two books are synchronized is not polled for
        // its market data; REST only re-reads it every 10 s (30 s for quiet games) to verify the book.
        let mut verify_only: std::collections::BTreeSet<String> = std::collections::BTreeSet::new();
        if ws_authoritative {
            let now_v = crate::engine::now_ms();
            wanted.retain(|(id, tier)| {
                if !ws_game_ok(pipe.engine(), &ws_book_state, id, true) {
                    return true;
                }
                // A live position keeps its REST read at the exposure cadence even while the stream
                // owns the book: the read also fetches the executable bid depth the pairing-vs-exit
                // comparison needs (fresh depth is a precondition of that comparison). The read is
                // verify-only: it never feeds the reducer a quote the stream already delivered.
                let every = match tier {
                    Tier::Exposure => 1_000,
                    t if t.fast() => 10_000,
                    _ => 30_000,
                };
                if now_v - ws_verify_at.get(id).copied().unwrap_or(0) >= every {
                    verify_only.insert(id.clone());
                    ws_verify_at.insert(id.clone(), now_v);
                    true
                } else {
                    false
                }
            });
        }
        let risk_n = wanted.iter().filter(|w| w.1 == Tier::Exposure).count();
        let granted = budget.grant(Instant::now(), wanted.len() - risk_n, risk_n);
        wanted.truncate(risk_n + granted);
        // The rotation advances by what was actually served, never by what was merely wanted.
        let cold_served = wanted.iter().filter(|w| cold_ids.contains(&w.0)).count();
        // Each job also carries the depth read a live, unhedged position needs (decided from engine
        // state now): the whole REST batch runs on a worker thread while this thread keeps draining
        // the stream, so a REST read can never delay a book event.
        type Job = (String, Tier, Mapping, Option<(usize, String)>);
        let jobs: Vec<Job> = wanted
            .iter()
            .filter_map(|(id, t)| {
                pipe.engine().games.get(id).map(|g| {
                    // FIRST79 has no pairing-vs-exit comparison: no executable-depth read is needed.
                    let depth: Option<(usize, String)> = None;
                    (id.clone(), *t, (*g.mapping).clone(), depth)
                })
            })
            .collect();
        // The stream's top-of-book generation of each verified market when its REST read starts.
        verify_gen_before.clear();
        verify_conn_gen_before = ws_conn_gen;
        for (id, _, m, _) in &jobs {
            let g = |t: &String| ws_top_gen.get(t).copied().unwrap_or(0);
            verify_gen_before.insert(id.clone(), [g(&m.tickers[0]), g(&m.tickers[1])]);
        }
        type RestJobResult = (
            String,
            Tier,
            Result<crate::public::EventView, String>,
            u64,
            Instant,
            Option<(usize, Result<Vec<(u16, u32)>, String>)>,
        );
        let kalshi_results: Vec<RestJobResult> = if jobs.is_empty() {
            Vec::new()
        } else {
            let mut worker_pool = std::mem::take(&mut pool);
            let handle = std::thread::spawn(move || {
                let r =
                    fastpoll::run_parallel(&mut worker_pool, &jobs, |p, (id, tier, m, depth)| {
                        let started = Instant::now();
                        let r = p.event(&m.event_id, crate::engine::now_ms());
                        let k_ms = started.elapsed().as_millis() as u64;
                        let done = Instant::now();
                        let depth_read = depth.as_ref().map(|(side, ticker)| {
                            (*side, p.orderbook_bids(ticker, crate::engine::now_ms()))
                        });
                        (id.clone(), *tier, r, k_ms, done, depth_read)
                    });
                (worker_pool, r)
            });
            // Keep serving the stream until the REST batch is back.
            while !handle.is_finished() {
                ws_refresh!();
                match ws_rx.recv_timeout(Duration::from_millis(2)) {
                    Ok(msg) => {
                        ws_handle!(msg);
                        for msg in ws_rx.try_iter().take(5_000) {
                            ws_handle!(msg);
                        }
                    }
                    Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
                    Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                        std::thread::sleep(Duration::from_millis(2));
                    }
                }
            }
            match handle.join() {
                Ok((p, r)) => {
                    pool = p;
                    r
                }
                Err(_) => return Err("REST_WORKER_PANIC".into()),
            }
        };
        let mut saw_429 = false;
        for (id, tier, result, k_ms, done, depth_read) in kalshi_results {
            let Some(m) = pipe.engine().games.get(&id).map(|g| (*g.mapping).clone()) else {
                continue;
            };
            if let Err(e) = &result {
                if e.contains("HTTP 429") {
                    saw_429 = true;
                    budget.note_429();
                }
            } else {
                intervals.record(&id, done, tier);
                if ws_enabled && !ws_authoritative {
                    ws_failover.on_rest_book(crate::engine::now_ms());
                }
                kalshi_latency.record(Duration::from_millis(k_ms));
            }
            book.quotes_this_cycle.push(id.clone());
            let k_err = result.as_ref().err().cloned();
            let is_verify = verify_only.contains(&id);
            // A REST book describes the exchange no later than the moment the read RETURNED and no
            // earlier than when it was REQUESTED. It is stamped with the request start (the older end):
            // a read that stalled for seconds never looks fresher than it is.
            let read_started_ms = crate::engine::now_ms() - i64::try_from(k_ms).unwrap_or(0);
            let inputs = quotes_inputs(result, &m, &id, &mut book, read_started_ms);
            let k_n = inputs.len();
            let t_ms = crate::engine::now_ms();
            let mut fed = 0usize;
            for input in &inputs {
                if let Input::Quote { quote, .. } = input {
                    let short = crate::v1::wsauth::short_event(&id);
                    if let Some(c) = cmp.get_mut(&short) {
                        c.on_rest(t_ms, quote.side, i64::from(quote.bid), i64::from(quote.ask));
                    }
                    let sp = pipe.engine().games.get(&id).and_then(|g| g.sports.clone());
                    // The replay tape keeps changes plus a 10 s heartbeat; the comparison above
                    // has already seen every sample.
                    let key = (id.clone(), quote.side);
                    let cur = (i64::from(quote.bid), i64::from(quote.ask), t_ms);
                    let write_row = rest_tape_last.get(&key).is_none_or(|(b, a, at)| {
                        *b != cur.0 || *a != cur.1 || t_ms - *at >= 10_000
                    });
                    if write_row {
                        rest_tape_last.insert(key, cur);
                    }
                    if write_row {
                        tapes.row(&TapeRow {
                            t: t_ms,
                            src: Source::Rest,
                            game: short,
                            side: quote.side,
                            bid_cc: Some(i64::from(quote.bid) * 100),
                            ask_cc: Some(i64::from(quote.ask) * 100),
                            mid2: Some(i64::from(quote.bid) + i64::from(quote.ask)),
                            seq: None,
                            synced: true,
                            period: sp.as_ref().map(|s| s.period),
                            clock: sp.as_ref().map(|s| s.clock_seconds),
                            status: sp.as_ref().map(|s| s.status.clone()),
                            history: pipe.engine().games.get(&id).map(|g| {
                                if g.history_complete {
                                    "COMPLETE"
                                } else {
                                    "UNCERTAIN"
                                }
                            }),
                        });
                    }
                }
            }
            // Convergence evidence (never a transport fault): compared for stream-owned games
            // (verify-only) and for degraded games (to know when the stream may resume managing).
            if is_verify || convergence.is_degraded(&id) {
                let gens_before = verify_gen_before.get(&id).copied();
                let conn_gen_before = verify_conn_gen_before;
                let in_game = pipe
                    .engine()
                    .games
                    .get(&id)
                    .and_then(|g| g.sports.as_ref())
                    .is_some_and(|s| s.status == "in");
                let rest_ok =
                    k_err.is_none() && k_ms <= crate::v1::convergence::REST_MAX_COMPARABLE_MS;
                let mut degraded_now = false;
                let mut recovered_now = false;
                for input in &inputs {
                    if let Input::Quote { quote, .. } = input
                        && let Some(b) = ws_book_state.get(&m.tickers[quote.side])
                        && let (Some(bc), Some(ac)) = (b.bid_cc, b.ask_cc)
                        && let Some((wb, wa, _)) = cents_conservative(bc, ac)
                    {
                        let before = gens_before.map_or(0, |g| g[quote.side]);
                        let after = ws_top_gen.get(&m.tickers[quote.side]).copied().unwrap_or(0);
                        // the stream must have been trustworthy for the whole REST interval: same
                        // connection, stream healthy now, this book synchronized
                        let ws_trusted =
                            b.synced && ws_state.authoritative() && conn_gen_before == ws_conn_gen;
                        let sample = crate::v1::convergence::Convergence::classify(
                            in_game,
                            before,
                            after,
                            ws_trusted,
                            rest_ok,
                            (wb, wa),
                            (quote.bid, quote.ask),
                        );
                        let verdict = convergence.observe(&id, sample, t_ms);
                        match sample {
                            crate::v1::convergence::Sample::Match => ws_rest_converged += 1,
                            crate::v1::convergence::Sample::InGameMismatch
                            | crate::v1::convergence::Sample::PregameMismatch => {
                                ws_rest_diverged += 1
                            }
                            _ => {}
                        }
                        if sample != crate::v1::convergence::Sample::Match {
                            tapes.event(
                                t_ms,
                                &serde_json::json!({
                                    "kind": "WS_REST_CONVERGENCE", "t": t_ms, "game": id, "side": quote.side,
                                    "sample": format!("{sample:?}"), "in_game": in_game,
                                    "ws_cents": [wb, wa], "rest_cents": [quote.bid, quote.ask],
                                    "rest_request_ms": k_ms,
                                }),
                            );
                        }
                        degraded_now |= verdict == crate::v1::convergence::Verdict::Degraded;
                        recovered_now |= verdict == crate::v1::convergence::Verdict::Recovered;
                    }
                }
                if recovered_now {
                    // The stream may manage this game again. Entry eligibility is the engine's
                    // history and is untouched: a blocked game stays blocked.
                    for t in &m.tickers {
                        if let Some(b) = ws_book_state.get_mut(t) {
                            b.degraded = false;
                        }
                    }
                    tapes.event(
                        t_ms,
                        &serde_json::json!({"kind": "WS_REST_CONVERGENCE_RECOVERED", "t": t_ms, "game": id}),
                    );
                }
                if degraded_now {
                    // Contain it to this game. Never the socket, never another game.
                    let live = pipe
                        .engine()
                        .games
                        .get(&id)
                        .and_then(|g| g.trade.as_ref())
                        .is_some_and(|t| !t.completed);
                    let resp = crate::v1::convergence::respond(
                        crate::v1::convergence::Verdict::Degraded,
                        live,
                    );
                    if resp.degrade_game {
                        for t in &m.tickers {
                            if let Some(b) = ws_book_state.get_mut(t) {
                                b.degraded = true;
                            }
                        }
                    }
                    tapes.event(
                        t_ms,
                        &serde_json::json!({"kind": "WS_REST_CONVERGENCE_DEGRADED", "t": t_ms, "game": id,
                            "block_entry": resp.block_entry, "live_position": live}),
                    );
                    if resp.block_entry {
                        let at = crate::engine::now_ms().max(last_at);
                        last_at = at;
                        match pipe.feed(
                            at,
                            Input::GameHistoryUncertain {
                                event_id: id.clone(),
                                reason: "WS_REST_CONVERGENCE_MISMATCH".into(),
                            },
                            Instant::now(),
                        ) {
                            Ok(()) => {}
                            Err(e) if e.starts_with("INPUT_REJECTED:") => rejected_inputs += 1,
                            Err(e) => return Err(e),
                        }
                    }
                    if resp.reconnect_socket {
                        ws_resync.store(true, std::sync::atomic::Ordering::Relaxed);
                    }
                }
            }
            let inputs = if is_verify { Vec::new() } else { inputs };
            for input in inputs {
                if coalesced(&input, tier, t_ms, &mut fed_quotes, &mut fed_status) {
                    continue;
                }
                fed += 1;
                queue
                    .push(input, Instant::now())
                    .map_err(|e| format!("INGEST_CRITICAL_OVERFLOW:{e:?}"))?;
            }
            let acts_before = pipe.action_log.len();
            drain!();
            let short = crate::v1::wsauth::short_event(&id);
            book.tape_push(serde_json::json!({
                "t": crate::engine::now_ms(), "src": "KALSHI", "game": short, "ok": k_err.is_none(),
                "ms": k_ms, "tier": tier.name(),
                "detail": k_err.unwrap_or_else(|| format!("{k_n} book/status inputs, {fed} fed")),
            }));
            book.tape_push(tape_model_row(
                pipe.engine(),
                &id,
                &short,
                "after_quotes",
                &pipe.action_log[acts_before.min(pipe.action_log.len())..],
            ));
            if let Some(g) = pipe.engine().games.get(&id)
                && let Some(f) = &g.first_touch
                && touch_seen.insert(id.clone())
            {
                book.tape_push(serde_json::json!({
                    "t": crate::engine::now_ms(), "src": "MODEL", "game": short, "ok": true,
                    "detail": format!("FIRST79 TOUCH observed: mid2={} quote_receive_to_decision_ms={} reason={}", f.quote.mid2(), crate::engine::now_ms() - f.quote.receive_ms, f.reason.clone().unwrap_or_else(|| "ELIGIBLE".into())),
                    "actions": [],
                }));
                book.touch_decision_ms
                    .push_back(crate::engine::now_ms() - f.quote.receive_ms);
            }
            // Real exit depth for a game with unpaired exposure (read on the worker with the batch).
            if let Some((side, Ok(bids))) = depth_read {
                let rx = crate::engine::now_ms();
                let _ = queue.push(
                    Input::Depth {
                        event_id: id.clone(),
                        side,
                        bids,
                        receive_ms: rx,
                    },
                    Instant::now(),
                );
                drain!();
            }
        }
        // ---- ESPN: requested here, answered by the worker thread, applied when the answer is back.
        // One scoreboard read per date covers the slate; per-game summaries only for games it did
        // not return. Nothing here can delay a book event.
        let espn_now = crate::engine::now_ms();
        if !espn_in_flight && espn_now - book.last_board_ms >= 3_000 {
            let mut wanted_boards: std::collections::BTreeSet<(&'static str, String)> =
                std::collections::BTreeSet::new();
            for g in pipe.engine().games.values() {
                let sport = match g.mapping.sport {
                    momento_strategy_nba::live_v1::Sport::NBA => "nba",
                    momento_strategy_nba::live_v1::Sport::NCAAB => "mens-college-basketball",
                };
                for d in fastpoll::scoreboard_dates(espn_now) {
                    wanted_boards.insert((sport, d));
                }
                if let Some(d) = fastpoll::ticker_date_ymd(&g.mapping.event_id) {
                    wanted_boards.insert((sport, d));
                }
            }
            let served: std::collections::BTreeSet<&str> =
                wanted.iter().map(|w| w.0.as_str()).collect();
            let mut summary_jobs: Vec<(String, Mapping)> = Vec::new();
            for (id, tier) in &tiers {
                let Some(g) = pipe.engine().games.get(id) else {
                    continue;
                };
                let m = &g.mapping;
                if m.espn_event_id.is_empty()
                    || (book.last_board_ok && last_board_ids.contains(&m.espn_event_id))
                {
                    continue;
                }
                let age = book
                    .espn
                    .get(id)
                    .and_then(|p| p.last_ok_ms)
                    .map(|t| espn_now - t);
                let limit = if tier.fast() { 3_000 } else { 12_000 };
                if (tier.fast() || served.contains(id.as_str())) && age.is_none_or(|a| a > limit) {
                    summary_jobs.push((id.clone(), (**m).clone()));
                }
            }
            book.last_board_ms = espn_now;
            espn_in_flight = true;
            let _ = espn_req_tx.send(EspnJob {
                boards: wanted_boards.into_iter().collect(),
                summaries: summary_jobs,
            });
        }
        #[allow(clippy::type_complexity)]
        let mut sports_jobs: Vec<(
            String,
            Mapping,
            Result<serde_json::Value, String>,
            u64,
            &'static str,
        )> = Vec::new();
        if let Ok(res) = espn_res_rx.try_recv() {
            espn_in_flight = false;
            espn_latency.record(Duration::from_millis(res.board_ms));
            book.board_requests += res.board_requests;
            book.board_errors += u64::from(res.board_failed);
            book.last_board_ok = !res.board_failed && !res.board.is_empty();
            last_board_ids = res.board.keys().cloned().collect();
            for (id, _) in &tiers {
                let Some(g) = pipe.engine().games.get(id) else {
                    continue;
                };
                let m = (*g.mapping).clone();
                if let Some(shaped) = res.board.get(&m.espn_event_id) {
                    sports_jobs.push((
                        id.clone(),
                        m,
                        Ok(shaped.clone()),
                        res.board_ms,
                        "scoreboard",
                    ));
                }
            }
            for (id, raw, ms) in res.summaries {
                if let Some(m) = pipe.engine().games.get(&id).map(|g| (*g.mapping).clone()) {
                    sports_jobs.push((id, m, raw, ms, "summary"));
                }
            }
        }
        for (id, m, raw, ms, how) in sports_jobs {
            let rx = crate::engine::now_ms();
            book.espn_this_cycle.push(id.clone());
            let e_input = match raw {
                Ok(raw) => espn_apply(&raw, &m, &id, rx, &mut book, &mut espn_stats),
                Err(e) => {
                    espn_stats.errors += 1;
                    PollBook::note(&mut book.espn, &id, Err(e));
                    None
                }
            };
            let e_err = book.espn.get(&id).and_then(|g| g.last_err.clone());
            let e_applied = e_input.is_some();
            if let Some(input) = e_input {
                queue
                    .push(input, Instant::now())
                    .map_err(|e| format!("INGEST_CRITICAL_OVERFLOW:{e:?}"))?;
            }
            let acts_before = pipe.action_log.len();
            drain!();
            let short = crate::v1::wsauth::short_event(&id);
            book.tape_push(serde_json::json!({
                "t": crate::engine::now_ms(), "src": "ESPN", "game": short, "ok": e_err.is_none(),
                "ms": ms, "detail": e_err.unwrap_or_else(|| format!("{how}: {}", if e_applied { "state applied" } else { "no state" })),
            }));
            book.tape_push(tape_model_row(
                pipe.engine(),
                &id,
                &short,
                "after_espn",
                &pipe.action_log[acts_before.min(pipe.action_log.len())..],
            ));
        }
        // ---- WS shadow + comparison. Nothing here reaches the strategy, a trade slot, or P&L.
        {
            let wall = crate::engine::now_ms();
            let mut desired = std::collections::BTreeSet::new();
            for (id, g) in &pipe.engine().games {
                let short = crate::v1::wsauth::short_event(id);
                for (side, t) in g.mapping.tickers.iter().enumerate() {
                    desired.insert(t.clone());
                    ticker_map
                        .entry(t.clone())
                        .or_insert_with(|| (id.clone(), side));
                }
                let c = cmp.entry(short).or_insert_with(|| {
                    GameCmp::new(
                        &crate::v1::wsauth::short_event(id),
                        g.mapping.sport == momento_strategy_nba::live_v1::Sport::NBA,
                    )
                });
                if let Some(sp) = &g.sports {
                    c.on_sports(&sp.status, sp.period, sp.clock_seconds);
                }
            }
            if ws_enabled && desired != last_ws_tickers {
                let _ = tick_tx.send(desired.clone());
                last_ws_tickers = desired;
            }
            for msg in ws_rx.try_iter().take(100_000) {
                ws_handle!(msg);
            }
            let live_games = pipe
                .engine()
                .games
                .values()
                .filter(|g| g.sports.as_ref().is_some_and(|s| s.status == "in"))
                .count();
            let mut fresh: Vec<feedcmp::Classification> = Vec::new();
            for (short, c) in cmp.iter_mut() {
                let rest_iv = intervals
                    .per_game
                    .iter()
                    .find(|(k, _)| k.ends_with(short.as_str()))
                    .and_then(|(_, v)| v.back().copied());
                if let Some(cl) = c.poll(wall, live_games, rest_iv) {
                    fresh.push(cl);
                }
            }
            for cl in fresh {
                cmp_counters.add(&cl);
                tapes.event(wall, &serde_json::json!({"kind": "FIRST79_CLASSIFICATION", "t": wall, "classification": cl}));
                book.tape_push(serde_json::json!({
                    "t": wall, "src": "MODEL", "game": cl.game, "ok": true,
                    "detail": format!("WS_VS_REST FIRST79 {:?}: delay {} ms, ws mid2 {}, rest mid2 {}", cl.class, cl.rest_detection_delay_ms.map_or("n/a".to_string(), |d| d.to_string()), cl.ws_first.mid2, cl.rest_first.as_ref().map_or("n/a".to_string(), |r| r.mid2.to_string())),
                    "actions": [],
                }));
            }
            tapes.flush();
            let day = feedtape::utc_day(wall);
            if wall - last_report_ms >= 3_600_000
                || (day != last_report_day && !last_report_day.is_empty())
            {
                if !last_report_day.is_empty() && day != last_report_day {
                    let _ = feedtape::generate_report(
                        state_dir,
                        &last_report_day,
                        cmp.len(),
                        cmp.values().filter(|c| c.ws_trust().is_none()).count(),
                    );
                }
                degrade!(
                    faults,
                    "feed_report",
                    feedtape::generate_report(
                        state_dir,
                        &day,
                        cmp.len(),
                        cmp.values().filter(|c| c.ws_trust().is_none()).count()
                    )
                    .map(|_| ())
                );
                tapes.prune();
                last_report_ms = wall;
                last_report_day = day;
            } else if last_report_day.is_empty() {
                last_report_day = day;
            }
        }
        cycles += 1;
        if saw_429 {
            backoff_ms = (backoff_ms * 2).clamp(500, BACKOFF_MAX_MS);
        } else {
            backoff_ms = 0;
        }
        let cycle_target = fastpoll::cycle_target(any_exposure, any_fast, tick);
        if cycle_started.elapsed() > cycle_target * 2 && any_fast {
            missed_cycles += 1;
        }
        book.cursor = book.cursor.wrapping_add(cold_served);
        book.cycle_ms
            .push_back(cycle_started.elapsed().as_millis() as u64);
        if book.cycle_ms.len() > 50 {
            book.cycle_ms.pop_front();
        }
        if crate::engine::now_ms() - last_projection_ms >= PROJECTION_EVERY_MS {
            degrade!(
                faults,
                "poll_tape",
                write_json_atomic(
                    &state_dir.join("poll_tape.json"),
                    &serde_json::json!({"written_ms": crate::engine::now_ms(), "cap": TAPE_CAP, "rows": book.tape}),
                )
            );
        }
        let espn_obs = espn_stats.to_json(&book);
        // Discovery and the fee-schedule read are blocking REST calls: they run on a background
        // thread (the REST client is lent to it and handed back), never on the decision thread.
        if let Some(h) = disc_handle.take() {
            if h.is_finished() {
                match h.join() {
                    Ok(out) => {
                        public = Some(out.public);
                        staged.extend(out.staged);
                        last_discovery = out.discovered.clone();
                        pending_fee_read = out.fee_read;
                        degrade!(
                            faults,
                            "development_ledger",
                            dev.append(
                                now,
                                "V1_DISCOVERY",
                                out.discovered,
                                &policy_hash,
                                &config_hash,
                                "nba-001",
                            )
                        );
                    }
                    Err(_) => return Err("DISCOVERY_WORKER_PANIC".into()),
                }
            } else {
                disc_handle = Some(h);
            }
        }
        let want_fee = fee_verifier.due(now) && pipe.engine().exposure_report().flat;
        if disc_handle.is_none()
            && public.is_some()
            && (last_disc_ms == 0 || now - last_disc_ms >= DISCOVERY_EVERY_MS || want_fee)
        {
            let run_discovery = last_disc_ms == 0 || now - last_disc_ms >= DISCOVERY_EVERY_MS;
            if run_discovery {
                last_disc_ms = now;
            }
            if let Some(mut pb) = public.take() {
                let engine_copy = pipe.engine().clone();
                let (series, mappings_c, p5_c) = (cfg.series.clone(), mappings.clone(), p5.clone());
                let store = state_dir.join("espn_mappings.json");
                disc_handle = Some(std::thread::spawn(move || {
                    let mut staged_out: VecDeque<Input> = VecDeque::new();
                    let discovered = if run_discovery {
                        discover_and_register(
                            &mut pb,
                            &engine_copy,
                            &series,
                            &mappings_c,
                            &p5_c,
                            now,
                            &mut staged_out,
                            &store,
                        )
                    } else {
                        serde_json::json!({"availability": "SKIPPED_THIS_RUN"})
                    };
                    let fee_read = want_fee.then(|| pb.series(&series, now / 1000));
                    DiscOut {
                        public: pb,
                        discovered,
                        staged: staged_out,
                        fee_read,
                    }
                }));
            }
        }
        // Fee schedule verification (only while the engine is flat; the read itself is off-thread).
        if let Some(read) = pending_fee_read.take() {
            use crate::v1::feeverify::FeeAction;
            let model = pipe.engine().policy.fee_model;
            let action = fee_verifier.observe(now, &model, read);
            let have = |id: &str, e: &Engine| e.authority.incidents.contains_key(id);
            let mut incident =
                |id: &str, p: Priority, st, why: &str, staged: &mut VecDeque<Input>| {
                    staged.push_back(Input::Incident {
                        incident: Incident {
                            id: id.into(),
                            priority: p,
                            state: st,
                            evidence_id: why.chars().take(160).collect(),
                            first_seen_ms: now,
                        },
                    });
                    let _ = alerts.raise(Alert::new(
                        &format!("{id}-{now}"),
                        now,
                        p,
                        why,
                        "fee-schedule",
                    ));
                };
            match action {
                FeeAction::RaiseMismatch(why) => incident(
                    "fee-model-mismatch",
                    Priority::P0,
                    momento_strategy_nba::portfolio_v1::PortfolioState::NoNewEntries,
                    &why,
                    &mut staged,
                ),
                FeeAction::RaiseUnverified(why) => incident(
                    "fee-unverified",
                    Priority::P1,
                    momento_strategy_nba::portfolio_v1::PortfolioState::NoNewEntries,
                    &why,
                    &mut staged,
                ),
                FeeAction::Clear => {
                    for id in ["fee-model-mismatch", "fee-unverified"] {
                        if have(id, pipe.engine()) {
                            staged.push_back(Input::ResolveIncident {
                                id: id.into(),
                                evidence_id: "series metadata re-verified".into(),
                            });
                        }
                    }
                }
                FeeAction::None => {}
            }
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
        drain!();
        if crate::engine::now_ms() - last_order_recon_ms >= ORDER_RECON_EVERY_MS {
            last_order_recon_ms = crate::engine::now_ms();
            pipe.reconcile_orders(crate::engine::now_ms().max(last_at))?;
        }
        // Writes the governor held back go out now, most urgent class first.
        pipe.drain_deferred(crate::engine::now_ms().max(last_at))?;
        let drained: Vec<(i64, momento_strategy_nba::live_v1::Action)> =
            std::mem::take(&mut pipe.action_log);
        for (at, action) in drained {
            if let momento_strategy_nba::live_v1::Action::HedgeDecision {
                event_id,
                at_ms,
                pairing_value_centicents,
                direct_exit_value_centicents,
                exit_priced_from_depth,
                decision,
                comparison_unavailable,
                depth_qty,
                depth_age_ms,
                ..
            } = &action
            {
                let key = match comparison_unavailable {
                    Some(code) => format!("ECONOMIC_COMPARE_UNAVAILABLE:{code}"),
                    None => "ECONOMIC_COMPARE_AVAILABLE".to_string(),
                };
                *econ_counts.entry(key).or_default() += 1;
                let un = || serde_json::json!("UNAVAILABLE");
                econ_last.insert(
                    event_id.clone(),
                    serde_json::json!({
                        "at_ms": at_ms,
                        "status": if comparison_unavailable.is_some() { "UNAVAILABLE" } else { "AVAILABLE" },
                        "reason": comparison_unavailable,
                        "decision": decision,
                        "pairing_value_centicents": if comparison_unavailable.is_some() { un() } else { serde_json::json!(pairing_value_centicents) },
                        "exit_value_centicents": if comparison_unavailable.is_some() { un() } else { serde_json::json!(direct_exit_value_centicents) },
                        "exit_priced_from_depth": exit_priced_from_depth,
                        "depth_age_ms": depth_age_ms.map_or_else(un, |v| serde_json::json!(v)),
                        "depth_qty_available": if comparison_unavailable.is_some() { un() } else { serde_json::json!(depth_qty) },
                    }),
                );
            }
            // Strategy identity flows into the execution ledger: every action of a game carries the
            // immutable lane that owns it (admission fixes it; it is never inferred from time).
            let mut body = serde_json::to_value(&action).unwrap_or_default();
            if let Some(ev) = body
                .get("event_id")
                .and_then(|v| v.as_str())
                .map(str::to_string)
                && let Some(g) = pipe.engine().games.get(&ev)
            {
                let lane = g
                    .trade
                    .as_ref()
                    .map(|t| t.lane)
                    .or_else(|| g.first_touch.as_ref().and_then(|f| f.lane));
                body["strategy_id"] =
                    lane.map_or(serde_json::Value::Null, |l| serde_json::json!(l.as_str()));
            }
            exec.append(at, "V1_ACTION", body, &policy_hash, &config_hash, "nba-001")?;
        }
        // Game phase transitions: the evidence that live ESPN states reach the reducer.
        let t_now = crate::engine::now_ms();
        for (id, g) in &pipe.engine().games {
            let Some(s) = g.sports.as_ref() else { continue };
            let key = (s.status.clone(), s.period);
            if last_phase.get(id) == Some(&key) {
                continue;
            }
            let from = last_phase.insert(id.clone(), key.clone());
            let age = |q: &Option<momento_strategy_nba::live_v1::Quote>| {
                q.as_ref().map(|q| serde_json::json!({"bid": q.bid, "ask": q.ask, "age_ms": t_now - q.receive_ms}))
            };
            let first_touch_reason = g.first_touch.as_ref().map(|f| f.reason.clone());
            let eligible = g.history_complete
                && g.first_touch.is_none()
                && momento_strategy_nba::live_v1::any_window(g.mapping.sport, s);
            let body = serde_json::json!({
                "event_id": id,
                "espn_event_id": g.mapping.espn_event_id,
                "from": from.map(|(st, p)| serde_json::json!({"status": st, "period": p})),
                "to": {"status": s.status, "period": s.period},
                "provider_state": s,
                "sports_receive_ms": s.received_ms,
                "sports_age_ms": t_now - s.received_ms,
                "espn_raw_status_block": book.raw.get(id),
                "book_a": age(&g.quotes[0]),
                "book_b": age(&g.quotes[1]),
                "mapping": g.mapping,
                "first79": {
                    "history_complete": g.history_complete,
                    "pregame_ready": g.pregame_ready,
                    "first_touch_seen": g.first_touch.is_some(),
                    "first_touch_reason": first_touch_reason,
                    "eligible_now": eligible,
                    "blocker": g.blocker,
                },
                "trade_present": g.trade.is_some(),
                "would_submit_actions_this_tick": pipe.action_log.iter().filter(|(_, a)| matches!(a, momento_strategy_nba::live_v1::Action::Submit { event_id, .. } if event_id == id)).count(),
                "evidence_class": "LIVE_PUBLIC_MARKET",
            });
            degrade!(
                faults,
                "transition_ledger",
                transitions.append(
                    t_now,
                    "V1_GAME_TRANSITION",
                    body,
                    &policy_hash,
                    &config_hash,
                    "nba-001"
                )
            );
        }
        // Compaction: snapshot only after a durable commit, then archive the old log.
        if pipe.wal.should_compact() {
            match pipe
                .wal
                .snapshot_and_rotate(t_now, option_env!("NBA001_BUILD_ID").unwrap_or("local"))
            {
                Ok(seq) => {
                    snapshots_taken += 1;
                    last_snapshot = Some((seq, t_now));
                    faults.remove("wal_snapshot");
                    let pruned = pipe.wal.prune_archives(t_now, 24 * 3_600_000);
                    degrade!(
                        faults,
                        "development_ledger",
                        dev.append(
                            t_now,
                            "V1_WAL_SNAPSHOT",
                            serde_json::json!({"seq": seq, "archives_pruned": pruned}),
                            &policy_hash,
                            &config_hash,
                            "nba-001",
                        )
                    );
                }
                // The log itself is unhealthy only for injected crashes; real I/O errors leave it
                // usable. Record and retry next tick.
                Err(e) if pipe.wal.is_healthy() => {
                    faults.insert("wal_snapshot".into(), e.chars().take(200).collect());
                }
                Err(e) => return Err(e),
            }
        }
        telemetry.push(serde_json::json!({"tick": ticks, "queue": queue.len()}));
        let _ = telemetry.drain_some(64);
        for (at, ev, reason) in std::mem::take(&mut pipe.critical_blocks) {
            let id = format!("p0-{}-{at}", reason.replace(':', "-"));
            alerts
                .raise(Alert::new(&id, at, Priority::P0, &reason, &ev))
                .map_err(|e| faults.insert("alert_outbox".into(), e))
                .ok();
        }
        let (delivered, failed) = alerts.deliver_pending(&mut human_sink, now);
        if delivered > 0 {
            last_alert_delivery_ms = Some(now);
        }
        let ctx = evidence::Context {
            mode: run_mode(&auth),
            build_id: option_env!("NBA001_BUILD_ID").unwrap_or("local"),
            binary_sha256: &binary_sha256,
            policy_hash: &policy_hash,
            config_hash: &config_hash,
            latency: pipe.metrics.snapshot(),
        };
        match evidence::write_due(state_dir, pipe.engine(), &ctx) {
            Ok(w) => {
                evidence_written += w.len();
                evidence_error = None;
                faults.remove("evidence");
            }
            Err(e) => {
                faults.insert("evidence".into(), e.chars().take(200).collect());
                evidence_error = Some(e);
            }
        }
        let write_governor = pipe.gov.snapshot(Instant::now());
        {
            let extra = serde_json::json!({
                "write_governor": write_governor,
                "alerts_pending": alerts.pending(),
                "fee_schedule": fee_verifier.status(crate::engine::now_ms()),
                "econ_counters": econ_counts,
            });
            match evidence::write_checkpoints(
                state_dir,
                pipe.engine(),
                &ctx,
                crate::engine::now_ms(),
                &extra,
            ) {
                Ok(w) => {
                    evidence_written += w.len();
                    faults.remove("evidence_checkpoint");
                }
                Err(e) => {
                    faults.insert("evidence_checkpoint".into(), e.chars().take(200).collect());
                }
            }
        }
        let engine = pipe.engine();
        let t_now = crate::engine::now_ms();
        let deploy_guard = {
            let rep = engine.exposure_report();
            let recon_ok = last_recon.get("ok").and_then(|v| v.as_bool()) == Some(true);
            let recon_age = engine
                .account_observed_ms
                .map(|m| crate::engine::now_ms() - m);
            let staged_len = staged.len();
            let recon_fresh = recon_ok && recon_age.is_some_and(|a| a <= 60_000);
            let account_flat =
                last_recon_positions.iter().all(|(_, q)| *q == 0) && last_recon_resting == 0;
            let state = if !recon_fresh {
                "UNKNOWN"
            } else if rep.flat && account_flat && staged_len == 0 {
                "FLAT"
            } else {
                "EXPOSED"
            };
            serde_json::json!({
                "state": state,
                "engine": rep,
                "account_positions_nonzero": last_recon_positions.iter().filter(|(_, q)| *q != 0).count(),
                "account_resting_orders": last_recon_resting,
                "reconciliation_fresh": recon_fresh,
                "reconciliation_age_ms": recon_age,
                "staged_inputs": staged_len,
            })
        };
        let loss_breaker = serde_json::to_value(engine.loss_snapshot(t_now))
            .unwrap_or_else(|_| serde_json::json!("UNAVAILABLE"));
        let age = |ms: Option<i64>| ms.map(|m| t_now - m);
        let live_ids: Vec<&String> = engine
            .games
            .iter()
            .filter(|(_, g)| g.sports.as_ref().is_some_and(|s| s.status == "in"))
            .map(|(i, _)| i)
            .collect();
        let exposed_ids: Vec<&String> = engine
            .games
            .iter()
            .filter(|(_, g)| g.trade.is_some())
            .map(|(i, _)| i)
            .collect();
        let max_age = |ids: &[&String]| -> serde_json::Value {
            if ids.is_empty() {
                return serde_json::json!("NO_SUCH_GAMES");
            }
            let mut worst: Option<i64> = None;
            for id in ids {
                match book.espn.get(*id).and_then(|g| g.last_ok_ms) {
                    Some(ms) => worst = Some(worst.map_or(t_now - ms, |w| w.max(t_now - ms))),
                    None => return serde_json::json!("NEVER_POLLED"),
                }
            }
            serde_json::json!(worst)
        };
        let all_ids: Vec<&String> = engine.games.keys().collect();
        let cold = engine
            .games
            .len()
            .saturating_sub(live_ids.len().max(exposed_ids.len()));
        let polling = serde_json::json!({
            "mapped_games": engine.games.len(),
            "games_polled_per_cycle_espn": book.espn_this_cycle.len(),
            "games_polled_per_cycle_quotes": book.quotes_this_cycle.len(),
            "cap_per_cycle": ESPN_PER_TICK,
            "kalshi_feed": {"transport": "REST_POLL", "sequence_state": "UNAVAILABLE_NOT_A_STREAM", "market_state_source": "per-poll event read", "urgent_mode": book.urgent_mode, "cycle_ms_last": book.cycle_ms.back(), "cycle_ms_max_last_50": book.cycle_ms.iter().max(), "tick_seconds": tick.as_secs()},
            "rotation_period_ticks": cold.div_ceil(ESPN_PER_TICK).max(1),
            "max_poll_age_ms_all": max_age(&all_ids),
            "live_game_poll_age_ms": max_age(&live_ids),
            "exposed_game_poll_age_ms": max_age(&exposed_ids),
            "never_polled_espn": all_ids.iter().filter(|i| !book.espn.contains_key(**i)).count(),
            "never_polled_quotes": all_ids.iter().filter(|i| !book.quotes.contains_key(**i)).count(),
            "failing_espn": book.espn.iter().filter(|(_, g)| g.last_err.is_some()).map(|(i, g)| serde_json::json!({"event_id": i, "error": g.last_err, "errors": g.errors})).collect::<Vec<_>>(),
            "failing_quotes": book.quotes.iter().filter(|(_, g)| g.last_err.is_some()).map(|(i, g)| serde_json::json!({"event_id": i, "error": g.last_err, "errors": g.errors})).collect::<Vec<_>>(),
        });
        let tiers_now: BTreeMap<String, Tier> = fastpoll::classify(engine).into_iter().collect();
        let games: Vec<serde_json::Value> = engine
            .games
            .iter()
            .map(|(id, g)| {
                let q = |q: &Option<momento_strategy_nba::live_v1::Quote>| match q {
                    Some(q) => serde_json::json!({"bid": q.bid, "ask": q.ask, "age_ms": t_now - q.receive_ms}),
                    None => serde_json::json!("UNAVAILABLE"),
                };
                serde_json::json!({
                    "event_id": id,
                    "espn_event_id": g.mapping.espn_event_id,
                    "tickers": g.mapping.tickers,
                    "espn": match &g.sports {
                        Some(s) => serde_json::json!({
                            "status": s.status, "period": s.period, "clock_seconds": s.clock_seconds,
                            "score": s.scores, "state_age_ms": t_now - s.received_ms,
                        }),
                        None => serde_json::json!("UNAVAILABLE"),
                    },
                    "espn_last_success_age_ms": age(book.espn.get(id).and_then(|p| p.last_ok_ms)),
                    "espn_last_error": book.espn.get(id).and_then(|p| p.last_err.clone()),
                    "kalshi_book_a": q(&g.quotes[0]),
                    "kalshi_book_b": q(&g.quotes[1]),
                    "kalshi_last_success_age_ms": age(book.quotes.get(id).and_then(|p| p.last_ok_ms)),
                    "kalshi_last_error": book.quotes.get(id).and_then(|p| p.last_err.clone()),
                    "first79": {
                        "history_status": if g.history_complete { "COMPLETE" } else { "UNCERTAIN_OR_NOT_YET_ESTABLISHED" },
                        "pregame_ready": g.pregame_ready,
                        "first_touch": match &g.first_touch {
                            Some(f) => serde_json::json!({"mid2": f.quote.mid2(), "reason": f.reason}),
                            None => serde_json::json!("NONE_YET"),
                        },
                        "eligible": g.history_complete && g.first_touch.is_none()
                            && g.sports.as_ref().is_some_and(|s| momento_strategy_nba::live_v1::any_window(g.mapping.sport, s)),
                        "reason": g.blocker,
                    },
                    "trade": g.trade.is_some(),
                    "strategy_lane": g
                        .trade
                        .as_ref()
                        .map(|t| t.lane.as_str())
                        .or_else(|| g.first_touch.as_ref().and_then(|f| f.lane).map(|l| l.as_str())),
                    "poll_urgency": tiers_now.get(id).map_or("IDLE", |t| t.name()),
                    "ws_state": if ws_game_ok(engine, &ws_book_state, id, ws_state.authoritative()) {
                        "WS_SYNCED"
                    } else if ws_state.authoritative() {
                        "WS_RESYNCING"
                    } else {
                        ws_state.name()
                    },
                    "ws_last_message_age_ms": ws_status
                        .as_ref()
                        .and_then(|s| s.last_msg_age_ms)
                        .map_or_else(|| serde_json::json!("UNAVAILABLE"), |v| serde_json::json!(v)),
                    "ws_sequence": g.mapping.tickers.iter().map(|t| ws_seq.get(t).map_or_else(|| serde_json::json!("UNAVAILABLE"), |v| serde_json::json!(v))).collect::<Vec<_>>(),
                    "history_trust": if g.history_complete { "COMPLETE" } else { "UNCERTAIN_OR_NOT_YET_ESTABLISHED" },
                    "GAME_FEED_AUTHORITY": game_authority_name(g, ws_authoritative && ws_game_ok(engine, &ws_book_state, id, true)),
                    "market_trust": convergence.trust_json(id),
                    "rest_fallback_active": !(ws_authoritative && ws_game_ok(engine, &ws_book_state, id, true)),
                    "entry_latency": {
                        "FIRST_WS_78_TS": cmp.get(&crate::v1::wsauth::short_event(id)).and_then(|c| c.ws_first().map(|t| t.t_ms)),
                        "FIRST_REST_78_TS": cmp.get(&crate::v1::wsauth::short_event(id)).and_then(|c| c.rest_first().map(|t| t.t_ms)),
                        "WS_ENTRY_LEAD_MS": cmp.get(&crate::v1::wsauth::short_event(id)).and_then(|c| match (c.ws_first(), c.rest_first()) { (Some(w), Some(r)) => Some(r.t_ms - w.t_ms), _ => None }),
                    },
                    "hedge_latency": {
                        "FIRST_WS_STOP_B_TS": cmp.get(&crate::v1::wsauth::short_event(id)).and_then(|c| c.first_ws_stop_b_ms()),
                        "FIRST_REST_STOP_B_TS": cmp.get(&crate::v1::wsauth::short_event(id)).and_then(|c| c.first_rest_stop_b_ms()),
                        "WS_STOP_LEAD_MS": cmp.get(&crate::v1::wsauth::short_event(id)).and_then(|c| match (c.first_ws_stop_b_ms(), c.first_rest_stop_b_ms()) { (Some(w), Some(r)) => Some(r - w), _ => None }),
                        "HEDGE_TRIGGER_TS": g.trade.as_ref().and_then(|t| t.hedge_trigger_ms),
                        "HEDGE_ELAPSED_MS": g.trade.as_ref().and_then(|t| t.hedge_trigger_ms).map(|ms| t_now - ms),
                    },
                })
            })
            .collect();
        let unknown_engine = engine
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .flat_map(|t| t.book.orders.iter())
            .filter(|o| matches!(o.status, momento_strategy_nba::OrderStatus::Unknown { .. }))
            .count();
        // What the open trades still need (unspent entry + hedge reserve), not their full budgets.
        let reserved_cc: i64 = engine
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .map(|t| momento_strategy_nba::live_v1::remaining_reservation_cc(&engine.policy, t))
            .sum();
        let (tail_rows, tail_bytes) = pipe.wal.tail_stats();
        let archive_files = std::fs::read_dir(state_dir.join("wal-archive"))
            .map(|d| d.count())
            .unwrap_or(0);
        let execution = serde_json::json!({
            "wal": {
                "seq": pipe.wal.seq(), "healthy": pipe.wal.is_healthy(),
                "tail_rows": tail_rows, "tail_bytes": tail_bytes,
                "snapshots_taken_this_process": snapshots_taken,
                "last_snapshot_seq": last_snapshot.map(|s| s.0),
                "last_snapshot_age_ms": last_snapshot.map(|s| t_now - s.1),
                "recovered_from_snapshot_seq": pipe.wal.recovered_from_snapshot_seq,
                "archive_files": archive_files,
            },
            "outbox": {
                "rows": pipe.outbox.len(),
                "would_submit": pipe.outbox.count_state(&crate::v1::outbox::OutboxState::SendingBlockedProductionCompiledOut),
                "unknown_in_outbox": pipe.outbox.count_state(&crate::v1::outbox::OutboxState::Unknown),
            },
            "unknown_orders_engine": unknown_engine,
            "simulated_fills": "NONE",
            "real_production_orders_sent": pipe.venue.mutations_sent(),
            "shadow_refusals": pipe.venue.shadow_refusals,
        });
        let disc_n = |k: &str| {
            last_discovery
                .get(k)
                .cloned()
                .unwrap_or(serde_json::json!("UNAVAILABLE"))
        };
        let risk = serde_json::json!({
            "active_incidents": engine.authority.incidents,
            "portfolio_state": format!("{:?}", engine.authority.state()),
            "feed_gaps_injected": queue.stats.gaps_injected,
            "mapping": {"proposed": disc_n("proposed"), "ambiguous": disc_n("ambiguous"), "accepted_new": disc_n("accepted"), "team_catalog_error": disc_n("team_catalog_error")},
            "storage_faults": faults,
            "account_mismatch": !engine.account_clean,
            "duplicate_writer": {"lease_held_by_this_process": true, "second_instance_refused": "ALREADY_RUNNING (exit 78)"},
            "rejected_inputs": rejected_inputs,
        });
        let runtime = serde_json::json!({
            "pid": std::process::id(),
            "uptime_s": process_started.elapsed().as_secs(),
            "heartbeat_ms": t_now,
            "restart_count": "UNAVAILABLE_FROM_PROCESS_SEE_SYSTEMD_NRestarts",
            "tick_seconds": tick.as_secs(),
            "ticks_this_process": ticks,
            "engine_clock": {"source": "WALL_ANCHORED_AT_START_THEN_OS_MONOTONIC", "skew_vs_wall_ms": crate::engine::clock_skew_ms()},
        });
        let unavailable = || serde_json::json!("UNAVAILABLE");
        let ws_shadow_json = if let (true, Some(st)) = (ws_enabled, ws_status.as_ref()) {
            let rest_last = book
                .quotes
                .values()
                .filter_map(|p| p.last_ok_ms)
                .max()
                .map(|t| t_now - t);
            serde_json::json!({
                "WS_SHADOW": if st.connected && st.subscribed { "ACTIVE" } else { "CONNECTING_OR_DOWN" },
                "WS_CONNECTED": st.connected,
                "WS_SUBSCRIPTIONS_ACTIVE": st.subscribed && st.expected_tickers > 0,
                "WS_LAST_MESSAGE_AGE_MS": st.last_msg_age_ms.map_or_else(unavailable, |v| serde_json::json!(v)),
                "WS_SEQUENCE_GAPS": st.gaps,
                "WS_RESYNCS": st.stats.resyncs.saturating_sub(1),
                "WS_RECONNECTS": st.reconnects.saturating_sub(1),
                "WS_CONNECT_FAILURES": st.connect_failures,
                "WS_BOOKS_SYNCED": st.synced,
                "WS_BOOKS_UNCERTAIN": st.uncertain,
                "WS_EXPECTED_MARKETS": st.expected_tickers,
                "WS_DUPLICATES_IGNORED": st.stats.duplicates,
                "WS_MALFORMED": st.stats.malformed,
                "WS_SNAPSHOT_MISMATCHES": st.stats.mismatches,
                "WS_MESSAGES": st.stats.messages,
                "WS_DROPPED_BY_BACKPRESSURE": st.dropped_messages,
                "REST_LAST_POLL_AGE_MS": rest_last.map_or_else(unavailable, |v| serde_json::json!(v)),
                "WS_FIRST79_COUNT": cmp_counters.ws_first79,
                "REST_FIRST79_COUNT": cmp_counters.rest_first79,
                "REST_MISSED_FIRST79": cmp_counters.missed,
                "REST_LATE_FIRST79": cmp_counters.late + cmp_counters.price_late,
                "REST_FALSE_FIRST79": cmp_counters.false_first,
                "FIRST79_HISTORY_UNCERTAIN_EVENTS": cmp_counters.uncertain,
                "REST_P95_DETECTION_DELAY_MS": cmp_counters.delay_pct(0.95).map_or_else(unavailable, |v| serde_json::json!(v)),
                "latency": {
                    "socket_receive_to_parsed_us": ws_parse_lat.summary(),
                    "parsed_to_canonical_book_us": ws_book_lat.summary(),
                    "book_update_to_shadow_decision_us": ws_decision_lat.summary(),
                    "first79_detection_to_durable_intent": "UNAVAILABLE_SHADOW_NEVER_CREATES_INTENT",
                    "durable_intent_to_order_send_boundary": pipe.metrics.snapshot().get("intent_to_boundary").cloned(),
                    "send_to_ack": "UNAVAILABLE_NO_LIVE_ORDER_YET",
                    "clock_note": "monotonic Instant within this process; exchange timestamps are not compared to local clocks",
                },
                "ws_updates_applied": ws_updates_total,
                "hot_path": {
                    "FEED_AUTHORITY": if ws_authoritative { "WS" } else { "REST" },
                    "authority_requested_by_authorization": auth.feed_authority,
                    "authority_switches": feed_switches,
                    "ws_quotes_fed_to_reducer": ws_fed_total,
                    "ws_refresh_feeds": ws_fed_refresh,
                    "ws_subcent_levels_rounded_against_us": ws_subcent,
                    "ws_receive_to_reducer_returned": ws_hot_lat.summary(),
                    "pipeline_event_to_send_boundary": pipe.metrics.snapshot().get("event_to_send").cloned(),
                    "pipeline_decision": pipe.metrics.snapshot().get("decision").cloned(),
                    "pipeline_durable_commit": pipe.metrics.snapshot().get("durable_commit").cloned(),
                    "pipeline_signal_to_durable_intent": pipe.metrics.snapshot().get("signal_to_durable_intent").cloned(),
                    "pipeline_intent_to_boundary_includes_ack": pipe.metrics.snapshot().get("intent_to_boundary").cloned(),
                    "rest_verification": {"converged": ws_rest_converged, "diverged": ws_rest_diverged, "resync_requests_pending": ws_resync.load(std::sync::atomic::Ordering::Relaxed)},
                    "failure_classes": {
                        "WS_SEQUENCE_GAP": ws_failures_seq_gap,
                        "WS_TRANSPORT_FAILURE": ws_failures_transport,
                        "WS_LOCAL_BOOK_CORRUPTION": {"count": ws_failures_book_corruption, "scope": "ONE_MARKET_NEVER_THE_SOCKET", "recent": ws_market_faults.iter().collect::<Vec<_>>()},
                        "WS_REST_CONVERGENCE_MISMATCH": convergence.summary(),
                        "note": "only the first two may reconnect or resync the socket",
                    },
                    "rest_fallback_games": if ws_authoritative { serde_json::json!(engine.games.keys().filter(|id| !ws_game_ok(engine, &ws_book_state, id, true)).count()) } else { serde_json::json!("ALL_GAMES_REST_AUTHORITY") },
                },
                "tape": {"rows_written": tapes.rows_written, "rows_dropped": tapes.rows_dropped, "last_error": tapes.last_error},
                "recent_events": ws_events,
                "promotion": if ws_authoritative { "WS_PRODUCTION_AUTHORITY_ENTRY_AND_HEDGE" } else { "WS_NOT_AUTHORITATIVE_NOW (REST fallback active or authorization pins REST)" },
                "feed_authority": if ws_authoritative { "WS (entry + hedge, all lanes); REST = fallback / resync / verify" } else { "REST (fallback active or pinned); WebSocket telemetry only until WS_SYNCED" },
            })
        } else {
            serde_json::json!({"WS_SHADOW": if ws_enabled { "STARTING" } else { "DISABLED_NO_CREDENTIAL" }, "values": "UNAVAILABLE"})
        };
        let fast_poll = serde_json::json!({
            "FAST_REST": if book.fast_mode { "ACTIVE_ENTRY_WINDOW" } else { "ARMED_IDLE_NO_GAME_IN_WINDOW" },
            "tiers": book.tier_counts,
            "cycles": cycles,
            "missed_or_late_cycles": missed_cycles,
            "cycle_target_ms": fastpoll::cycle_target(book.urgent_mode, book.fast_mode, tick).as_millis() as u64,
            "kalshi_workers": KALSHI_WORKERS,
            "kalshi_poll_interval_fast_games": fastpoll::summary(&intervals.fast),
            "kalshi_poll_interval_all_games": fastpoll::summary(&intervals.all),
            "kalshi_request_latency": kalshi_latency.summary(),
            "espn": {
                "mode": "SCOREBOARD_PER_DATE_WITH_SUMMARY_FALLBACK",
                "clock_normalization": espn::clock_counters(),
                "scoreboard_requests": book.board_requests,
                "scoreboard_errors": book.board_errors,
                "scoreboard_request_latency": espn_latency.summary(),
                "state_age_ms_max": engine.games.values().filter_map(|g| g.sports.as_ref()).map(|s| t_now - s.received_ms).max(),
            },
            "rate_limit": budget.snapshot(),
            "backoff_ms": backoff_ms,
            "first79_detection": if book.touch_decision_ms.is_empty() { serde_json::json!("UNAVAILABLE_NO_TOUCH_YET") } else { serde_json::json!({"n": book.touch_decision_ms.len(), "quote_receive_to_decision_ms_max": book.touch_decision_ms.iter().max()}) },
            "queue_age": pipe.metrics.snapshot().get("queue_age").cloned(),
            "process": fastpoll::process_usage(),
        });
        let availability_report = {
            let account_ok = engine.account_clean
                && engine.account_observed_ms.is_some_and(|ts| {
                    t_now >= ts && t_now - ts <= engine.policy.account_max_age_ms
                });
            let armed_now = auth.entries_armed && pipe.venue.authority.entries_armed;
            let storage_ok = pipe.wal.is_healthy();
            let samples: BTreeMap<String, crate::v1::availability::GameSample> = engine
                .games
                .iter()
                .map(|(id, g)| {
                    (
                        id.clone(),
                        crate::v1::availability::sample(
                            g,
                            &engine.policy,
                            t_now,
                            account_ok,
                            armed_now,
                            storage_ok,
                        ),
                    )
                })
                .collect();
            avail.tick(t_now, &samples);
            let avail_eligible_now = samples.values().filter(|s| s.eligible).count();
            if t_now - avail_persisted_ms >= 30_000 {
                avail_persisted_ms = t_now;
                let _ = write_json_atomic(
                    &state_dir.join("availability.json"),
                    &serde_json::json!({"availability": avail, "last_ms": t_now, "eligible_games": avail_eligible_now}),
                );
            }
            avail.report()
        };
        let room = ControlRoom {
            availability: availability_report,
            runtime,
            polling,
            games: serde_json::Value::Array(games),
            execution,
            risk,
            mode: run_mode(&auth),
            production_orders_compiled: venue::PRODUCTION_ORDERS_COMPILED,
            armed: auth.entries_armed && pipe.venue.authority.entries_armed,
            executing: pipe.venue.authority.manage_live,
            policy_hash: policy_hash.clone(),
            config_hash: config_hash.clone(),
            identity: serde_json::json!({
                "git_sha": option_env!("NBA001_GIT_SHA").unwrap_or("UNAVAILABLE"),
                "build_id": option_env!("NBA001_BUILD_ID").unwrap_or("local"),
                "binary_sha256": binary_sha256,
                "service_version": env!("CARGO_PKG_VERSION"),
                "unit": "momento-nba-001.service",
                "host": std::fs::read_to_string("/etc/hostname").map(|h| h.trim().to_string()).unwrap_or_else(|_| "UNAVAILABLE".into()),
                "mode": run_mode(&auth),
            }),
            authorization: serde_json::json!({
                "PRODUCTION_CAPABLE_BUILD": auth.production_capable_build,
                "PRODUCTION_ADAPTER_ON_HOST": auth.production_adapter_present,
                "RUNTIME_AUTHORIZED": auth.runtime_authorized,
                "ORCHESTRA_AUTHORIZED": auth.orchestra_authorized,
                "ARMED_REQUESTED": auth.armed_requested,
                "ARMED": auth.entries_armed && pipe.venue.authority.entries_armed,
                "EXECUTING": pipe.venue.authority.manage_live,
                "live_boundary_connected": pipe.venue.live_ready(),
                "live_boundary_error": pipe.venue.live_load_error,
                "live_trades": pipe.venue.live_trade_count(),
                "mutations_sent": pipe.venue.mutations_sent(),
                "gates": auth.gates,
                "note": "ARMED is derived every tick from the authorization file (bound to binary/policy/config/contract hashes) and live gates; it is never a config flag",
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
                "rejected_inputs": rejected_inputs,
                "last_rejection": last_rejection,
            }),
            settlement: settlement_status.clone(),
            alert_delivery: serde_json::json!({
                "channel": human_sink.name(),
                "human_push_channel": if human_sink.dest.is_some() { "SNS_CONFIGURED" } else { "HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED" },
                "destination_error": destination_error,
                "alert_state_note": "P0/P1 alerts persist durably, are journaled and retried; external push only when alert_destination.json is configured by the owner (never guessed)",
                "delivered_now": delivered,
                "failed_now": failed,
                "pending": alerts.pending(),
                "health": if failed > 0 { "DELIVERY_FAILING" } else if human_sink.dest.is_some() { "OK" } else { "JOURNAL_ONLY_NO_HUMAN_CHANNEL" },
                "last_delivery_age_ms": last_alert_delivery_ms.map_or_else(|| serde_json::json!("NEVER"), |t| serde_json::json!(now - t)),
            }),
            account: serde_json::json!({
                "clean": engine.account_clean,
                "cash_centicents": engine.account_cash_centicents,
                "epochs": engine.epochs.is_some(),
                "last_reconciliation": last_recon,
                "last_reconciliation_age_ms": age(engine.account_observed_ms),
                "reserved_trade_budgets_centicents": reserved_cc,
                "available_collateral_centicents": engine.account_cash_centicents - reserved_cc,
                "hedge_reserve": "UNAVAILABLE_NOT_MODELLED_IN_V1",
                "position_value_cents": last_recon.get("portfolio_value_cents").cloned().unwrap_or(serde_json::json!("UNAVAILABLE")),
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
            owner_blanks: owner_blanks.clone(),
            implemented: true,
            tested: true,
            connected: engine.account_clean
                || espn_obs.get("polled").and_then(|v| v.as_u64()).unwrap_or(0) > 0,
            reconciled: engine.account_clean,
            deployed: true,
            healthy: engine.account_clean && pipe.wal.is_healthy() && !queue.pressure(),
            ingest_queue: queue.len(),
            fractional_fills: "WHOLE_CONTRACTS_ONLY_FAIL_CLOSED",
            fast_poll,
            write_governor,
            loss_breaker,
            deploy_guard: deploy_guard.clone(),
            feed: serde_json::json!({
                "ENTRY_FEED_AUTHORITY": if ws_authoritative { "WS" } else { "REST" },
                "HEDGE_FEED_AUTHORITY": if ws_authoritative { "WS" } else { "REST" },
                "authority_requested_by_authorization": auth.feed_authority,
                "WS_STATE": ws_state.name(),
                "REST_ROLE": if ws_authoritative { "FALLBACK_SNAPSHOT_RESYNC_VERIFY_DISCOVERY_RECONCILE" } else { "PRIMARY_UNTIL_WS_SYNCED" },
                "FAST_FALLBACK_READY": "YES (all four lane windows + approaching + live exposure are fast tiers)",
                "WS_GAPS": ws_status.as_ref().map_or_else(|| serde_json::json!("UNAVAILABLE"), |s| serde_json::json!(s.gaps)),
                "WS_RECONNECTS": ws_status.as_ref().map_or_else(|| serde_json::json!("UNAVAILABLE"), |s| serde_json::json!(s.reconnects)),
                "WS_RESYNCS": ws_status.as_ref().map_or_else(|| serde_json::json!("UNAVAILABLE"), |s| serde_json::json!(s.stats.resyncs)),
                "WS_TO_REST_FAILOVERS": ws_failover.count,
                "failover": ws_failover,
                "latency": {
                    "ENTRY": pipe.metrics.entry.summary(),
                    "HEDGE_TRIGGER": pipe.metrics.hedge.summary(),
                    "HEDGE_TRIGGER_TO_FIRST_ACTION": if pipe.metrics.hedge_trigger_to_first_action.count == 0 { serde_json::json!("PENDING") } else { pipe.metrics.hedge_trigger_to_first_action.summary() },
                    "HEDGE_TRIGGER_TO_CANCEL_SEND": if pipe.metrics.hedge_trigger_to_cancel_send.count == 0 { serde_json::json!("PENDING") } else { pipe.metrics.hedge_trigger_to_cancel_send.summary() },
                    "HEDGE_RECON_TO_SUBMIT": if pipe.metrics.hedge_recon_to_submit.count == 0 { serde_json::json!("PENDING") } else { pipe.metrics.hedge_recon_to_submit.summary() },
                },
            }),
            fleet: serde_json::to_value(engine.fleet_snapshot(t_now)).unwrap_or_else(|_| serde_json::json!("UNAVAILABLE")),
            strategy: serde_json::json!({
                "STRATEGY_VERSION": momento_strategy_nba::live_v1::STRATEGY_VERSION,
                "strategy_ids": momento_strategy_nba::live_v1::LaneId::ALL.map(|l| l.as_str()),
                "signal": "first verified in-game midpoint >= 79c (bid + ask >= 158)",
                "entry_range_cents": [momento_strategy_nba::live_v1::ENTRY_MIN_CENTS, momento_strategy_nba::live_v1::ENTRY_MAX_CENTS],
                "signal_dead_when_best_ask_above": momento_strategy_nba::live_v1::SIGNAL_DEAD_ASK_ABOVE,
                "stop_b_best_bid": {"LOW_77_78": momento_strategy_nba::live_v1::STOP_B_BID_LOW, "HIGH_79_83": momento_strategy_nba::live_v1::STOP_B_BID_HIGH},
                "catastrophe_b_best_bid": momento_strategy_nba::live_v1::CATASTROPHE_B_BID,
                "label": "LOSS_CONTAINMENT_STOP (not breakeven, not zero gross)",
                "entry_min_reprice_interval_ms": engine.policy.entry_reprice_ms,
                "hedge_min_reprice_interval_ms": engine.policy.hedge_reprice_ms,
                "migration_state": {
                    "live_economic_state": engine.session_key(t_now).ok().and_then(|k| crate::v1::migration::live_values(engine, &k).ok()),
                    "migration_record": std::fs::read(state_dir.join(crate::v1::migration::MIGRATION_FILE)).ok().and_then(|b| serde_json::from_slice::<serde_json::Value>(&b).ok()),
                },
            }),
            market_trust: serde_json::json!({
                "ws_state": ws_state.name(),
                "failure_classes": "see feed.failure_classes",
                "games_not_ws_authoritative": engine.games.keys().filter(|id| !ws_game_ok(engine, &ws_book_state, id, ws_authoritative)).count(),
                "convergence": convergence.summary(),
            }),
            account_trust: serde_json::json!({
                "account_clean": engine.account_clean,
                "account_observed_ms": engine.account_observed_ms,
                "account_age_ms": engine.account_observed_ms.map(|t| t_now - t),
                "account_max_age_ms": engine.policy.account_max_age_ms,
                "meaning": "local economic state provably equals Kalshi account/order/position state; never set by a market-data fault",
            }),
            fill_price_report: engine.fill_price_report(),
            economic_comparison: serde_json::json!({
                "counters": econ_counts,
                "last_by_game": econ_last,
            }),
            emergency: serde_json::Value::Array(
                engine
                    .games
                    .iter()
                    .filter_map(|(id, g)| g.trade.as_ref().map(|t| (id, t)))
                    .filter(|(_, t)| !t.completed && (t.emergency || t.exit_state != momento_strategy_nba::live_v1::ExitLadderState::default()))
                    .map(|(id, t)| {
                        let ex = t.book.exposure();
                        let exits: Vec<&momento_strategy_nba::OrderRecord> = t
                            .book
                            .orders
                            .iter()
                            .filter(|o| o.spec.role == momento_strategy_nba::OrderRole::Emergency)
                            .collect();
                        let rungs_done = exits
                            .iter()
                            .filter(|o| matches!(o.status, momento_strategy_nba::OrderStatus::Filled | momento_strategy_nba::OrderStatus::Cancelled))
                            .count();
                        serde_json::json!({
                            "event_id": id,
                            "exit_state": t.exit_state,
                            "exit_kind": t.exit_kind,
                            "current_ladder_rung": exits.last().map_or_else(|| serde_json::json!("NONE_YET"), |o| serde_json::json!(o.spec.price_cents)),
                            "rungs_completed": rungs_done,
                            "floor_attempted": exits.iter().any(|o| o.spec.price_cents == 1),
                            "floor_exhausted": t.exit_state == momento_strategy_nba::live_v1::ExitLadderState::FloorExhausted,
                            "residual_unpaired_a": ex.unhedged_original,
                            "last_exit_order": exits.last().map(|o| serde_json::json!({
                                "client_order_id": o.spec.client_order_id,
                                "price_cents": o.spec.price_cents,
                                "count": o.spec.count,
                                "status": o.status,
                                "fills": o.confirmed_filled(),
                            })),
                            "reconciliation_state": if !ex.inconsistent.is_empty() { "INCONSISTENT" } else if t.book.orders.iter().all(|o| o.is_settled()) { "SETTLED" } else { "ORDERS_IN_FLIGHT_OR_UNRECONCILED" },
                        })
                    })
                    .collect(),
            ),
            quantity: serde_json::json!({
                "precision": "WHOLE_CONTRACTS",
                "policy": "B: whole contracts only; fractional evidence fails closed",
                "fractional_compatible": false,
                "wire_parse": "count_fp parsed exactly in hundredths",
                "fractional_holdings_incident": engine.authority.incidents.contains_key("fractional-holdings"),
                "last_incompatible_evidence": last_recon_fractional.clone(),
            }),
            fees: {
                let m = engine.policy.fee_model;
                serde_json::json!({
                    "model": {
                        "fee_type": format!("{:?}", m.fee_type),
                        "multiplier_milli": m.multiplier_milli,
                        "precision": format!("{:?}", m.precision),
                        "fee_version": engine.policy.fee_version,
                    },
                    "schedule_verification": fee_verifier.status(t_now),
                    "actual_vs_expected": {
                        "fills_compared": engine.fee_audit.compared,
                        "mismatches": engine.fee_audit.mismatches,
                        "fills_fee_unread": engine.fee_audit.unread,
                        "last": engine.fee_audit.last,
                        "last_mismatch": engine.fee_audit.last_mismatch,
                        "note": "EXPECTED_FEE_CC / ACTUAL_FEE_CC / DELTA_CC per fill; a nonzero delta blocks new entries until the owner resolves fee-actual-mismatch",
                    },
                })
            },
            ws_shadow: ws_shadow_json,
            outbox_len: pipe.outbox.len(),
            alerts_pending: alerts.pending(),
            backpressure: queue.pressure().then(|| "INGEST_NEAR_CAPACITY".to_string()),
        };
        let write_now = crate::engine::now_ms() - last_projection_ms >= PROJECTION_EVERY_MS;
        let room_v = serde_json::to_value(&room).map_err(|e| e.to_string())?;
        if write_now {
            degrade!(
                faults,
                "control_room_projection",
                write_json_atomic(&state_dir.join("v1_control_room.json"), &room_v)
            );
        }
        let contract_file_sha = hex(&std::fs::read(&cfg.contract_path).unwrap_or_default());
        if write_now {
            last_projection_ms = crate::engine::now_ms();
        }
        degrade!(
            faults,
            "status_projection",
            write_json_atomic(
                &state_dir.join("status.json"),
                &serde_json::json!({
                    "heartbeat_at": now / 1000,
                    "binary_sha256": binary_sha256,
                    "config_mode": "first78_live_v1",
                    "contract_sha256": contract_file_sha,
                    "submits": pipe.venue.authority.manage_live,
                    "production_orders_compiled": venue::PRODUCTION_ORDERS_COMPILED,
                    "mode": run_mode(&auth),
                    "armed": auth.entries_armed && pipe.venue.authority.entries_armed,
                    "executing": pipe.venue.authority.manage_live,
                    "deploy_guard": deploy_guard,
                }),
            )
        );
        if ticks == 1 {
            degrade!(
                faults,
                "development_ledger",
                dev.append(
                    now,
                    "V1_SUPERVISOR_START",
                    serde_json::json!({
                        "production_orders_compiled": venue::PRODUCTION_ORDERS_COMPILED,
                        "wal_seq": pipe.wal.seq(),
                        "repaired_tail_bytes": pipe.recovery.repaired_tail_bytes,
                        "wal_quarantine": wal_recovery,
                    }),
                    &policy_hash,
                    &config_hash,
                    "nba-001",
                )
            );
        }
        // Heartbeat proven by a complete tick: only now tell the watchdog we are alive.
        sd_notify("WATCHDOG=1");
        if std::env::var("MOMENTO_NBA_V1_ONCE").ok().as_deref() == Some("1") {
            return Ok(());
        }
        // Pace to the cycle target (entry-window games ~1 s, open risk ~0.5 s, idle = tick), after
        // any 429 backoff. Whatever the cycle already spent counts towards the target.
        // While the stream is the authority the housekeeping cycle only needs to run often enough to
        // collect worker results and fallback reads: 250 ms. Book events never wait for it.
        let target = if ws_authoritative {
            Duration::from_millis(250)
        } else {
            fastpoll::cycle_target(book.urgent_mode, book.fast_mode, tick)
        };
        let spent = cycle_started.elapsed();
        let pause = target.saturating_sub(spent).max(Duration::from_millis(50));
        let deadline = Instant::now() + pause.max(Duration::from_millis(backoff_ms));
        // Wait for the next WebSocket message instead of sleeping: an event is handled the moment
        // it arrives, and the loop falls through to housekeeping only when the deadline passes.
        loop {
            ws_refresh!();
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                break;
            }
            match ws_rx.recv_timeout(left.min(Duration::from_millis(50))) {
                Ok(msg) => {
                    ws_handle!(msg);
                    for msg in ws_rx.try_iter().take(5_000) {
                        ws_handle!(msg);
                    }
                }
                Err(std::sync::mpsc::RecvTimeoutError::Timeout) => {}
                Err(std::sync::mpsc::RecvTimeoutError::Disconnected) => {
                    std::thread::sleep(left);
                    break;
                }
            }
            if ws_break {
                ws_break = false;
                break;
            }
        }
    }
}

/// What the model made of the latest evidence for one game, in one row.
fn tape_model_row(
    engine: &Engine,
    id: &str,
    short: &str,
    after: &str,
    new_actions: &[(i64, momento_strategy_nba::live_v1::Action)],
) -> serde_json::Value {
    let now = crate::engine::now_ms();
    let Some(g) = engine.games.get(id) else {
        return serde_json::json!({"t": now, "src": "MODEL", "game": short, "ok": false, "detail": "game not in engine"});
    };
    let q = |q: &Option<momento_strategy_nba::live_v1::Quote>| match q {
        Some(q) => format!("{}/{}", q.bid, q.ask),
        None => "—".into(),
    };
    let sports = g
        .sports
        .as_ref()
        .map(|s| {
            format!(
                "{} Q{} {}s {:?}",
                s.status, s.period, s.clock_seconds, s.scores
            )
        })
        .unwrap_or_else(|| "no sports state".into());
    let first79 = if let Some(f) = &g.first_touch {
        format!(
            "TOUCH mid2={} {}",
            f.quote.mid2(),
            f.reason.clone().unwrap_or_default()
        )
    } else if g.history_complete {
        match &g.blocker {
            Some(b) => format!("WAIT {b}"),
            None => "WATCHING".into(),
        }
    } else {
        "HISTORY_UNCERTAIN".into()
    };
    let acts: Vec<String> = new_actions
        .iter()
        .map(|(_, a)| format!("{a:?}").chars().take(140).collect::<String>())
        .collect();
    serde_json::json!({
        "t": now, "src": "MODEL", "game": short, "ok": true, "after": after,
        "detail": format!("{first79} | A {} B {} | {sports} | trade={}", q(&g.quotes[0]), q(&g.quotes[1]), g.trade.is_some()),
        "actions": acts,
    })
}

/// `momento-nba-001 v1-account-limits`: print the account's API tier and endpoint costs (GET only).
pub fn print_account_limits() -> Result<(), (i32, String)> {
    let secret = std::env::var("MOMENTO_KALSHI_SECRET_FILE")
        .map(std::path::PathBuf::from)
        .ok();
    let mut recon = Reconciler::from_secret_file(secret.as_deref());
    let (limits, costs) = recon.account_limits().map_err(|e| (78, e))?;
    println!(
        "{}",
        serde_json::json!({"limits": limits, "endpoint_costs": costs})
    );
    Ok(())
}

/// What the background discovery / fee-schedule worker hands back.
struct DiscOut {
    public: Public,
    discovered: serde_json::Value,
    staged: VecDeque<Input>,
    fee_read: Option<Result<crate::public::SeriesInfo, String>>,
}

/// Last WebSocket book per market, as the supervisor sees it.
#[derive(Clone, Debug)]
pub(crate) struct WsBookState {
    pub(crate) bid_cc: Option<i64>,
    pub(crate) ask_cc: Option<i64>,
    pub(crate) synced: bool,
    /// This game's stream book was judged untrustworthy (persistent in-game convergence mismatch).
    /// Latched: set only by the convergence monitor, never cleared by a later update.
    pub(crate) degraded: bool,
}

/// Record a stream book update. A game the convergence monitor degraded stays degraded: a later
/// update (or a later agreement) never puts it back under stream authority.
pub(crate) fn upsert_ws_book(
    books: &mut BTreeMap<String, WsBookState>,
    ticker: &str,
    bid_cc: Option<i64>,
    ask_cc: Option<i64>,
    synced: bool,
) {
    let degraded = books.get(ticker).is_some_and(|b| b.degraded);
    books.insert(
        ticker.to_string(),
        WsBookState {
            bid_cc,
            ask_cc,
            synced,
            degraded,
        },
    );
}

/// The per-game feed authority name shown in the Control Room (see `convergence::game_feed_authority`).
pub(crate) fn game_authority_name(
    g: &momento_strategy_nba::live_v1::Game,
    ws_ok: bool,
) -> &'static str {
    let live = g.trade.as_ref().is_some_and(|t| !t.completed);
    let status = g.sports.as_ref().map(|s| s.status.as_str());
    let terminal =
        !live && (g.trade.as_ref().is_some_and(|t| t.completed) || status == Some("post"));
    let uncertain = !live
        && g.first_touch.is_none()
        && (g
            .blocker
            .as_deref()
            .is_some_and(|b| b.starts_with("FIRST79_HISTORY_UNCERTAIN"))
            || (status == Some("in") && !g.history_complete));
    crate::v1::convergence::game_feed_authority(terminal, live, uncertain, ws_ok).name()
}

pub(crate) use crate::v1::wsauth::cents_conservative;

/// Both of a game's books are synchronized on the stream (and the stream itself is healthy).
pub(crate) fn ws_game_ok(
    engine: &Engine,
    books: &BTreeMap<String, WsBookState>,
    event_id: &str,
    stream_healthy: bool,
) -> bool {
    stream_healthy
        && engine.games.get(event_id).is_some_and(|g| {
            g.mapping.tickers.iter().all(|t| {
                books.get(t).is_some_and(|b| {
                    b.synced && !b.degraded && b.bid_cc.is_some() && b.ask_cc.is_some()
                })
            })
        })
}

struct EspnJob {
    boards: Vec<(&'static str, String)>,
    summaries: Vec<(String, Mapping)>,
}

struct EspnResult {
    board: BTreeMap<String, serde_json::Value>,
    board_ms: u64,
    board_failed: bool,
    board_requests: u64,
    summaries: Vec<(String, Result<serde_json::Value, String>, u64)>,
}

/// ESPN reads run here, never on the thread that decides: a slow HTTP call cannot delay a book event.
fn espn_worker(rx: std::sync::mpsc::Receiver<EspnJob>, tx: std::sync::mpsc::Sender<EspnResult>) {
    for job in rx {
        let mut units = vec![(); ESPN_WORKERS];
        let started = Instant::now();
        let results = fastpoll::run_parallel(&mut units, &job.boards, |_, (sp, d)| {
            espn::fetch_scoreboard(sp, d)
        });
        let board_ms = started.elapsed().as_millis() as u64;
        let mut board = BTreeMap::new();
        let mut board_failed = false;
        for r in results {
            match r {
                Ok(raw) => board.extend(fastpoll::scoreboard_index(&raw)),
                Err(_) => board_failed = true,
            }
        }
        let mut units = vec![(); ESPN_WORKERS];
        let summaries = fastpoll::run_parallel(&mut units, &job.summaries, |_, (id, m)| {
            let t = Instant::now();
            (id.clone(), espn::fetch(m), t.elapsed().as_millis() as u64)
        });
        let _ = tx.send(EspnResult {
            board,
            board_ms,
            board_failed,
            board_requests: job.boards.len() as u64,
            summaries,
        });
    }
}

fn run_mode(a: &authz::Authorization) -> &'static str {
    if a.entries_armed {
        "FIRST78_LIVE_V1_ARMED"
    } else if a.live_boundary_allowed {
        "FIRST78_LIVE_V1_AUTHORIZED_DISARMED"
    } else if a.production_capable_build {
        "FIRST78_LIVE_V1_PRODUCTION_CAPABLE_SHADOW"
    } else {
        "FIRST78_LIVE_V1_SHADOW"
    }
}

#[allow(clippy::too_many_arguments)]
fn authz_inputs(
    engine: &Engine,
    contract_path: &Path,
    policy_hash: &str,
    config_hash: &str,
    binary_sha256: &str,
    now_ms: i64,
    storage_faults: Vec<String>,
    wal_healthy: bool,
    feeds_ok: bool,
) -> authz::Inputs {
    let bytes = std::fs::read(contract_path).unwrap_or_default();
    let contract: serde_json::Value = serde_json::from_slice(&bytes).unwrap_or_default();
    let owner_blanks: Vec<String> = match contract
        .get("unresolved_owner_input")
        .and_then(|u| u.as_object())
    {
        Some(o) => o.keys().cloned().collect(),
        None => vec!["CONTRACT_UNREADABLE".into()],
    };
    let auth_path = std::env::var("MOMENTO_NBA_AUTHORIZATION")
        .unwrap_or_else(|_| authz::DEFAULT_PATH.to_string());
    let unknown_orders = engine
        .games
        .values()
        .filter_map(|g| g.trade.as_ref())
        .flat_map(|t| t.book.orders.iter())
        .filter(|o| matches!(o.status, momento_strategy_nba::OrderStatus::Unknown { .. }))
        .count();
    authz::Inputs {
        now_ms,
        production_capable_build: venue::PRODUCTION_ORDERS_COMPILED,
        binary_sha256: binary_sha256.to_string(),
        policy_hash: policy_hash.to_string(),
        config_hash: config_hash.to_string(),
        contract_sha256: hex(&bytes),
        contract,
        file: authz::read_file(Path::new(&auth_path)),
        kill_switch: Path::new(authz::KILL_SWITCH_PATH).exists(),
        owner_blanks,
        account_clean: engine.account_clean,
        recon_age_ms: engine.account_observed_ms.map(|t| now_ms - t),
        recon_ok: engine.account_clean,
        foreign_account_state: Vec::new(),
        feeds_ok,
        feeds_detail: if feeds_ok {
            "open-trade feeds fresh; failing feeds <= 25%".into()
        } else {
            "feed errors on an open trade or >25% of feeds".into()
        },
        wal_healthy,
        storage_faults,
        unknown_orders,
        blocking_incidents: engine.authority.incidents.keys().cloned().collect(),
        emergency_ladder: (
            engine.policy.emergency_start_cents,
            engine.policy.emergency_floor_cents,
        ),
        fee_version: engine.policy.fee_version.clone(),
    }
}

/// Anything on the account this engine does not know about: positions in markets it never traded,
/// or more resting orders than it has live. Either means another writer (or an unexplained state).
fn foreign_state(engine: &Engine, positions: &[(String, i64)], resting: usize) -> Vec<String> {
    let mut known: std::collections::BTreeSet<&str> = std::collections::BTreeSet::new();
    let mut engine_resting = 0usize;
    for t in engine.games.values().filter_map(|g| g.trade.as_ref()) {
        known.insert(t.book.original.as_str());
        known.insert(t.book.opponent.as_str());
        engine_resting += t
            .book
            .orders
            .iter()
            .filter(|o| !o.is_settled() && o.status != momento_strategy_nba::OrderStatus::Staged)
            .count();
    }
    let mut out: Vec<String> = positions
        .iter()
        .filter(|(t, q)| *q != 0 && !known.contains(t.as_str()))
        .map(|(t, q)| format!("position {t} x{q} not opened by this engine"))
        .collect();
    if resting > engine_resting {
        out.push(format!(
            "{resting} resting orders on account, engine has {engine_resting}"
        ));
    }
    out
}

/// Feed a Gap if the log replayed anything. A first-ever start has no history to protect.
fn mark_restart_gap(pipe: &mut Pipeline<VenueSwitch>, now_ms: i64) -> Result<bool, String> {
    if pipe.wal.seq() == 0 {
        return Ok(false);
    }
    // `at` must not precede the last committed event.
    let at = crate::engine::now_ms().max(now_ms);
    pipe.feed(
        at,
        Input::Gap {
            reason: "SUPERVISOR_RESTART".into(),
        },
        Instant::now(),
    )?;
    Ok(true)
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
) -> Result<(Pipeline<VenueSwitch>, Option<String>), String> {
    let wal_path = state_dir.join("replay.jsonl");
    let genesis_path = state_dir.join("wal_genesis.json");
    let make_engine = |regenerate: bool| -> Result<Engine, String> {
        let mut e = Engine::new(policy.clone(), 0)?;
        // A migrated generation always starts from its own genesis (the imported economic state);
        // it is never regenerated from sizing_epochs.json, which could not carry the rest.
        if let Some(g) = crate::v1::migration::load_genesis(&genesis_path)?
            && g.migration.is_some()
        {
            crate::v1::migration::apply(&g, &mut e);
            return Ok(e);
        }
        if regenerate {
            restore_epochs(&mut e, state_dir);
            let v = serde_json::to_value(&e.epochs).map_err(|x| x.to_string())?;
            write_json_atomic(&genesis_path, &v)?;
        } else if let Ok(bytes) = std::fs::read(&genesis_path)
            && let Ok(Some(ep)) = serde_json::from_slice::<Option<SizingEpochs>>(&bytes)
            && ep.validate().is_ok()
        {
            e.epochs = Some(ep);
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
            VenueSwitch::open(state_dir, None),
            !venue::PRODUCTION_ORDERS_COMPILED,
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
fn service_order(engine: &Engine, cursor: usize, cap: usize) -> Vec<(String, bool)> {
    let (mut hot, mut cold): (Vec<String>, Vec<String>) = (Vec::new(), Vec::new());
    for (id, g) in &engine.games {
        let live = g.sports.as_ref().is_some_and(|s| s.status == "in")
            || g.trade.as_ref().is_some_and(|t| !t.completed);
        if live {
            hot.push(id.clone());
        } else {
            cold.push(id.clone());
        }
    }
    if !cold.is_empty() {
        let n = cold.len();
        cold.rotate_left(cursor % n);
    }
    let mut out: Vec<(String, bool)> = hot.into_iter().map(|i| (i, true)).collect();
    out.extend(cold.into_iter().map(|i| (i, false)));
    out.truncate(cap.max(1));
    out
}

#[derive(Default, Clone)]
struct GamePoll {
    last_ok_ms: Option<i64>,
    last_err: Option<String>,
    polls: u64,
    errors: u64,
}

/// Per-game service bookkeeping: proves rotation reaches every game and makes failures visible.
#[derive(Default)]
struct PollBook {
    espn: BTreeMap<String, GamePoll>,
    quotes: BTreeMap<String, GamePoll>,
    /// Sanitized ESPN status block per game (no PII), for phase-transition evidence.
    raw: BTreeMap<String, serde_json::Value>,
    espn_this_cycle: Vec<String>,
    quotes_this_cycle: Vec<String>,
    /// Exchange market status per ticker (`active`, `closed`, `finalized`, ...).
    market_status: BTreeMap<String, String>,
    cycle_ms: VecDeque<u64>,
    /// Time-ordered record of every poll and what the model made of it (newest last, bounded).
    tape: VecDeque<serde_json::Value>,
    tape_seq: u64,
    urgent_mode: bool,
    fast_mode: bool,
    tier_counts: BTreeMap<&'static str, usize>,
    touch_decision_ms: VecDeque<i64>,
    last_board_ms: i64,
    last_board_ok: bool,
    board_requests: u64,
    board_errors: u64,
    /// Where the cold rotation resumes. Advances by what was actually served, so a time-budget
    /// cut can never leave the same games at the back of the line forever.
    cursor: usize,
}

const TAPE_CAP: usize = 900;

impl PollBook {
    fn tape_push(&mut self, mut row: serde_json::Value) {
        self.tape_seq += 1;
        row["seq"] = serde_json::json!(self.tape_seq);
        self.tape.push_back(row);
        while self.tape.len() > TAPE_CAP {
            self.tape.pop_front();
        }
    }

    fn note(map: &mut BTreeMap<String, GamePoll>, id: &str, ok: Result<(), String>) {
        let g = map.entry(id.to_string()).or_default();
        g.polls += 1;
        match ok {
            Ok(()) => {
                g.last_ok_ms = Some(crate::engine::now_ms());
                g.last_err = None;
            }
            Err(e) => {
                g.errors += 1;
                g.last_err = Some(e.chars().take(120).collect());
            }
        }
    }
}

#[derive(Default)]
struct EspnStats {
    polled: u32,
    applied: u32,
    errors: u32,
    skipped_empty: u32,
    season: Vec<serde_json::Value>,
}

impl EspnStats {
    fn to_json(&self, book: &PollBook) -> serde_json::Value {
        serde_json::json!({
            "authority": "ESPN_SPORTS_CLOCK",
            "exchange_authority": "KALSHI",
            "name_join": "REFUSED",
            "polled": self.polled,
            "applied": self.applied,
            "errors": self.errors,
            "games_this_cycle": book.espn_this_cycle,
            "skipped_empty_espn_id": self.skipped_empty,
            "season_observation": self.season,
            "calendar_switch": "REFUSED",
            "note": "PRESEASON and REGULAR use the same Q3 window. October 20 is not a rule change.",
        })
    }
}

/// Apply one ESPN document (summary, or a scoreboard event in summary shape) for one game.
fn espn_apply(
    raw: &serde_json::Value,
    m: &Mapping,
    id: &str,
    rx: i64,
    book: &mut PollBook,
    st: &mut EspnStats,
) -> Option<Input> {
    st.polled += 1;
    if let Some(label) = espn::season_type(raw) {
        st.season.push(serde_json::json!({
            "event_id": m.event_id,
            "espn_event_id": m.espn_event_id,
            "season_type": label,
        }));
    }
    book.raw.insert(
        id.to_string(),
        serde_json::json!({
            "status": raw.pointer("/header/competitions/0/status"),
            "competitors": raw.pointer("/header/competitions/0/competitors").map(|c| {
                c.as_array().map(|a| a.iter().map(|t| serde_json::json!({
                    "id": t.pointer("/team/id"),
                    "homeAway": t.get("homeAway"),
                    "score": t.get("score"),
                })).collect::<Vec<_>>())
            }),
            "date": raw.pointer("/header/competitions/0/date"),
            "received_ms": rx,
        }),
    );
    match espn::parse_summary(raw, m, rx) {
        Ok(state) => {
            st.applied += 1;
            PollBook::note(&mut book.espn, id, Ok(()));
            Some(Input::Sports { state })
        }
        Err(e) => {
            st.errors += 1;
            PollBook::note(&mut book.espn, id, Err(e));
            None
        }
    }
}

/// Unchanged books are not re-committed to the log every cycle: a quote is fed when it changed,
/// or when the last one fed is old enough that the model's freshness bounds need a refresh. Open
/// risk always feeds.
fn coalesced(
    input: &Input,
    tier: Tier,
    now_ms: i64,
    quotes: &mut BTreeMap<(String, usize), (u16, u16, i64)>,
    status: &mut BTreeMap<(String, usize), (bool, i64)>,
) -> bool {
    if tier == Tier::Exposure {
        return false;
    }
    match input {
        Input::Quote { event_id, quote } => {
            let key = (event_id.clone(), quote.side);
            if let Some((b, a, at)) = quotes.get(&key)
                && *b == quote.bid
                && *a == quote.ask
                && now_ms - *at < 1_500
            {
                return true;
            }
            quotes.insert(key, (quote.bid, quote.ask, now_ms));
            false
        }
        Input::MarketStatus {
            event_id,
            side,
            active,
            ..
        } => {
            let key = (event_id.clone(), *side);
            if let Some((was, at)) = status.get(&key)
                && was == active
                && now_ms - *at < 10_000
            {
                return true;
            }
            status.insert(key, (*active, now_ms));
            false
        }
        _ => false,
    }
}

/// Both sides' books for one game from an already fetched event, stamped with receipt time.
fn quotes_inputs(
    ev: Result<crate::public::EventView, String>,
    m: &Mapping,
    id: &str,
    book: &mut PollBook,
    read_started_ms: i64,
) -> Vec<Input> {
    let ev = match ev {
        Ok(ev) => {
            PollBook::note(&mut book.quotes, id, Ok(()));
            ev
        }
        Err(e) => {
            PollBook::note(&mut book.quotes, id, Err(e));
            return Vec::new();
        }
    };
    let rx = read_started_ms;
    let mut out = Vec::new();
    for (side, ticker) in m.tickers.iter().enumerate() {
        if let Some(status) = ev
            .markets
            .iter()
            .find(|x| x.desc.ticker == *ticker)
            .and_then(|x| x.desc.status.clone())
        {
            out.push(Input::MarketStatus {
                event_id: m.event_id.clone(),
                side,
                active: status == "active",
                receive_ms: rx,
            });
            book.market_status.insert(ticker.clone(), status);
        }
    }
    for (side, ticker) in m.tickers.iter().enumerate() {
        let Some(mk) = ev.markets.iter().find(|x| x.desc.ticker == *ticker) else {
            continue;
        };
        let (Some(bid), Some(ask)) = (mk.yes_bid_cents, mk.yes_ask_cents) else {
            continue;
        };
        out.push(Input::Quote {
            event_id: m.event_id.clone(),
            quote: Quote {
                side,
                bid,
                ask,
                receive_ms: rx,
                exchange_ms: None,
            },
        });
    }
    out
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
    // Without the team catalog nothing can be validated, so nothing is trusted.
    let Ok(cat) = TeamCatalog::load() else {
        return Vec::new();
    };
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
                .filter(|m| mapping::is_oriented(m, &cat))
                .collect();
        }
    }
    Vec::new()
}

#[allow(clippy::too_many_arguments)]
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
            if let Ok(raw) = fetched
                && let Ok(board) = mapping::parse_scoreboard(&raw)
            {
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
        let Some(map) = mappings.iter().chain(store.iter()).find(|m| {
            m.event_id == pair.event_ticker
                && m.status == MappingStatus::Verified
                && catalog.as_ref().is_some_and(|c| mapping::is_oriented(m, c))
        }) else {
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
pub fn test_policy() -> Policy {
    tests::policy()
}

#[cfg(test)]
mod tests {
    use super::*;
    use momento_strategy_nba::live_v1::SportsState;
    use momento_strategy_nba::{BalancePrecision, FeeModel, FeeType};

    pub(super) fn policy() -> Policy {
        Policy {
            quote_max_age_ms: 5000,
            sports_max_age_ms: 5000,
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
            emergency_start_cents: Some(25),
            emergency_floor_cents: Some(1),
            fee_model: FeeModel::new(
                FeeType::QuadraticWithMakerFees,
                1000,
                BalancePrecision::Cent,
            ),
            fee_version: "TEST_ONLY".into(),
            loss: Default::default(),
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
        let mut cursor = 0usize;
        for _ in 0..4 {
            let order = service_order(&e, cursor, 8);
            assert!(order.len() <= 8);
            assert_eq!(
                order[0],
                ("g13".to_string(), true),
                "live game first every cycle"
            );
            cursor += order.iter().filter(|(_, hot)| !hot).count();
            seen.extend(order.into_iter().map(|(i, _)| i));
        }
        assert_eq!(
            seen.len(),
            16,
            "every game serviced within a few cycles: {seen:?}"
        );
    }

    /// The failure that shipped in the first fix: the cap exceeds the game count but a time budget
    /// stops each cycle early. The cursor must follow what was served, not the cycle number.
    #[test]
    fn a_time_budget_cut_still_rotates_every_game_into_service() {
        let e = engine_with(24, &[]);
        let mut served = std::collections::BTreeSet::new();
        let mut cursor = 0usize;
        for _ in 0..4 {
            let order = service_order(&e, cursor, 24);
            let cut = &order[..10]; // only 10 fit in the time budget this cycle
            cursor += cut.iter().filter(|(_, hot)| !hot).count();
            served.extend(cut.iter().map(|(i, _)| i.clone()));
        }
        assert_eq!(served.len(), 24, "no game starved: {}", served.len());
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
    fn unchanged_books_are_coalesced_but_open_risk_always_feeds() {
        use momento_strategy_nba::live_v1::Quote;
        let q = |bid, ask, rx| Input::Quote {
            event_id: "g".into(),
            quote: Quote {
                side: 0,
                bid,
                ask,
                receive_ms: rx,
                exchange_ms: None,
            },
        };
        let mut quotes = BTreeMap::new();
        let mut status = BTreeMap::new();
        assert!(!coalesced(
            &q(70, 72, 1),
            Tier::WindowLive,
            1_000,
            &mut quotes,
            &mut status
        ));
        assert!(
            coalesced(
                &q(70, 72, 2),
                Tier::WindowLive,
                1_200,
                &mut quotes,
                &mut status
            ),
            "same book soon after"
        );
        assert!(
            !coalesced(
                &q(71, 72, 3),
                Tier::WindowLive,
                1_300,
                &mut quotes,
                &mut status
            ),
            "a change always feeds"
        );
        assert!(
            !coalesced(
                &q(71, 72, 4),
                Tier::WindowLive,
                3_000,
                &mut quotes,
                &mut status
            ),
            "a refresh is due"
        );
        assert!(
            !coalesced(
                &q(71, 72, 5),
                Tier::Exposure,
                3_100,
                &mut quotes,
                &mut status
            ),
            "open risk is never coalesced"
        );
    }

    /// A production-capable build refuses to start on an untrusted log rather than start fresh.
    #[cfg(not(feature = "production-orders"))]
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

    #[test]
    fn a_restart_makes_replayed_history_uncertain_but_a_first_start_does_not() {
        let dir = tmp("restartgap");
        let (mut p, _) = open_pipeline(&dir, &policy(), "cfg", 10).unwrap();
        assert!(
            !mark_restart_gap(&mut p, 11).unwrap(),
            "first start: nothing to protect"
        );
        p.feed(12, Input::Tick, Instant::now()).unwrap();
        drop(p);
        let (mut p, _) = open_pipeline(&dir, &policy(), "cfg", 20).unwrap();
        assert!(mark_restart_gap(&mut p, 21).unwrap());
        drop(p);
        // the gap itself is durable: a second restart replays it without complaint
        let (p, q) = open_pipeline(&dir, &policy(), "cfg", 30).unwrap();
        assert!(q.is_none());
        assert!(
            !p.engine().account_clean,
            "account must be re-reconciled after a restart"
        );
        std::fs::remove_dir_all(&dir).ok();
    }
}
