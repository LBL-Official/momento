//! Immutable per-trade evidence package. Built from the committed WAL plus engine state, so the
//! first real trade needs no manual reconstruction. Files are created exclusively (never
//! overwritten) and carry their own SHA-256.
//!
//! Evidence classes are explicit: `SHADOW_WOULD_SUBMIT` (nothing was sent), `SIMULATED_*`, and
//! `PRODUCTION_ORDER` / `PRODUCTION_FILL` only when the mode says production.

use momento_strategy_nba::live_v1::{Action, Engine, Input};
use momento_strategy_nba::{OrderEvent, OrderRole};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::io::Write;
use std::path::Path;

use super::wal;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Kind {
    /// First entry intent exists: captures everything known at the moment of the signal.
    Signal,
    /// Trade completed (settled and reconciled).
    Final,
}

impl Kind {
    fn tag(self) -> &'static str {
        match self {
            Kind::Signal => "SIGNAL",
            Kind::Final => "FINAL",
        }
    }
}

pub struct Context<'a> {
    pub mode: &'a str,
    pub build_id: &'a str,
    pub binary_sha256: &'a str,
    pub policy_hash: &'a str,
    pub config_hash: &'a str,
    pub latency: Value,
}

fn class_of(mode: &str, ev: &OrderEvent) -> &'static str {
    let production = mode.contains("PRODUCTION");
    match ev {
        OrderEvent::Fill(_) if production => "PRODUCTION_FILL",
        OrderEvent::Fill(_) => "SIMULATED_FILL",
        OrderEvent::LocalRefusal { reason } if reason.contains("SHADOW") => "SHADOW_WOULD_SUBMIT",
        _ if production => "PRODUCTION_ORDER",
        _ => "SIMULATED_ORDER",
    }
}

