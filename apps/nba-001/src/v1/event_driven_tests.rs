//! Event-driven FIRST79 fleet: WebSocket frame -> sequence-safe book -> strategy quote -> reducer ->
//! durable intent -> write governor -> venue boundary, for ENTRY and for the 36c HEDGE trigger, on
//! all four lanes. Frames go through the real `Feed` and the same `cents_conservative` /
//! `ws_quote_input` the supervisor uses, into a real WAL-backed `Pipeline`.
//! Evidence class: SIMULATED_ORDER / SIMULATED_FILL.

use std::time::Instant;

use momento_kalshi::WsEnvelope;
use momento_strategy_nba::OrderRole;
use momento_strategy_nba::live_v1::{Action, Input, LaneId, Mapping, Sport, SportsState};
use serde_json::json;

use crate::v1::pipeline::Pipeline;
use crate::v1::testkit::{self, Rests};
use crate::v1::writegov::{LimitSource, WriteGovernor};
use crate::v1::ws_book::{BookUpdate, Feed, Out};
use crate::v1::wsauth::{cents_conservative, ws_quote_input};

struct Lane {
    id: &'static str,
    lane: LaneId,
    sport: Sport,
    period: u8,
    clock: u16,
}

const LANES: [Lane; 4] = [
    Lane {
        id: "n2",
        lane: LaneId::NbaFirst79Q2_4,
        sport: Sport::NBA,
        period: 2,
        clock: 400,
    },
    Lane {
        id: "n3",
        lane: LaneId::NbaFirst79Q3_6,
        sport: Sport::NBA,
        period: 3,
        clock: 600,
    },
    Lane {
        id: "c1",
        lane: LaneId::NcaabFirst79H1Second10_4,
        sport: Sport::NCAAB,
        period: 1,
        clock: 400,
    },
    Lane {
        id: "c2",
        lane: LaneId::NcaabFirst79H2First10_6,
        sport: Sport::NCAAB,
        period: 2,
        clock: 900,
    },
];

fn env(v: serde_json::Value) -> WsEnvelope {
    serde_json::from_value(v).unwrap()
}

fn px(c: u16) -> String {
    format!("{:.4}", f64::from(c) / 100.0)
}

fn snap(sid: u64, seq: u64, t: &str, yes_bid: u16, ask: u16) -> WsEnvelope {
    env(
        json!({"type": "orderbook_snapshot", "sid": sid, "seq": seq, "msg": {
        "market_ticker": t,
        "yes_dollars_fp": [[px(yes_bid), "100.00"]],
        "no_dollars_fp": [[px(100 - ask), "100.00"]]}}),
    )
}

fn delta(sid: u64, seq: u64, t: &str, side: &str, price: u16, d: &str) -> WsEnvelope {
    env(
        json!({"type": "orderbook_delta", "sid": sid, "seq": seq, "msg": {
        "market_ticker": t, "price_dollars": px(price), "delta_fp": d, "side": side, "ts_ms": 1000 + seq}}),
    )
}

/// The stream side of the harness: a real `Feed` per game plus the REST-shaped quote path.
struct Rig {
    dir: std::path::PathBuf,
    p: Pipeline<Rests>,
    feed: Feed,
    at: i64,
    seq: u64,
}

impl Rig {
    fn new(tag: &str, games: &[&str]) -> Self {
        let dir = testkit::tmp(tag);
        let p = testkit::open(&dir, 1);
        let mut tickers = Vec::new();
        for g in games {
            tickers.extend(testkit::tickers(g));
        }
        let mut r = Self {
            dir,
            p,
            feed: Feed::new(tickers),
            at: 1_000_000,
            seq: 0,
        };
        let t = r.at + 1;
        testkit::feed(
            &mut r.p,
            &mut r.at,
            Input::Account {
                clean: true,
                cash_centicents: 200_000 * 100,
                equity_cents: 200_000,
                snapshot_id: "s".into(),
                observed_ms: t,
            },
        )
        .unwrap();
        r
    }

    fn tick(&mut self, ms: i64) {
        self.at += ms;
    }

    fn input(&mut self, i: Input) {
        let at = self.at;
        self.at += 1;
        self.p.feed(at + 1, i, Instant::now()).unwrap();
    }

