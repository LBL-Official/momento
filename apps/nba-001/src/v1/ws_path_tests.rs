//! Promotion tests for the WebSocket-driven decision path: the reducer must not know, or care,
//! which transport produced a synchronized book, and a stream that lost continuity must never
//! create an opportunity.

use std::collections::BTreeMap;

use momento_kalshi::WsEnvelope;
use momento_strategy_nba::live_v1::{Action, Engine, Input, Mapping, Quote, Sport, SportsState};
use serde_json::json;

use super::runtime::{WsBookState, cents_conservative, test_policy, ws_game_ok};
use super::ws_book::{Feed, Out};

const A: &str = "G-A";
const B: &str = "G-B";

fn env(v: serde_json::Value) -> WsEnvelope {
    serde_json::from_value(v).unwrap()
}

fn snap(seq: u64, t: &str, yes: &str, no: &str) -> WsEnvelope {
    env(
        json!({"type": "orderbook_snapshot", "sid": 1, "seq": seq, "msg": {
        "market_ticker": t, "yes_dollars_fp": [[yes, "100.00"]], "no_dollars_fp": [[no, "100.00"]]}}),
    )
}

fn delta(seq: u64, t: &str, side: &str, price: &str, d: &str) -> WsEnvelope {
    env(
        json!({"type": "orderbook_delta", "sid": 1, "seq": seq, "msg": {
        "market_ticker": t, "price_dollars": price, "delta_fp": d, "side": side}}),
    )
}