/// Pure: build the package for `event_id`, or `None` if there is no trade for it yet.
pub fn build(
    dir: &Path,
    engine: &Engine,
    event_id: &str,
    kind: Kind,
    ctx: &Context,
) -> Result<Option<Value>, String> {
    let Some(game) = engine.games.get(event_id) else {
        return Ok(None);
    };
    let Some(trade) = game.trade.as_ref() else {
        return Ok(None);
    };
    if kind == Kind::Final && !trade.completed {
        return Ok(None);
    }
    // Only rows about this game, plus account snapshots and incidents. Streaming + a raw-line
    // filter keep memory flat however large the archived log is.
    let rows = wal::read_rows_matching(dir, |l| {
        l.contains(event_id)
            || l.contains("\"kind\":\"Account\"")
            || l.contains("\"kind\":\"Incident\"")
    })?;
    // Row of the first entry intent for this game.
    let signal_seq = rows.iter().find_map(|(seq, _, actions)| {
        actions.iter().find_map(|a| match a {
            Action::Submit {
                event_id: e, order, ..
            } if e == event_id && order.role == OrderRole::Entry => Some(*seq),
            _ => None,
        })
    });
    let Some(signal_seq) = signal_seq else {
        return Ok(None);
    };
    let upto = |seq: u64| seq <= signal_seq;

    let mut last_sports = None;
    let mut last_quote: [Option<Value>; 2] = [None, None];
    let mut last_account = None;
    let mut path = Vec::new();
    let mut intent = Value::Null;
    for (seq, env, actions) in rows.iter().filter(|(s, _, _)| upto(*s)) {
        match &env.input {
            Input::Sports { state } if state.event_id == event_id => {
                last_sports = Some(json!({"seq": seq, "at_ms": env.at_ms, "state": state}));
            }
            Input::Quote {
                event_id: e, quote, ..
            } if e == event_id => {
                let v = json!({"seq": seq, "at_ms": env.at_ms, "quote": quote});
                if quote.side < 2 {
                    last_quote[quote.side] = Some(v.clone());
                }
                path.push(v);
            }
            Input::Account { .. } => {
                last_account = Some(json!({"seq": seq, "at_ms": env.at_ms, "input": env.input}));
            }
            _ => {}
        }
        for a in actions {
            if let Action::Submit { event_id: e, order } = a {
                if e == event_id && *seq == signal_seq && order.role == OrderRole::Entry {
                    intent = json!({
                        "wal_seq": seq,
                        "committed_at_ms": env.at_ms,
                        "order": order,
                        "durable_before_send": true,
                    });
                }
            }
        }
    }

    // Order lifecycle, in commit order.
    let mut lifecycle = Vec::new();
    let mut incidents = Vec::new();
    let mut completion = Value::Null;
    for (seq, env, _) in &rows {
        match &env.input {
            Input::Order {
                event_id: e,
                client_order_id,
                evidence,
            } if e == event_id => {
                lifecycle.push(json!({
                    "wal_seq": seq,
                    "at_ms": env.at_ms,
                    "client_order_id": client_order_id,
                    "evidence_class": class_of(ctx.mode, evidence),
                    "evidence": evidence,
                }));
            }
            Input::Incident { incident } => {
                incidents.push(json!({"wal_seq": seq, "incident": incident}))
            }
            Input::Complete { event_id: e, .. } if e == event_id => {
                completion = json!({"wal_seq": seq, "at_ms": env.at_ms, "input": env.input});
            }
            _ => {}
        }
    }

    let orders: Vec<Value> = trade
        .book
        .orders
        .iter()
        .map(|o| {
            let fees: i64 = o.fills.iter().filter_map(|f| f.fee_centicents).sum();
            json!({
                "client_order_id": o.spec.client_order_id,
                "role": o.spec.role,
                "ticker": o.spec.ticker,
                "side": o.spec.side,
                "price_cents": o.spec.price_cents,
                "count": o.spec.count,
                "tif": o.spec.tif,
                "status": o.status,
                "venue_order_id": o.venue_order_id,
                "confirmed_filled": o.confirmed_filled(),
                "fills": o.fills,
                "fees_centicents": fees,
            })
        })
        .collect();
    let role_orders = |r: OrderRole| -> Vec<&Value> {
        orders
            .iter()
            .filter(|o| o["role"] == json!(r))
            .collect::<Vec<_>>()
    };
    let total_fees: i64 = trade
        .book
        .orders
        .iter()
        .flat_map(|o| o.fills.iter())
        .filter_map(|f| f.fee_centicents)
        .sum();
    let exposure = trade.book.exposure();

    let mut pkg = json!({
        "schema": "first78_trade_evidence_v1",
        "kind": kind.tag(),
        "mode": ctx.mode,
        "release": {
            "build_id": ctx.build_id,
            "binary_sha256": ctx.binary_sha256,
            "policy_hash": ctx.policy_hash,
            "config_hash": ctx.config_hash,
        },
        "game": {
            "kalshi_event_id": event_id,
            "mapping": game.mapping,
            "selected_ticker": game.mapping.tickers[trade.selected],
        },
        "signal": {
            "wal_seq": signal_seq,
            "espn_state_at_signal": last_sports,
            "kalshi_book_at_signal": last_quote,
            "first78": {
                "history_complete": game.history_complete,
                "first_touch": game.first_touch,
                "pre_signal_quote_path": path,
            },
        },
        "sizing": {
            "budget": trade.budget,
            "epochs": engine.epochs,
        },
        "account_snapshot_at_signal": last_account,
        "durable_intent": intent,
        "order_lifecycle": lifecycle,
        "orders": {
            "entry": role_orders(OrderRole::Entry),
            "hedge": role_orders(OrderRole::Hedge),
            "direct_exit": role_orders(OrderRole::Emergency),
        },
        "position": {
            "original_long": exposure.original_long,
            "opponent_long": exposure.opponent_long,
            "paired": exposure.hedged_pairs,
            "residual_original": exposure.unhedged_original,
        },
        "fees_centicents": total_fees,
        "exit": { "kind": trade.exit_kind, "direct_exit_attempts": trade.direct_exit_attempts },
        "settlement_and_final_reconciliation": completion,
        "realized_pnl_centicents": trade.net_pnl_centicents,
        "realized_cents_per_contract": trade.net_pnl_centicents.and_then(|p| {
            (trade.initial_contracts > 0).then(|| p as f64 / 100.0 / f64::from(trade.initial_contracts))
        }),
        "latency": ctx.latency,
        "incidents": {
            "wal": incidents,
            "active": engine.authority.incidents,
        },
    });
    let canonical = serde_json::to_vec(&pkg).map_err(|e| e.to_string())?;
    let digest: String = Sha256::digest(&canonical)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    pkg["package_sha256_of_body"] = json!(digest);
    Ok(Some(pkg))
}

fn package_path(state_dir: &Path, event_id: &str, kind: Kind) -> std::path::PathBuf {
    let safe: String = event_id
        .chars()
        .map(|c| if c.is_ascii_alphanumeric() { c } else { '_' })
        .collect();
    state_dir
        .join("evidence")
        .join(format!("{safe}.{}.json", kind.tag()))
}