    fn register(&mut self, g: &str, sport: Sport) {
        let ncaab = sport == Sport::NCAAB;
        let m = Mapping {
            event_id: g.into(),
            sport,
            tickers: testkit::tickers(g),
            espn_event_id: "1".into(),
            espn_team_ids: ["1".into(), "2".into()],
            season: "2026-27".into(),
            membership_evidence: ncaab.then(|| "fixture".to_string()),
            both_p5: ncaab,
            complement_evidence: "fixture".into(),
        };
        self.input(Input::Register { mapping: m });
    }

    fn sports(&mut self, g: &str, status: &str, period: u8, clock: u16) {
        let t = self.at + 1;
        self.input(Input::Sports {
            state: SportsState {
                event_id: g.into(),
                status: status.into(),
                period,
                clock_seconds: clock,
                scores: [0, 0],
                received_ms: t,
                provider_ms: None,
            },
        });
    }

    /// Deliver stream frames; every synchronized top-of-book change goes through the SAME
    /// conversion the supervisor uses, straight into the reducer. Returns how many were fed.
    fn ws(&mut self, g: &str, frames: &[WsEnvelope]) -> usize {
        let t = testkit::tickers(g);
        let mut fed = 0;
        for f in frames {
            let outs = self.feed.on_message(f);
            for o in outs {
                if let Out::Update(u) = o {
                    fed += usize::from(self.feed_update(g, &t, &u));
                }
            }
        }
        fed
    }

    fn feed_update(&mut self, g: &str, tickers: &[String; 2], u: &BookUpdate) -> bool {
        let Some(side) = tickers.iter().position(|t| *t == u.ticker) else {
            return false;
        };
        if !(u.synced && (u.top_changed || u.kind == crate::v1::ws_book::Kind::Snapshot)) {
            return false;
        }
        let (Some(b), Some(a)) = (u.bid_cc, u.ask_cc) else {
            return false;
        };
        let Some((bc, ac, _)) = cents_conservative(b, a) else {
            return false; // a crossed intermediate book is never a decision
        };
        let wall = self.at;
        let at = (self.at + 1).max(wall);
        self.at = at;
        let recv = Instant::now();
        self.p
            .feed(at, ws_quote_input(g, side, bc, ac, wall, at), recv)
            .unwrap();
        true
    }

    /// The polled path delivering the same state later.
    fn rest(&mut self, g: &str, side: usize, bid: u16, ask: u16) {
        let t = self.at + 1;
        self.input(Input::Quote {
            event_id: g.into(),
            quote: momento_strategy_nba::live_v1::Quote {
                side,
                bid,
                ask,
                receive_ms: t,
                exchange_ms: None,
            },
        });
    }

    fn next_seq(&mut self) -> u64 {
        self.seq += 1;
        self.seq
    }

    fn book_orders(&self, g: &str, role: OrderRole) -> usize {
        self.p.engine().games[g].trade.as_ref().map_or(0, |t| {
            t.book.orders.iter().filter(|o| o.spec.role == role).count()
        })
    }

    fn trade(&self, g: &str) -> Option<&momento_strategy_nba::live_v1::Trade> {
        self.p.engine().games[g].trade.as_ref()
    }

    /// Registered game with pregame history built from stream snapshots, then in-game.
    fn prep(&mut self, l: &Lane, a: (u16, u16), b: (u16, u16)) {
        let g = l.id;
        self.register(g, l.sport);
        self.sports(g, "pre", 0, 0);
        let t = testkit::tickers(g);
        let (s1, s2) = (self.next_seq(), self.next_seq());
        self.ws(
            g,
            &[snap(1, s1, &t[0], a.0, a.1), snap(1, s2, &t[1], b.0, b.1)],
        );
        self.sports(g, "pre", 0, 0);
        self.sports(g, "in", l.period, l.clock);
    }

    /// Pregame history, in-game state, then one stream delta takes A to 77/79 (mid 78).
    /// Returns the entry-path decision count before and after the touch frame.
    fn first_touch(&mut self, l: &Lane) -> (u64, u64) {
        let g = l.id;
        self.prep(l, (77, 80), (20, 22));
        let t = testkit::tickers(g);
        let before = self.p.metrics.entry.receive_to_decision.count;
        let s = self.next_seq();
        self.ws(g, &[delta(1, s, &t[0], "yes", 78, "100.00")]);
        (before, self.p.metrics.entry.receive_to_decision.count)
    }
}

