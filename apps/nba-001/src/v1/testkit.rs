//! Shared fixtures for pipeline-level tests. Evidence class: SIMULATED_ORDER / SIMULATED_FILL.
use std::path::Path;
use std::time::Instant;

use momento_strategy_nba::live_v1::{Engine, Input, Mapping, Policy, Quote, Sport, SportsState};
use momento_strategy_nba::{BalancePrecision, FeeModel, FeeType, Fill, OrderEvent, OrderSpec};

use super::pipeline::{Boundary, Pipeline, VenueBoundary, VenueOrderView};

/// Acknowledges every order as resting; never fills. Fills are fed explicitly by the test.
pub struct Rests;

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

pub fn policy() -> Policy {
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

pub fn open(dir: &Path, at: i64) -> Pipeline<Rests> {
    Pipeline::open(
        dir,
        Engine::new(policy(), 0).unwrap(),
        "cfg",
        Rests,
        false,
        4096,
        at,
    )
    .unwrap()
}

pub fn tmp(tag: &str) -> std::path::PathBuf {
    let d = std::env::temp_dir().join(format!(
        "nba001-{tag}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&d).unwrap();
    d
}

pub fn feed(p: &mut Pipeline<Rests>, at: &mut i64, i: Input) -> Result<(), String> {
    *at += 1;
    p.feed(*at, i, Instant::now())
}

pub fn quote(game: &str, side: usize, bid: u16, ask: u16, t: i64) -> Input {
    Input::Quote {
        event_id: game.into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: t,
            exchange_ms: Some(t),
        },
    }
}

pub fn sports(game: &str, st: &str, period: u8, clock: u16, t: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: game.into(),
            status: st.into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: t,
            provider_ms: None,
        },
    }
}

pub fn tickers(game: &str) -> [String; 2] {
    [format!("{game}-A"), format!("{game}-B")]
}

/// Account snapshot, registration, pregame history, Q3, and the qualifying quote.
/// Returns the entry order's (client id, count).
pub fn open_trade(
    p: &mut Pipeline<Rests>,
    game: &str,
    at: &mut i64,
    equity_cents: u64,
    snap: &str,
) -> (String, u32) {
    let t = *at + 1;
    feed(
        p,
        at,
        Input::Account {
            clean: true,
            cash_centicents: equity_cents as i64 * 100,
            equity_cents,
            snapshot_id: snap.into(),
            observed_ms: t,
        },
    )
    .unwrap();
    feed(
        p,
        at,
        Input::Register {
            mapping: Mapping {
                event_id: game.into(),
                sport: Sport::NBA,
                tickers: tickers(game),
                espn_event_id: "1".into(),
                espn_team_ids: ["1".into(), "2".into()],
                season: "2026-27".into(),
                membership_evidence: None,
                both_p5: false,
                complement_evidence: "fixture".into(),
            },
        },
    )
    .unwrap();
    let t = *at + 1;
    feed(p, at, sports(game, "pre", 0, 0, t)).unwrap();
    feed(p, at, quote(game, 0, 50, 52, t)).unwrap();
    feed(p, at, quote(game, 1, 48, 50, t)).unwrap();
    feed(p, at, sports(game, "pre", 0, 0, t)).unwrap();
    feed(p, at, sports(game, "in", 3, 700, t)).unwrap();
    feed(p, at, quote(game, 1, 20, 22, t)).unwrap();
    let t = *at + 1;
    feed(p, at, quote(game, 0, 78, 80, t)).unwrap();
    let o = &p.engine().games[game]
        .trade
        .as_ref()
        .expect("trade admitted")
        .book
        .orders[0];
    (o.spec.client_order_id.clone(), o.spec.count)
}

#[allow(clippy::too_many_arguments)]
pub fn fill(
    p: &mut Pipeline<Rests>,
    at: &mut i64,
    game: &str,
    cid: &str,
    id: &str,
    count: u32,
    price: u32,
    fee: i64,
) {
    let ts = *at;
    feed(
        p,
        at,
        Input::Order {
            event_id: game.into(),
            client_order_id: cid.into(),
            evidence: OrderEvent::Fill(Fill {
                fill_id: id.into(),
                count,
                yes_price_centicents: price * 100,
                is_taker: Some(false),
                fee_centicents: Some(fee),
                ts,
            }),
        },
    )
    .unwrap();
    // These fixtures carry synthetic fees; the fee audit has its own tests, so the incident it
    // raises on a synthetic fee is resolved here and does not change what the fixture exercises.
    resolve_fee_incident(p, at);
}

pub fn resolve_fee_incident(p: &mut Pipeline<Rests>, at: &mut i64) {
    if p.engine()
        .authority
        .incidents
        .contains_key("fee-actual-mismatch")
    {
        feed(
            p,
            at,
            Input::ResolveIncident {
                id: "fee-actual-mismatch".into(),
                evidence_id: "testkit-synthetic-fee".into(),
            },
        )
        .unwrap();
    }
}

pub fn settle_json(
    ticker: &str,
    event: &str,
    result: &str,
    yes: &str,
    revenue_cents: i64,
    fee: &str,
    when: &str,
) -> serde_json::Value {
    serde_json::json!({
        "ticker": ticker, "event_ticker": event, "exchange_index": 0,
        "market_result": result,
        "yes_count_fp": yes, "no_count_fp": "0.00",
        "yes_total_cost_dollars": "1.0000", "no_total_cost_dollars": "0.0000",
        "revenue": revenue_cents, "fee_cost": fee, "settled_time": when,
    })
}