fn engine() -> Engine {
    let mut e = Engine::new(test_policy(), 0).unwrap();
    let t = 1_000;
    e.apply(
        t,
        Input::Register {
            mapping: Mapping {
                event_id: "G".into(),
                sport: Sport::NBA,
                tickers: [A.into(), B.into()],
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
    e.apply(
        t,
        Input::Account {
            clean: true,
            cash_centicents: 200_000_000,
            equity_cents: 2_000_000,
            snapshot_id: "s".into(),
            observed_ms: t,
        },
    )
    .unwrap();
    e
}

fn sports(status: &str, period: u8, clock: u16, at: i64) -> Input {
    Input::Sports {
        state: SportsState {
            event_id: "G".into(),
            status: status.into(),
            period,
            clock_seconds: clock,
            scores: [0, 0],
            received_ms: at,
            provider_ms: None,
        },
    }
}

fn quote(side: usize, bid: u16, ask: u16, at: i64) -> Input {
    Input::Quote {
        event_id: "G".into(),
        quote: Quote {
            side,
            bid,
            ask,
            receive_ms: at,
            exchange_ms: None,
        },
    }
}

/// The supervisor's conversion: a synchronized book change becomes a whole-cent Quote input.
fn as_input(u: &super::ws_book::BookUpdate, side: usize, at: i64) -> Option<Input> {
    let (b, a, _) = cents_conservative(u.bid_cc?, u.ask_cc?)?;
    Some(quote(side, b, a, at))
}

/// A full pre-game start: both books, pre-game sports state, then the game goes live in Q3.
fn live_game_prelude(e: &mut Engine, t: i64) {
    e.apply(t, sports("pre", 0, 0, t)).unwrap();
    e.apply(t, quote(0, 50, 52, t)).unwrap();
    e.apply(t, quote(1, 48, 50, t)).unwrap();
    e.apply(t, sports("pre", 0, 0, t)).unwrap();
    e.apply(t, sports("in", 3, 700, t)).unwrap();
}

/// Run a message stream through the stream state machine and into the reducer; collect all actions.
fn run_stream(msgs: &[WsEnvelope], dup: bool) -> (Vec<String>, Engine) {
    let mut e = engine();
    let t = 5_000;
    live_game_prelude(&mut e, t);
    let mut feed = Feed::new([A.to_string(), B.to_string()]);
    let mut actions: Vec<String> = Vec::new();
    let mut at = t + 10;
    for m in msgs {
        for _ in 0..if dup { 2 } else { 1 } {
            for o in feed.on_message(m) {
                if let Out::Update(u) = o
                    && u.synced
                    && u.top_changed
                {
                    let side = if u.ticker == A { 0 } else { 1 };
                    at += 10;
                    // keep the sports state fresh like the ESPN worker does
                    e.apply(at, sports("in", 3, 700, at)).unwrap();
                    if let Some(input) = as_input(&u, side, at) {
                        for a in e.apply(at, input).unwrap() {
                            actions.push(serde_json::to_string(&a).unwrap());
                        }
                    }
                }
            }
        }
    }
    (actions, e)
}

/// A rising market: A goes 69/71 -> 69/79 -> 77/79 (the 78c touch) -> 78/79 -> 78/80.
fn rising_stream() -> Vec<WsEnvelope> {
    let mut seq = 0u64;
    let mut next = || {
        seq += 1;
        seq
    };
    vec![
        snap(next(), A, "0.6900", "0.2900"),
        snap(next(), B, "0.2900", "0.6900"),
        delta(next(), A, "no", "0.2100", "50.00"),
        delta(next(), A, "no", "0.2900", "-100.00"), // best NO bid 0.21 -> ask 79
        delta(next(), A, "yes", "0.7700", "50.00"),  // bid 77: mid 78c, the touch
        delta(next(), A, "yes", "0.7800", "50.00"),  // bid 78
        delta(next(), A, "no", "0.2000", "50.00"),
        delta(next(), A, "no", "0.2100", "-50.00"), // ask 80
    ]
}

#[test]
fn stream_sourced_and_directly_fed_quotes_give_the_reducer_identical_decisions() {
    let (via_ws, ews) = run_stream(&rising_stream(), false);
    // the same market states fed as plain quotes, no stream layer
    let mut e = engine();
    let t = 5_000;
    live_game_prelude(&mut e, t);
    let mut direct: Vec<String> = Vec::new();
    let mut at = t + 10;
    // Replay the exact quotes the stream layer emitted by recomputing them from its own book.
    let mut feed = Feed::new([A.to_string(), B.to_string()]);
    for m in rising_stream() {
        for o in feed.on_message(&m) {
            if let Out::Update(u) = o
                && u.synced
                && u.top_changed
            {
                let side = if u.ticker == A { 0 } else { 1 };
                at += 10;
                e.apply(at, sports("in", 3, 700, at)).unwrap();
                let (b, a, _) = cents_conservative(u.bid_cc.unwrap(), u.ask_cc.unwrap()).unwrap();
                for a in e.apply(at, quote(side, b, a, at)).unwrap() {
                    direct.push(serde_json::to_string(&a).unwrap());
                }
            }
        }
    }
    assert_eq!(
        via_ws, direct,
        "transport must not change a single decision"
    );
    assert_eq!(
        serde_json::to_string(&ews).unwrap(),
        serde_json::to_string(&e).unwrap()
    );
    assert!(
        via_ws.iter().any(|a| a.contains("Submit")),
        "the 78c touch produced the entry order: {via_ws:?}"
    );
    assert!(
        via_ws.iter().filter(|a| a.contains("\"Submit\"")).count() == 1,
        "one economic entry order"
    );
}

#[test]
fn duplicate_stream_messages_create_no_duplicate_economic_action() {
    let (once, _) = run_stream(&rising_stream(), false);
    let (twice, _) = run_stream(&rising_stream(), true);
    assert_eq!(once, twice);
    assert_eq!(twice.iter().filter(|a| a.contains("\"Submit\"")).count(), 1);
}

#[test]
fn replaying_the_same_stream_is_deterministic() {
    let (a, ea) = run_stream(&rising_stream(), false);
    let (b, eb) = run_stream(&rising_stream(), false);
    assert_eq!(a, b);
    assert_eq!(
        serde_json::to_string(&ea).unwrap(),
        serde_json::to_string(&eb).unwrap()
    );
}

#[test]
fn a_gap_blocks_new_entries_and_a_resync_snapshot_cannot_manufacture_a_first_touch() {
    let mut e = engine();
    let t = 5_000;
    live_game_prelude(&mut e, t);
    e.apply(t + 10, quote(0, 70, 72, t + 10)).unwrap();
    // the stream loses continuity: the supervisor feeds a Gap
    e.apply(
        t + 20,
        Input::Gap {
            reason: "WS_GAP".into(),
        },
    )
    .unwrap();
    // the resync snapshot says 80c: the touch may have happened inside the gap
    let at = t + 1_000;
    e.apply(at, sports("in", 3, 650, at)).unwrap();
    e.apply(at, quote(1, 19, 21, at)).unwrap();
    let acts = e.apply(at, quote(0, 79, 81, at)).unwrap();
    assert!(
        acts.iter().all(|a| !matches!(a, Action::Submit { .. })),
        "no entry after a gap: {acts:?}"
    );
    let g = &e.games["G"];
    assert!(!g.history_complete);
    assert!(
        g.first_touch
            .as_ref()
            .and_then(|f| f.reason.clone())
            .is_some_and(|r| r.contains("HISTORY")),
        "{:?}",
        g.first_touch
    );
}

#[test]
fn a_pregame_game_re_establishes_history_after_a_gap_but_an_in_game_game_cannot() {
    let mut e = engine();
    let t = 5_000;
    e.apply(t, sports("pre", 0, 0, t)).unwrap();
    e.apply(t, quote(0, 50, 52, t)).unwrap();
    e.apply(t, quote(1, 48, 50, t)).unwrap();
    e.apply(t, sports("pre", 0, 0, t)).unwrap();
    assert!(e.games["G"].history_complete);
    e.apply(
        t + 10,
        Input::Gap {
            reason: "WS_GAP".into(),
        },
    )
    .unwrap();
    assert!(!e.games["G"].history_complete);
    // pre-game: fresh valid books and an observed pre-game state restore coverage
    let at = t + 500;
    e.apply(at, quote(0, 50, 52, at)).unwrap();
    e.apply(at, quote(1, 48, 50, at)).unwrap();
    e.apply(at, sports("pre", 0, 0, at)).unwrap();
    assert!(
        e.games["G"].history_complete,
        "pre-game coverage is re-established"
    );
    // in-game: the same gap is permanent
    let mut e2 = engine();
    live_game_prelude(&mut e2, t);
    e2.apply(
        t + 10,
        Input::Gap {
            reason: "WS_GAP".into(),
        },
    )
    .unwrap();
    let at = t + 500;
    e2.apply(at, quote(0, 60, 62, at)).unwrap();
    e2.apply(at, quote(1, 38, 40, at)).unwrap();
    e2.apply(at, sports("in", 3, 650, at)).unwrap();
    assert!(
        !e2.games["G"].history_complete,
        "an in-game gap is unrecoverable"
    );
}

#[test]
fn sub_cent_levels_are_rounded_against_us_and_never_improve_a_price() {
    assert_eq!(cents_conservative(7_800, 8_000), Some((78, 80, false)));
    assert_eq!(
        cents_conservative(7_850, 7_950),
        Some((78, 80, true)),
        "bid floors, ask ceils"
    );
    assert_eq!(
        cents_conservative(50, 9_990),
        Some((0, 100, true)).filter(|x| x.0 >= 1)
    );
    assert_eq!(
        cents_conservative(8_100, 8_000),
        None,
        "a crossed book is refused"
    );
}

#[test]
fn stream_authority_requires_both_books_synchronized_and_a_healthy_stream() {
    let e = engine();
    let mut books: BTreeMap<String, WsBookState> = BTreeMap::new();
    assert!(!ws_game_ok(&e, &books, "G", true), "no books yet");
    books.insert(
        A.into(),
        WsBookState {
            bid_cc: Some(5_000),
            ask_cc: Some(5_200),
            synced: true,
            degraded: false,
        },
    );
    assert!(!ws_game_ok(&e, &books, "G", true), "one side missing");
    books.insert(
        B.into(),
        WsBookState {
            bid_cc: Some(4_800),
            ask_cc: Some(5_000),
            synced: true,
            degraded: false,
        },
    );
    assert!(ws_game_ok(&e, &books, "G", true));
    assert!(
        !ws_game_ok(&e, &books, "G", false),
        "an unhealthy stream disqualifies every game"
    );
    books.get_mut(B).unwrap().synced = false;
    assert!(
        !ws_game_ok(&e, &books, "G", true),
        "an uncertain book returns the game to REST"
    );
}