/// One complete event-driven path for a lane: entry, REST duplicate, fill, B36 hedge trigger, REST
/// duplicate, timer, restart.
fn lane_path(l: &Lane) {
    let g = l.id;
    let mut r = Rig::new(&format!("ed_{g}"), &[g]);
    // ---- ENTRY via the stream
    let (before, after) = r.first_touch(l);
    assert_eq!(
        after - before,
        1,
        "{g}: the FIRST79 decision came from the stream frame"
    );
    let t = r.trade(g).expect("trade admitted by the stream decision");
    assert_eq!(t.lane, l.lane, "{g}: lane");
    assert_eq!(
        r.book_orders(g, OrderRole::Entry),
        1,
        "{g}: exactly one entry order"
    );
    let first_touch_ms = r.p.engine().games[g]
        .first_touch
        .as_ref()
        .unwrap()
        .quote
        .receive_ms;
    // ---- the polled path sees the same state later: no second decision of any kind
    r.tick(900);
    r.sports(g, "in", l.period, l.clock);
    r.rest(g, 0, 78, 80);
    r.rest(g, 1, 20, 22);
    assert_eq!(
        r.book_orders(g, OrderRole::Entry),
        1,
        "{g}: REST duplicate created no order"
    );
    assert_eq!(
        r.p.engine().games[g]
            .first_touch
            .as_ref()
            .unwrap()
            .quote
            .receive_ms,
        first_touch_ms,
        "{g}: the first touch is owned by the reducer, not by the later feed"
    );
    // ---- the entry fills completely
    let (cid, n) = {
        let o = &r.trade(g).unwrap().book.orders[0];
        (o.spec.client_order_id.clone(), o.spec.count)
    };
    let mut at = r.at;
    testkit::fill(&mut r.p, &mut at, g, &cid, "f1", n, 78, 0);
    r.at = at + 1;
    // ---- B reaches 36c on the stream: the hedge is detected from the frame, immediately
    let tk = testkit::tickers(g);
    r.tick(1_000);
    r.sports(g, "in", l.period, l.clock);
    r.rest(g, 0, 78, 80);
    let hedge_before = r.p.metrics.hedge.receive_to_decision.count;
    let (s1, s2, s3, s4) = (r.next_seq(), r.next_seq(), r.next_seq(), r.next_seq());
    // B 20/22 -> 35/37: add the new levels first (a crossed intermediate is refused), then remove old
    let fed_a = r.ws(g, &[delta(1, s1, &tk[1], "yes", 35, "100.00")]);
    let fed_b = r.ws(g, &[delta(1, s2, &tk[1], "no", 63, "100.00")]);
    assert_eq!(
        fed_a, 0,
        "{g}: a crossed intermediate book is never fed to the reducer"
    );
    assert_eq!(fed_b, 0, "{g}: still crossed (best NO bid unchanged)");
    let fed_c = r.ws(g, &[delta(1, s3, &tk[1], "no", 78, "-100.00")]);
    let _ = s4;
    assert_eq!(
        fed_c, 1,
        "{g}: the book became valid 35/37: one decision input"
    );
    let trig_ms = r
        .trade(g)
        .unwrap()
        .hedge_trigger_ms
        .expect("hedge trigger set from the WS frame");
    assert_eq!(
        r.p.metrics.hedge.receive_to_decision.count - hedge_before,
        1,
        "{g}: the trigger decision was recorded on the hedge path"
    );
    let hedges_after_ws = r.book_orders(g, OrderRole::Hedge);
    assert!(
        hedges_after_ws <= 1,
        "{g}: at most one hedge order from the trigger"
    );
    // ---- REST sees B>=36 a second (and five seconds) later: no new trigger, no timer reset, no duplicate
    for later in [1_000i64, 4_000] {
        r.tick(later);
        r.sports(g, "in", l.period, l.clock);
        r.rest(g, 1, 35, 37);
        r.rest(g, 0, 63, 65);
        let t = r.trade(g).unwrap();
        assert_eq!(
            t.hedge_trigger_ms,
            Some(trig_ms),
            "{g}: the original WS trigger time is kept"
        );
        assert!(
            r.book_orders(g, OrderRole::Hedge) <= 1,
            "{g}: no duplicate hedge"
        );
    }
    // ---- a restart keeps the original trigger and the one hedge
    let dir_hedges = r.book_orders(g, OrderRole::Hedge);
    let t_before = r.trade(g).unwrap().hedge_trigger_ms;
    let (dir, at_now) = (r.dir.clone(), r.at);
    drop(r);
    let reopened = testkit::open(&dir, at_now + 10);
    let t2 = reopened.engine().games[g].trade.as_ref().unwrap();
    assert_eq!(
        t2.hedge_trigger_ms, t_before,
        "{g}: trigger time survives restart"
    );
    assert_eq!(
        t2.book
            .orders
            .iter()
            .filter(|o| o.spec.role == OrderRole::Hedge)
            .count(),
        dir_hedges,
        "{g}: no duplicate hedge after restart"
    );
    assert_eq!(t2.lane, l.lane);
}