/// Write exclusively; an existing package is never replaced. Returns the path if newly written.
pub fn write_once(
    state_dir: &Path,
    event_id: &str,
    kind: Kind,
    pkg: &Value,
) -> Result<Option<std::path::PathBuf>, String> {
    std::fs::create_dir_all(state_dir.join("evidence")).map_err(|e| e.to_string())?;
    let path = package_path(state_dir, event_id, kind);
    let mut f = match std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(&path)
    {
        Ok(f) => f,
        Err(e) if e.kind() == std::io::ErrorKind::AlreadyExists => return Ok(None),
        Err(e) => return Err(e.to_string()),
    };
    f.write_all(&serde_json::to_vec_pretty(pkg).map_err(|e| e.to_string())?)
        .and_then(|_| f.sync_all())
        .map_err(|e| e.to_string())?;
    Ok(Some(path))
}

/// Write any package that is due and not yet on disk. Returns the files created.
pub fn write_due(
    state_dir: &Path,
    engine: &Engine,
    ctx: &Context,
) -> Result<Vec<std::path::PathBuf>, String> {
    let mut written = Vec::new();
    for event_id in engine.games.keys() {
        for kind in [Kind::Signal, Kind::Final] {
            if package_path(state_dir, event_id, kind).exists() {
                continue; // immutable and already written: do not rebuild every tick
            }
            if let Some(pkg) = build(state_dir, engine, event_id, kind, ctx)? {
                if let Some(p) = write_once(state_dir, event_id, kind, &pkg)? {
                    written.push(p);
                }
            }
        }
    }
    Ok(written)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::v1::pipeline::{Boundary, Pipeline, VenueBoundary, VenueOrderView};
    use momento_strategy_nba::live_v1::{Mapping, Policy, Quote, Sport, SportsState};
    use momento_strategy_nba::{BalancePrecision, FeeModel, FeeType, Fill, OrderSpec};
    use std::time::Instant;

    struct Rests;
    impl VenueBoundary for Rests {
        fn submit(&mut self, s: &OrderSpec) -> Boundary {
            Boundary::Events(vec![OrderEvent::Acked {
                venue_order_id: format!("v-{}", s.client_order_id),
                fill_count: 0,
                remaining_count: s.count,
            }])
        }
        fn cancel(&mut self, _: &str, _: &str) -> Boundary {
            Boundary::Events(vec![OrderEvent::CancelNotFound])
        }
        fn lookup(&mut self, _: &str, _: &str) -> Result<Option<VenueOrderView>, String> {
            Ok(None)
        }
    }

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
            loss: Default::default(),
        }
    }

    #[test]
    fn signal_and_final_packages_capture_the_whole_trade_and_are_immutable() {
        let dir = std::env::temp_dir().join(format!("nba001-evidence-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let mut p = Pipeline::open(
            &dir,
            Engine::new(policy(), 0).unwrap(),
            "cfg",
            Rests,
            false,
            256,
            1,
        )
        .unwrap();
        let mut at = 1000i64;
        let mut feed = |p: &mut Pipeline<Rests>, i: Input| {
            at += 1;
            p.feed(at, i, Instant::now()).unwrap();
        };
        let mapping = Mapping {
            event_id: "KXNBAGAME-26OCT03MIATOR".into(),
            sport: Sport::NBA,
            tickers: ["A".into(), "B".into()],
            espn_event_id: "401902644".into(),
            espn_team_ids: ["14".into(), "28".into()],
            season: "2026-27".into(),
            membership_evidence: None,
            both_p5: false,
            complement_evidence: "fixture".into(),
        };
        let g = "KXNBAGAME-26OCT03MIATOR";
        let q = |side: usize, bid: u16, ask: u16, t: i64| Input::Quote {
            event_id: g.into(),
            quote: Quote {
                side,
                bid,
                ask,
                receive_ms: t,
                exchange_ms: Some(t),
            },
        };
        let s = |st: &str, per: u8, clock: u16, t: i64| Input::Sports {
            state: SportsState {
                event_id: g.into(),
                status: st.into(),
                period: per,
                clock_seconds: clock,
                scores: [0, 0],
                received_ms: t,
                provider_ms: None,
            },
        };
        feed(
            &mut p,
            Input::Account {
                clean: true,
                cash_centicents: 20_000_000,
                equity_cents: 200_000,
                snapshot_id: "snap-1".into(),
                observed_ms: 1001,
            },
        );
        feed(&mut p, Input::Register { mapping });
        feed(&mut p, s("pre", 0, 0, 1002));
        feed(&mut p, q(0, 50, 52, 1003));
        feed(&mut p, q(1, 48, 50, 1003));
        feed(&mut p, s("pre", 0, 0, 1004));
        feed(&mut p, s("in", 3, 700, 1005));
        feed(&mut p, q(1, 20, 22, 1006));
        feed(&mut p, q(0, 77, 79, 1007));
        let ctx = Context {
            mode: "SHADOW_TEST",
            build_id: "nba001-test",
            binary_sha256: "bin",
            policy_hash: "pol",
            config_hash: "cfg",
            latency: p.metrics.snapshot(),
        };
        // SIGNAL package exists as soon as the intent is durable.
        let written = write_due(&dir, p.engine(), &ctx).unwrap();
        assert_eq!(written.len(), 1, "only SIGNAL is due: {written:?}");
        let sig: Value = serde_json::from_slice(&std::fs::read(&written[0]).unwrap()).unwrap();
        assert_eq!(sig["kind"], "SIGNAL");
        assert_eq!(sig["game"]["mapping"]["espn_event_id"], "401902644");
        assert_eq!(sig["signal"]["espn_state_at_signal"]["state"]["period"], 3);
        assert_eq!(
            sig["signal"]["kalshi_book_at_signal"][0]["quote"]["bid"],
            77
        );
        assert_eq!(sig["signal"]["first78"]["history_complete"], true);
        assert!(
            sig["signal"]["first78"]["pre_signal_quote_path"]
                .as_array()
                .unwrap()
                .len()
                >= 4
        );
        assert_eq!(sig["durable_intent"]["durable_before_send"], true);
        assert_eq!(
            sig["account_snapshot_at_signal"]["input"]["snapshot_id"],
            "snap-1"
        );
        assert!(sig["sizing"]["budget"].is_object());
        assert!(
            sig["latency"]["signal_to_durable_intent"]["n"]
                .as_u64()
                .unwrap()
                >= 1
        );
        assert!(sig["package_sha256_of_body"].as_str().unwrap().len() == 64);
        // Immutable: a second write is refused, and rebuilding writes nothing.
        assert!(write_due(&dir, p.engine(), &ctx).unwrap().is_empty());
        let first = std::fs::read(&written[0]).unwrap();

        // Fill the entry, then complete the trade -> FINAL.
        let (cid, count) = {
            let o = &p.engine().games[g].trade.as_ref().unwrap().book.orders[0];
            (o.spec.client_order_id.clone(), o.spec.count)
        };
        feed(
            &mut p,
            Input::Order {
                event_id: g.into(),
                client_order_id: cid,
                evidence: OrderEvent::Fill(Fill {
                    fill_id: "f1".into(),
                    count,
                    yes_price_centicents: 7800,
                    is_taker: Some(false),
                    fee_centicents: Some(7),
                    ts: 1100,
                }),
            },
        );
        feed(
            &mut p,
            Input::Complete {
                event_id: g.into(),
                net_pnl_centicents: 12_345,
                initial_contracts: count,
                reconciliation_id: "recon-9".into(),
            },
        );
        let ctx2 = Context {
            latency: p.metrics.snapshot(),
            ..ctx
        };
        let written = write_due(&dir, p.engine(), &ctx2).unwrap();
        assert_eq!(written.len(), 1, "only FINAL is new");
        let fin: Value = serde_json::from_slice(&std::fs::read(&written[0]).unwrap()).unwrap();
        assert_eq!(fin["kind"], "FINAL");
        assert_eq!(fin["realized_pnl_centicents"], 12_345);
        assert_eq!(fin["fees_centicents"], 7);
        assert_eq!(fin["position"]["original_long"], i64::from(count));
        assert_eq!(
            fin["settlement_and_final_reconciliation"]["input"]["reconciliation_id"],
            "recon-9"
        );
        assert!(
            fin["order_lifecycle"].as_array().unwrap().len() >= 3,
            "send, ack, fill"
        );
        assert!(fin["realized_cents_per_contract"].is_number());
        assert_eq!(
            std::fs::read(
                dir.join("evidence")
                    .read_dir()
                    .unwrap()
                    .map(|e| e.unwrap().path())
                    .find(|p| p.to_string_lossy().contains("SIGNAL"))
                    .unwrap()
            )
            .unwrap(),
            first,
            "SIGNAL bytes unchanged"
        );
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn shadow_orders_are_labelled_would_submit_never_fills() {
        assert_eq!(
            class_of(
                "FIRST78_LIVE_V1_SHADOW",
                &OrderEvent::LocalRefusal {
                    reason: "SHADOW_WOULD_SUBMIT".into()
                }
            ),
            "SHADOW_WOULD_SUBMIT"
        );
        let fill = OrderEvent::Fill(Fill {
            fill_id: "x".into(),
            count: 1,
            yes_price_centicents: 1,
            is_taker: None,
            fee_centicents: None,
            ts: 0,
        });
        assert_eq!(class_of("FIRST78_LIVE_V1_SHADOW", &fill), "SIMULATED_FILL");
        assert_eq!(class_of("PRODUCTION", &fill), "PRODUCTION_FILL");
    }
}