/// Engine (no pipeline) that entered `n` contracts at 78 and then sold all `n` through the
/// emergency IOC: flat on fill evidence. Returns (engine, game, n).
pub fn flat_engine() -> (Engine, String, u32) {
    use momento_strategy_nba::live_v1::Action;
    use momento_strategy_nba::{OrderRole, OrderStatus};
    let game = "flatgame".to_string();
    let mut e = Engine::new(policy(), 0).unwrap();
    let t = 1000i64;
    let ord = |e: &mut Engine, at: i64, id: &str, ev: OrderEvent| {
        e.apply(
            at,
            Input::Order {
                event_id: "flatgame".into(),
                client_order_id: id.into(),
                evidence: ev,
            },
        )
        .unwrap();
    };
    e.apply(
        t,
        Input::Account {
            clean: true,
            cash_centicents: 20_000_000,
            equity_cents: 200_000,
            snapshot_id: "s".into(),
            observed_ms: t,
        },
    )
    .unwrap();
    e.apply(
        t,
        Input::Register {
            mapping: Mapping {
                event_id: game.clone(),
                sport: Sport::NBA,
                tickers: tickers(&game),
                espn_event_id: "1".into(),
                espn_team_ids: ["1".into(), "2".into()],
                season: "2026-27".into(),
                membership_evidence: None,
                both_p5: false,
                complement_evidence: "fixture".into(),
            },
        },
    )
    .unwrap();
    e.apply(t, sports(&game, "pre", 0, 0, t)).unwrap();
    e.apply(t, quote(&game, 0, 50, 52, t)).unwrap();
    e.apply(t, quote(&game, 1, 48, 50, t)).unwrap();
    e.apply(t, sports(&game, "pre", 0, 0, t)).unwrap();
    e.apply(t, sports(&game, "in", 3, 700, t)).unwrap();
    e.apply(t, quote(&game, 1, 20, 22, t)).unwrap();
    let acts = e.apply(t, quote(&game, 0, 78, 80, t)).unwrap();
    let Some(Action::Submit { order, .. }) =
        acts.iter().find(|a| matches!(a, Action::Submit { .. }))
    else {
        panic!("{acts:?}")
    };
    let (cid, n) = (order.client_order_id.clone(), order.count);
    ord(&mut e, t, &cid, OrderEvent::Sending);
    ord(
        &mut e,
        t,
        &cid,
        OrderEvent::Acked {
            venue_order_id: "v".into(),
            fill_count: 0,
            remaining_count: n,
        },
    );
    ord(
        &mut e,
        t,
        &cid,
        OrderEvent::Fill(Fill {
            fill_id: "f1".into(),
            count: n,
            yes_price_centicents: 7800,
            is_taker: Some(false),
            fee_centicents: Some(7),
            ts: t,
        }),
    );
    // the stop hedge triggers (B best bid 36 >= the LOW-bucket 34, consistent books) and never goes
    // out; B then reaches 75 (the catastrophe boundary), which stops B and the emergency IOC sells
    // everything
    e.apply(t, quote(&game, 0, 62, 64, t)).unwrap();
    e.apply(t, quote(&game, 1, 36, 38, t)).unwrap();
    let hid = e.games[&game]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .rev()
        .find(|o| o.spec.role == OrderRole::Hedge && !o.is_settled())
        .unwrap()
        .spec
        .client_order_id
        .clone();
    let t2 = t + 1_000;
    e.apply(t2, quote(&game, 0, 23, 25, t2)).unwrap();
    e.apply(t2, quote(&game, 1, 75, 77, t2)).unwrap();
    ord(
        &mut e,
        t2,
        &hid,
        OrderEvent::LocalRefusal {
            reason: "fixture".into(),
        },
    );
    let iid = e.games[&game]
        .trade
        .as_ref()
        .unwrap()
        .book
        .orders
        .iter()
        .rev()
        .find(|o| o.spec.role == OrderRole::Emergency && !o.is_settled())
        .expect("IOC staged")
        .spec
        .client_order_id
        .clone();
    ord(&mut e, t, &iid, OrderEvent::Sending);
    ord(
        &mut e,
        t,
        &iid,
        OrderEvent::Fill(Fill {
            fill_id: "x1".into(),
            count: n,
            yes_price_centicents: 2500,
            is_taker: Some(true),
            fee_centicents: Some(11),
            ts: t,
        }),
    );
    ord(
        &mut e,
        t,
        &iid,
        OrderEvent::Acked {
            venue_order_id: "vi".into(),
            fill_count: n,
            remaining_count: 0,
        },
    );
    assert_eq!(
        e.games[&game]
            .trade
            .as_ref()
            .unwrap()
            .book
            .exposure()
            .original_long,
        0
    );
    assert!(matches!(
        e.games[&game]
            .trade
            .as_ref()
            .unwrap()
            .book
            .orders
            .iter()
            .find(|o| o.spec.client_order_id == iid)
            .unwrap()
            .status,
        OrderStatus::Filled
    ));
    (e, game, n)
}