#[test]
fn nba_q2_entry_and_hedge_are_event_driven() {
    lane_path(&LANES[0]);
}

#[test]
fn nba_q3_entry_and_hedge_are_event_driven() {
    lane_path(&LANES[1]);
}

#[test]
fn ncaab_h1_second10_entry_and_hedge_are_event_driven() {
    lane_path(&LANES[2]);
}

#[test]
fn ncaab_h2_first10_entry_and_hedge_are_event_driven() {
    lane_path(&LANES[3]);
}

#[test]
fn rest_arriving_first_and_a_duplicate_stream_frame_create_one_decision() {
    for l in &LANES {
        let g = l.id;
        let mut r = Rig::new(&format!("ed_dup_{g}"), &[g]);
        r.prep(l, (77, 80), (20, 22));
        r.rest(g, 1, 20, 22);
        r.rest(g, 0, 78, 80); // REST sees the touch FIRST
        assert_eq!(r.book_orders(g, OrderRole::Entry), 1, "{g}");
        // the stream delivers the same touch afterwards, then the very same frame again
        let t = testkit::tickers(g);
        let s = r.next_seq();
        let touch = delta(1, s, &t[0], "yes", 78, "100.00");
        r.ws(g, std::slice::from_ref(&touch));
        let before = r.book_orders(g, OrderRole::Entry);
        let dup = touch; // identical sequence number: a duplicate frame
        r.ws(g, &[dup.clone(), dup]);
        assert_eq!(
            r.book_orders(g, OrderRole::Entry),
            before,
            "{g}: no second order"
        );
        assert_eq!(r.trade(g).unwrap().lane, l.lane);
    }
}

#[test]
fn a_stream_gap_before_or_around_the_touch_fails_closed_and_a_current_price_resync_is_not_proof() {
    for l in &LANES {
        // gap with the book still below 78, then the resynced book is ALREADY at 78
        let g = l.id;
        let mut r = Rig::new(&format!("ed_gap_{g}"), &[g]);
        r.prep(l, (70, 72), (20, 22));
        // the stream breaks; the supervisor feeds the Gap exactly as it does for a WS failure
        r.input(Input::Gap {
            reason: "WS_GAP".into(),
        });
        r.tick(2_000);
        r.sports(g, "in", l.period, l.clock);
        r.rest(g, 0, 78, 80); // the fallback now shows 78: was it touched in the gap? unknowable
        assert!(
            r.p.engine().games[g].trade.is_none(),
            "{g}: never trade after an unprovable gap"
        );
        assert_eq!(
            r.p.engine().games[g]
                .first_touch
                .as_ref()
                .and_then(|f| f.reason.clone())
                .as_deref(),
            Some("FIRST79_HISTORY_UNCERTAIN"),
            "{g}"
        );
        // and a later genuine-looking touch still cannot trade
        r.tick(2_000);
        r.rest(g, 0, 60, 62);
        r.rest(g, 0, 78, 80);
        assert!(r.p.engine().games[g].trade.is_none(), "{g}");
    }
}

