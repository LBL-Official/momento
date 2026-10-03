//! Supervised FIRST78 Live V1 loop. Production orders stay compiled out.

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
use crate::v1::alerts::{Alert, AlertOutbox, JournalSink};
use crate::v1::authz;
use crate::v1::discovery::pair_from_event;
use crate::v1::espn;
use crate::v1::evidence;
use crate::v1::ingest::{Caps, Class, IngestQueue, TelemetryQueue};
use crate::v1::mapping::{self, MappingStatus, PersistedMapping, TeamCatalog};
use crate::v1::pipeline::Pipeline;
use crate::v1::settlement::{self, Verdict};
use crate::v1::venue_switch::VenueSwitch;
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
    let mut last_recon_positions: Vec<(String, i64)> = Vec::new();
    let mut last_recon_resting: usize = 0;
    let mut auth: authz::Authorization;
    let mut last_discovery = serde_json::json!({"state": "UNAVAILABLE"});
    let mut completed_fp = settlement::completed_fingerprints(state_dir);
    let mut settlement_status =
        serde_json::json!({"state": "UNAVAILABLE", "note": "no clean reconciliation yet"});
    let mut evidence_error: Option<String> = None;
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
            persist_epochs(pipe.engine(), state_dir)?;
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
            // A real boundary is built only from a permit, and only when it is needed: for a new
            // armed entry, or to keep managing trades that already went live.
            if !pipe.venue.live_ready()
                && (auth.entries_armed
                    || (auth.live_boundary_allowed && pipe.venue.has_live_trades()))
            {
                if let Ok(permit) = authz::issue_permit(&inp, auth.entries_armed) {
                    pipe.venue.connect_live(permit);
                }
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
        if ticks == 1 || ticks % 4 == 0 {
            recon.settlement_min_ts = Some(now / 1000 - 7 * 86_400);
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
                                    {
                                        if let Some(fp) = reconciliation_id.rsplit(':').next() {
                                            completed_fp.insert(event_id, fp.to_string());
                                        }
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
                if let Some(snap) = report.snapshot.as_ref() {
                    if let Ok(eq) = snap.equity() {
                        if let Some(r) = settlement::resize_due(
                            pipe.engine(),
                            now,
                            u64::try_from(eq / 100).unwrap_or(0),
                            &snap.id,
                            snap.observed_ms,
                            report.ok,
                        ) {
                            staged.push_back(r);
                        }
                    }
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
        // Per game: books, then ESPN, each applied the moment it arrives. Nothing waits in a
        // batch long enough to look stale to the engine, and a pregame state always sees books
        // that are milliseconds old.
        book.espn_this_cycle.clear();
        book.quotes_this_cycle.clear();
        let mut espn_stats = EspnStats::default();
        let poll_started = Instant::now();
        let cycle_started = Instant::now();
        let urgent = urgent_games(pipe.engine());
        book.urgent_mode = !urgent.is_empty();
        public.call_delay = if book.urgent_mode {
            Duration::from_millis(60)
        } else {
            Duration::from_millis(150)
        };
        let mut order = service_order(pipe.engine(), book.cursor, ESPN_PER_TICK);
        if book.urgent_mode {
            // Unfilled pregame games re-establish history later; open risk cannot wait for them.
            order.retain(|(_, hot)| *hot);
        }
        let mut cold_served = 0usize;
        for (id, hot) in order {
            if poll_started.elapsed() > ESPN_TICK_BUDGET {
                break;
            }
            if !hot {
                cold_served += 1;
            }
            let Some(m) = pipe.engine().games.get(&id).map(|g| g.mapping.clone()) else {
                continue;
            };
            book.quotes_this_cycle.push(id.clone());
            let k_started = Instant::now();
            let k_inputs = quotes_fetch_one(&mut public, &m, &id, &mut book);
            let k_ms = k_started.elapsed().as_millis() as u64;
            let k_err = book.quotes.get(&id).and_then(|g| g.last_err.clone());
            let k_n = k_inputs.len();
            for input in k_inputs {
                queue
                    .push(input, Instant::now())
                    .map_err(|e| format!("INGEST_CRITICAL_OVERFLOW:{e:?}"))?;
            }
            let acts_before = pipe.action_log.len();
            drain!();
            let short = id.replace("KXNBAGAME-", "");
            book.tape_push(serde_json::json!({
                "t": crate::engine::now_ms(), "src": "KALSHI", "game": short, "ok": k_err.is_none(),
                "ms": k_ms, "detail": k_err.unwrap_or_else(|| format!("{k_n} book/status inputs applied")),
            }));
            book.tape_push(tape_model_row(pipe.engine(), &id, &short, "after_quotes", &pipe.action_log[acts_before.min(pipe.action_log.len())..]));
            // Real exit depth for any game with unpaired exposure (prices the direct-exit side of
            // the hedge ceiling from executable bids, not from the top of book alone).
            let depth_target = pipe.engine().games.get(&id).and_then(|g| {
                g.trade
                    .as_ref()
                    .filter(|t| !t.completed && t.book.exposure().unhedged_original > 0)
                    .map(|t| (t.selected, m.tickers[t.selected].clone()))
            });
            if let Some((side, ticker)) = depth_target {
                if let Ok(bids) = public.orderbook_bids(&ticker, crate::engine::now_ms()) {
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
            if m.espn_event_id.is_empty() {
                espn_stats.skipped_empty += 1;
                continue;
            }
            book.espn_this_cycle.push(id.clone());
            let e_started = Instant::now();
            let e_input = espn_fetch_one(&m, &id, &mut book, &mut espn_stats);
            let e_ms = e_started.elapsed().as_millis() as u64;
            let e_err = book.espn.get(&id).and_then(|g| g.last_err.clone());
            let e_applied = e_input.is_some();
            if let Some(input) = e_input {
                queue
                    .push(input, Instant::now())
                    .map_err(|e| format!("INGEST_CRITICAL_OVERFLOW:{e:?}"))?;
            }
            let acts_before = pipe.action_log.len();
            drain!();
            let short = id.replace("KXNBAGAME-", "");
            book.tape_push(serde_json::json!({
                "t": crate::engine::now_ms(), "src": "ESPN", "game": short, "ok": e_err.is_none(),
                "ms": e_ms, "detail": e_err.unwrap_or_else(|| if e_applied { "state applied".into() } else { "no state".into() }),
            }));
            book.tape_push(tape_model_row(pipe.engine(), &id, &short, "after_espn", &pipe.action_log[acts_before.min(pipe.action_log.len())..]));
        }
        book.cursor = book.cursor.wrapping_add(cold_served);
        book.cycle_ms
            .push_back(cycle_started.elapsed().as_millis() as u64);
        if book.cycle_ms.len() > 50 {
            book.cycle_ms.pop_front();
        }
        degrade!(
            faults,
            "poll_tape",
            write_json_atomic(
                &state_dir.join("poll_tape.json"),
                &serde_json::json!({"written_ms": crate::engine::now_ms(), "cap": TAPE_CAP, "rows": book.tape}),
            )
        );
        let espn_obs = espn_stats.to_json(&book);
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
            last_discovery = discovered.clone();
            degrade!(
                faults,
                "development_ledger",
                dev.append(
                    now,
                    "V1_DISCOVERY",
                    discovered,
                    &policy_hash,
                    &config_hash,
                    "nba-001",
                )
            );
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
        pipe.reconcile_orders(crate::engine::now_ms().max(last_at))?;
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
                && momento_strategy_nba::live_v1::window(g.mapping.sport, s);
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
                "first78": {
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
        let engine = pipe.engine();
        let t_now = crate::engine::now_ms();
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
                    "first78": {
                        "history_status": if g.history_complete { "COMPLETE" } else { "UNCERTAIN_OR_NOT_YET_ESTABLISHED" },
                        "pregame_ready": g.pregame_ready,
                        "first_touch": match &g.first_touch {
                            Some(f) => serde_json::json!({"mid2": f.quote.mid2(), "reason": f.reason}),
                            None => serde_json::json!("NONE_YET"),
                        },
                        "eligible": g.history_complete && g.first_touch.is_none()
                            && g.sports.as_ref().is_some_and(|s| momento_strategy_nba::live_v1::window(g.mapping.sport, s)),
                        "reason": g.blocker,
                    },
                    "trade": g.trade.is_some(),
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
        let reserved_cc: i64 = engine
            .games
            .values()
            .filter_map(|g| g.trade.as_ref())
            .filter(|t| !t.completed)
            .map(|t| t.budget.acquisition_budget_cents as i64 * 100)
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
        });
        let room = ControlRoom {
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
                "channel": "journald",
                "human_push_channel": "HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED",
                "alert_state_note": "P0/P1 alerts persist durably, are written to the journal and retried; no email/pager/chat connector exists",
                "delivered_now": delivered,
                "failed_now": failed,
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
            fractional_fills: "HUNDREDTHS_LEDGER",
            outbox_len: pipe.outbox.len(),
            alerts_pending: alerts.pending(),
            backpressure: queue.pressure().then(|| "INGEST_NEAR_CAPACITY".to_string()),
        };
        let room_v = serde_json::to_value(&room).map_err(|e| e.to_string())?;
        degrade!(
            faults,
            "control_room_projection",
            write_json_atomic(&state_dir.join("v1_control_room.json"), &room_v)
        );
        let contract_file_sha = hex(&std::fs::read(&cfg.contract_path).unwrap_or_default());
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
        std::thread::sleep(if book.urgent_mode {
            Duration::from_secs(1)
        } else {
            tick
        });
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
        .map(|s| format!("{} Q{} {}s {:?}", s.status, s.period, s.clock_seconds, s.scores))
        .unwrap_or_else(|| "no sports state".into());
    let first78 = if let Some(f) = &g.first_touch {
        format!("TOUCH mid2={} {}", f.quote.mid2(), f.reason.clone().unwrap_or_default())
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
        "detail": format!("{first78} | A {} B {} | {sports} | trade={}", q(&g.quotes[0]), q(&g.quotes[1]), g.trade.is_some()),
        "actions": acts,
    })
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
/// Games that need the fast loop: working orders, an unpaired position, or an entry still open.
/// A fully paired trade waiting for settlement does not (it is polled, but unhurried).
fn urgent_games(engine: &Engine) -> Vec<String> {
    engine
        .games
        .iter()
        .filter_map(|(id, g)| g.trade.as_ref().map(|t| (id, t)))
        .filter(|(_, t)| !t.completed)
        .filter(|(_, t)| {
            t.book.orders.iter().any(|o| !o.is_settled())
                || t.book.exposure().unhedged_original != 0
                || !t.entry_closed
        })
        .map(|(id, _)| id.clone())
        .collect()
}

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

/// One ESPN request for one game. Receipt time is when the response arrived. A broken game only
/// records its own failure.
fn espn_fetch_one(m: &Mapping, id: &str, book: &mut PollBook, st: &mut EspnStats) -> Option<Input> {
    match espn::fetch(m) {
        Ok(raw) => {
            let rx = crate::engine::now_ms();
            st.polled += 1;
            if let Some(label) = espn::season_type(&raw) {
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
            match espn::parse_summary(&raw, m, rx) {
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
        Err(e) => {
            st.errors += 1;
            PollBook::note(&mut book.espn, id, Err(e));
            None
        }
    }
}

/// Both sides' books for one game, stamped with their own receipt time.
fn quotes_fetch_one(
    public: &mut crate::public::Public,
    m: &Mapping,
    id: &str,
    book: &mut PollBook,
) -> Vec<Input> {
    let ev = match public.event(&m.event_id, crate::engine::now_ms()) {
        Ok(ev) => {
            PollBook::note(&mut book.quotes, id, Ok(()));
            ev
        }
        Err(e) => {
            PollBook::note(&mut book.quotes, id, Err(e.to_string()));
            return Vec::new();
        }
    };
    let rx = crate::engine::now_ms();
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
mod tests {
    use super::*;
    use momento_strategy_nba::live_v1::SportsState;
    use momento_strategy_nba::{BalancePrecision, FeeModel, FeeType};

    fn policy() -> Policy {
        Policy {
            quote_max_age_ms: 5000,
            sports_max_age_ms: 5000,
            account_max_age_ms: 120_000,
            max_quote_gap_ms: 30_000,
            max_filled_trades_per_session: 20,
            max_concurrent_positions: 8,
            session_start_hour_la: 4,
            hedge_reserve_bps: 600,
            entry_abandon_mid2: 170,
            hedge_soft_timeout_ms: 15_000,
            hedge_hard_timeout_ms: 60_000,
            hedge_ceiling_cents: 50,
            hedge_reprice_ms: 1_000,
            hedge_stale_ms: 20_000,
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