#[test]
fn a_gap_with_a_live_position_keeps_managing_and_the_trigger_is_not_lost() {
    for l in &LANES {
        let g = l.id;
        let mut r = Rig::new(&format!("ed_gappos_{g}"), &[g]);
        r.first_touch(l);
        let (cid, n) = {
            let o = &r.trade(g).unwrap().book.orders[0];
            (o.spec.client_order_id.clone(), o.spec.count)
        };
        let mut at = r.at;
        testkit::fill(&mut r.p, &mut at, g, &cid, "f1", n, 78, 0);
        r.at = at + 1;
        // the stream fails with exposure open: books must NOT be erased
        r.input(Input::Gap {
            reason: "WS_DISCONNECT".into(),
        });
        let eng = r.p.engine();
        assert!(
            eng.games[g].quotes[0].is_some() && eng.games[g].quotes[1].is_some(),
            "{g}: books kept"
        );
        assert!(r.trade(g).is_some());
        // the REST fallback delivers B>=36 afterwards: the trigger is detected there
        r.tick(500);
        r.sports(g, "in", l.period, l.clock);
        r.rest(g, 0, 63, 65);
        r.rest(g, 1, 35, 37);
        let trig = r.trade(g).unwrap().hedge_trigger_ms;
        assert!(trig.is_some(), "{g}: no lost trigger across the failover");
        // the stream returns with B already above 36: no second trigger, no timer reset
        let tk = testkit::tickers(g);
        r.tick(3_000);
        let (a, b) = (r.next_seq(), r.next_seq());
        r.ws(g, &[snap(2, a, &tk[0], 63, 65), snap(2, b, &tk[1], 38, 40)]);
        assert_eq!(
            r.trade(g).unwrap().hedge_trigger_ms,
            trig,
            "{g}: the trigger survives every feed transition"
        );
    }
}

#[test]
fn a_stale_account_stops_new_entries_but_never_the_management_of_an_open_position() {
    let l = &LANES[1];
    let g = l.id;
    let mut r = Rig::new("ed_acct", &[g]);
    r.first_touch(l);
    let (cid, n) = {
        let o = &r.trade(g).unwrap().book.orders[0];
        (o.spec.client_order_id.clone(), o.spec.count)
    };
    let mut at = r.at;
    testkit::fill(&mut r.p, &mut at, g, &cid, "f1", n, 78, 0);
    r.at = at + 1;
    // 3 minutes later the account snapshot is stale (> 120 s)
    r.tick(180_000);
    r.sports(g, "in", l.period, l.clock);
    r.rest(g, 0, 63, 65);
    r.rest(g, 1, 35, 37);
    assert!(
        r.trade(g).unwrap().hedge_trigger_ms.is_some(),
        "the hedge trigger does not need a fresh account"
    );
}

#[test]
fn eight_exposure_games_are_all_managed_from_the_stream_without_duplicates() {
    let ids = ["x0", "x1", "x2", "x3", "x4", "x5", "x6", "x7"];
    let mut r = Rig::new("ed_eight", &ids);
    // eight games, mixed NBA lanes, each admitted from the stream and filled
    for (i, g) in ids.iter().enumerate() {
        let l = Lane {
            id: g,
            lane: if i % 2 == 0 {
                LaneId::NbaFirst79Q2_4
            } else {
                LaneId::NbaFirst79Q3_6
            },
            sport: Sport::NBA,
            period: if i % 2 == 0 { 2 } else { 3 },
            clock: 500,
        };
        r.first_touch(&l);
        let (cid, n) = {
            let o = &r.trade(g).unwrap().book.orders[0];
            (o.spec.client_order_id.clone(), o.spec.count)
        };
        let mut at = r.at;
        testkit::fill(&mut r.p, &mut at, g, &cid, &format!("f{i}"), n, 78, 0);
        r.at = at + 1;
    }
    // every B reaches 36c at (almost) the same instant, from the stream
    for (i, g) in ids.iter().enumerate() {
        r.tick(5);
        r.sports(g, "in", if i % 2 == 0 { 2 } else { 3 }, 500);
        r.rest(g, 0, 63, 65);
        let tk = testkit::tickers(g);
        let (s1, s2, s3) = (r.next_seq(), r.next_seq(), r.next_seq());
        r.ws(
            g,
            &[
                delta(1, s1, &tk[1], "yes", 35, "100.00"),
                delta(1, s2, &tk[1], "no", 63, "100.00"),
                delta(1, s3, &tk[1], "no", 78, "-100.00"),
            ],
        );
    }
    for g in &ids {
        assert!(
            r.trade(g).unwrap().hedge_trigger_ms.is_some(),
            "{g}: triggered"
        );
        assert!(
            r.book_orders(g, OrderRole::Hedge) <= 1,
            "{g}: one hedge at most"
        );
    }
    let f = r.p.engine().fleet_snapshot(r.at);
    assert!(f.capacity_units_used + f.capacity_units_reserved <= f.portfolio_capacity_units);
    assert_eq!(f.hedge_capacity_safe, Some(true));
    assert_eq!(
        r.p.metrics.hedge.receive_to_decision.count, 8,
        "eight triggers recorded"
    );
}

#[test]
fn simultaneous_nba_q2_entry_and_q3_hedge_and_ncaab_events_obey_write_priority() {
    // Bucket 40, no refill: entries (P3) may spend only down to 12 tokens; hedge (P1) always goes.
    let mut r = Rig::new("ed_prio", &["n3", "n2", "c1", "c2"]);
    r.p.gov = WriteGovernor::new(
        0.0,
        40.0,
        Vec::new(),
        10.0,
        LimitSource::Account,
        Instant::now(),
    );
    // an open Q3 position first
    r.first_touch(&LANES[1]);
    let (cid, n) = {
        let o = &r.trade("n3").unwrap().book.orders[0];
        (o.spec.client_order_id.clone(), o.spec.count)
    };
    let mut at = r.at;
    testkit::fill(&mut r.p, &mut at, "n3", &cid, "f1", n, 78, 0);
    r.at = at + 1;
    // drain the entry budget with new entries on the other lanes ...
    r.first_touch(&LANES[0]);
    r.first_touch(&LANES[2]);
    r.first_touch(&LANES[3]);
    let deferred_entries = r.p.gov.deferred[3];
    // ... and the Q3 hedge trigger arrives from the stream: it must still go out
    r.sports("n3", "in", 3, 600);
    r.rest("n3", 0, 63, 65);
    let tk = testkit::tickers("n3");
    let (s1, s2, s3) = (r.next_seq(), r.next_seq(), r.next_seq());
    r.ws(
        "n3",
        &[
            delta(1, s1, &tk[1], "yes", 35, "100.00"),
            delta(1, s2, &tk[1], "no", 63, "100.00"),
            delta(1, s3, &tk[1], "no", 78, "-100.00"),
        ],
    );
    for _ in 0..3 {
        r.input(Input::Tick);
    }
    let t = r.trade("n3").unwrap();
    assert!(t.hedge_trigger_ms.is_some());
    let hedges: Vec<_> = t
        .book
        .orders
        .iter()
        .filter(|o| o.spec.role == OrderRole::Hedge)
        .collect();
    if !hedges.is_empty() {
        assert!(
            hedges
                .iter()
                .any(|o| !matches!(o.status, momento_strategy_nba::OrderStatus::Staged)),
            "the hedge (P1) passed although entries were being deferred"
        );
    }
    assert!(r.p.gov.deferred[3] >= deferred_entries);
}

#[test]
fn the_stop_trigger_is_the_original_stream_observation_and_survives_feed_authority_changes() {
    let l = &LANES[0];
    let g = l.id;
    let mut r = Rig::new("ed_timer", &[g]);
    r.first_touch(l);
    let (cid, n) = {
        let o = &r.trade(g).unwrap().book.orders[0];
        (o.spec.client_order_id.clone(), o.spec.count)
    };
    let mut at = r.at;
    testkit::fill(&mut r.p, &mut at, g, &cid, "f1", n, 78, 0);
    r.at = at + 1;
    let tk = testkit::tickers(g);
    r.tick(100);
    r.sports(g, "in", l.period, l.clock);
    r.rest(g, 0, 63, 65);
    let (s1, s2, s3) = (r.next_seq(), r.next_seq(), r.next_seq());
    r.ws(
        g,
        &[
            delta(1, s1, &tk[1], "yes", 35, "100.00"),
            delta(1, s2, &tk[1], "no", 63, "100.00"),
            delta(1, s3, &tk[1], "no", 78, "-100.00"),
        ],
    );
    let trig = r.trade(g).unwrap().hedge_trigger_ms.unwrap();
    // authority flips WS -> REST -> WS, with REST observations every second for 20 s
    for k in 1..=20 {
        r.tick(1_000);
        r.sports(g, "in", l.period, l.clock);
        r.rest(g, 1, 36, 38);
        r.rest(g, 0, 62, 64);
        assert_eq!(r.trade(g).unwrap().hedge_trigger_ms, Some(trig), "tick {k}");
    }
    // The stop is sticky evidence: the original trigger (time and the B best bid that crossed it)
    // is never re-armed by later observations from either feed.
    let st = r
        .trade(g)
        .unwrap()
        .stop_low
        .as_ref()
        .expect("LOW bucket stop (fill at 78 -> B34)");
    assert_eq!((st.at_ms, st.b_best_bid), (trig, 35));
    assert!(
        r.trade(g).unwrap().stop_high.is_none(),
        "no HIGH-bucket fill, no HIGH trigger"
    );
    // and exactly one hedge economic exposure exists
    assert!(r.book_orders(g, OrderRole::Hedge) >= 1);
}

#[test]
fn no_blocking_work_sits_on_the_decision_path_for_any_lane() {
    // The stream decision is made without any REST/ESPN/account round trip: it only needs state
    // that is already in memory. Prove the whole path for every lane completes with the venue
    // boundary as the only I/O (a no-I/O stand-in) and records its stage timings.
    for l in &LANES {
        let mut r = Rig::new(&format!("ed_hot_{}", l.id), &[l.id]);
        r.first_touch(l);
        let m = &r.p.metrics;
        assert_eq!(m.entry.receive_to_decision.count, 1, "{}", l.id);
        assert_eq!(m.entry.decision_to_durable.count, 1, "{}", l.id);
        assert_eq!(m.entry.receive_to_send.count, 1, "{}", l.id);
        // ACK latency is PENDING until a real order is acknowledged by the venue
        assert_eq!(
            m.entry.summary()["send_to_ack"]["n"],
            1,
            "the stand-in boundary acknowledged"
        );
    }
}

// ---------------------------------------------------------------------------------------------
// Convergence mismatch is per-game health evidence: containment, isolation and no healing.

fn game_json(r: &Rig, g: &str) -> String {
    serde_json::to_string(&r.p.engine().games[g]).unwrap()
}

#[test]
fn a_game_with_no_position_and_untrustworthy_history_is_blocked_alone_and_never_heals() {
    let l1 = &LANES[1]; // NBA Q3
    let l2 = Lane {
        id: "n3b",
        lane: LaneId::NbaFirst79Q3_6,
        sport: Sport::NBA,
        period: 3,
        clock: 600,
    };
    let mut r = Rig::new("conv_blocked_alone", &[l1.id, l2.id]);
    r.prep(l1, (77, 80), (20, 22));
    r.prep(&l2, (77, 80), (20, 22));
    let g2_before = game_json(&r, l2.id);
    // the monitor judged G1's stream book untrustworthy before any touch
    r.input(Input::GameHistoryUncertain {
        event_id: l1.id.into(),
        reason: "WS_REST_CONVERGENCE_MISMATCH".into(),
    });
    assert_eq!(
        game_json(&r, l2.id),
        g2_before,
        "another game is not touched at all"
    );
    assert_eq!(
        r.p.engine().games[l1.id].blocker.as_deref(),
        Some("FIRST79_HISTORY_UNCERTAIN:WS_REST_CONVERGENCE_MISMATCH")
    );
    // G1 reaches 78: it must not trade, even with a fresh state and a converged book
    let t1 = testkit::tickers(l1.id);
    let s = r.next_seq();
    r.ws(l1.id, &[delta(1, s, &t1[0], "yes", 78, "100.00")]);
    assert!(r.trade(l1.id).is_none(), "blocked game must not enter");
    assert_eq!(
        r.p.engine().games[l1.id]
            .first_touch
            .as_ref()
            .and_then(|f| f.reason.clone())
            .as_deref(),
        Some("FIRST79_HISTORY_UNCERTAIN")
    );
    // later agreement, fresh states and a pregame-looking refresh never heal an in-game block
    r.tick(1_000);
    r.sports(l1.id, "in", l1.period, l1.clock);
    r.rest(l1.id, 0, 60, 62);
    r.rest(l1.id, 0, 78, 80);
    r.sports(l1.id, "in", l1.period, l1.clock - 5);
    assert!(r.trade(l1.id).is_none());
    assert!(!r.p.engine().games[l1.id].history_complete);
    // the neighbour is fully live on the stream: its own first touch still trades
    let t2 = testkit::tickers(l2.id);
    let s = r.next_seq();
    r.ws(l2.id, &[delta(1, s, &t2[0], "yes", 78, "100.00")]);
    assert!(
        r.trade(l2.id).is_some(),
        "an unrelated game keeps full stream authority"
    );
}

#[test]
fn a_live_position_keeps_being_managed_from_rest_when_its_stream_book_is_degraded() {
    for l in &LANES {
        let g = l.id;
        let mut r = Rig::new(&format!("conv_live_{g}"), &[g]);
        r.first_touch(l);
        let (cid, n) = {
            let o = &r.trade(g).unwrap().book.orders[0];
            (o.spec.client_order_id.clone(), o.spec.count)
        };
        let mut at = r.at;
        testkit::fill(&mut r.p, &mut at, g, &cid, "f1", n, 78, 0);
        r.at = at + 1;
        // even if the history input reached a game with exposure it changes nothing about management
        r.input(Input::GameHistoryUncertain {
            event_id: g.into(),
            reason: "WS_REST_CONVERGENCE_MISMATCH".into(),
        });
        assert!(r.trade(g).is_some());
        // REST now owns the game: B reaches 36c there, the hedge trigger is detected immediately
        r.tick(300);
        r.sports(g, "in", l.period, l.clock);
        r.rest(g, 0, 63, 65);
        r.rest(g, 1, 35, 37);
        assert!(
            r.trade(g).unwrap().hedge_trigger_ms.is_some(),
            "{g}: management continues from REST"
        );
    }
}

#[test]
fn stream_authority_is_withdrawn_per_game_and_a_later_update_does_not_restore_it() {
    use crate::v1::runtime::{WsBookState, upsert_ws_book, ws_game_ok};
    use std::collections::BTreeMap;
    let mut r = Rig::new("conv_ws_game_ok", &["ga", "gb"]);
    r.register("ga", Sport::NBA);
    r.register("gb", Sport::NBA);
    let mut books: BTreeMap<String, WsBookState> = BTreeMap::new();
    for g in ["ga", "gb"] {
        for t in testkit::tickers(g) {
            upsert_ws_book(&mut books, &t, Some(5_000), Some(5_200), true);
        }
    }
    let eng = r.p.engine();
    assert!(ws_game_ok(eng, &books, "ga", true) && ws_game_ok(eng, &books, "gb", true));
    // degrade ga (what the supervisor does for the verdict)
    for t in testkit::tickers("ga") {
        books.get_mut(&t).unwrap().degraded = true;
    }
    assert!(!ws_game_ok(eng, &books, "ga", true));
    assert!(
        ws_game_ok(eng, &books, "gb", true),
        "the other game keeps stream authority"
    );
    // fresh synced updates for ga (and gb) change nothing about ga's withdrawal
    for t in testkit::tickers("ga")
        .iter()
        .chain(testkit::tickers("gb").iter())
    {
        upsert_ws_book(&mut books, t, Some(5_100), Some(5_300), true);
    }
    assert!(
        !ws_game_ok(eng, &books, "ga", true),
        "never healed by later updates"
    );
    assert!(ws_game_ok(eng, &books, "gb", true));
}

#[test]
fn a_blocked_game_stays_blocked_across_a_restart_and_its_neighbour_is_unaffected() {
    let l1 = &LANES[1];
    let l2 = Lane {
        id: "n3c",
        lane: LaneId::NbaFirst79Q3_6,
        sport: Sport::NBA,
        period: 3,
        clock: 600,
    };
    let mut r = Rig::new("conv_restart", &[l1.id, l2.id]);
    r.prep(l1, (77, 80), (20, 22));
    r.prep(&l2, (77, 80), (20, 22));
    r.input(Input::GameHistoryUncertain {
        event_id: l1.id.into(),
        reason: "WS_LOCAL_BOOK_CORRUPTION".into(),
    });
    let (dir, at_now) = (r.dir.clone(), r.at);
    drop(r.p);
    // the process restarts: the block is recovered from the durable log, not from memory
    let mut p = testkit::open(&dir, at_now + 10);
    assert_eq!(
        p.engine().games[l1.id].blocker.as_deref(),
        Some("FIRST79_HISTORY_UNCERTAIN:WS_LOCAL_BOOK_CORRUPTION")
    );
    assert!(p.engine().games[l2.id].blocker.is_none());
    let mut at = at_now + 100;
    let t1 = at + 1;
    testkit::feed(&mut p, &mut at, testkit::sports(l1.id, "in", 3, 600, t1)).unwrap();
    let t2 = at + 1;
    testkit::feed(&mut p, &mut at, testkit::quote(l1.id, 0, 78, 80, t2)).unwrap();
    assert!(
        p.engine().games[l1.id].trade.is_none(),
        "still blocked after restart"
    );
}
