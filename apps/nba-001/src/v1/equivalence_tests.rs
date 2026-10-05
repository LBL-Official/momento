//! Optimization guard: a fixed, deterministic scenario through the real WAL pipeline must produce a
//! byte-identical replay log (every row, hash chain included), identical final engine state and
//! identical outbox contents on every build. The golden digests below were taken from the
//! pre-optimization baseline (e06ce377); any optimization that changes an economic decision, a row
//! encoding or the hash chain breaks them.

use sha2::{Digest, Sha256};

use momento_strategy_nba::live_v1::{Input, Mapping, Sport};

use super::testkit::{self, Rests};

fn hex(b: &[u8]) -> String {
    format!("{:x}", Sha256::digest(b))
}

fn register(p: &mut super::pipeline::Pipeline<Rests>, at: &mut i64, g: &str) {
    testkit::feed(
        p,
        at,
        Input::Register {
            mapping: Mapping {
                event_id: g.into(),
                sport: Sport::NBA,
                tickers: testkit::tickers(g),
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
}

/// (replay.jsonl digest, final engine digest, outbox digest, rows)
pub fn scenario() -> (String, String, String, usize) {
    let dir = testkit::tmp("equiv");
    let mut p: super::pipeline::Pipeline<Rests> = super::pipeline::Pipeline::open(
        &dir,
        momento_strategy_nba::live_v1::Engine::new(testkit::policy(), 0).unwrap(),
        "cfg",
        Rests,
        false,
        4096,
        1,
    )
    .unwrap();
    let mut at = 1_000i64;
    // game 1: complete entry -> fill -> B36 hedge trigger -> hedge order
    let (cid, n) = testkit::open_trade(&mut p, "G1", &mut at, 100_000, "s1");
    testkit::fill(&mut p, &mut at, "G1", &cid, "f1", n, 78, 0);
    let t = at + 1;
    testkit::feed(&mut p, &mut at, testkit::quote("G1", 1, 35, 37, t)).unwrap();
    for k in 0..6u16 {
        let t = at + 400;
        at += 399;
        testkit::feed(
            &mut p,
            &mut at,
            testkit::quote("G1", 1, 35 + (k % 2), 37 + (k % 2), t),
        )
        .unwrap();
    }
    // games 2..6: ordinary book noise, a stale quote, regressions, depth, market status, refusals
    for i in 2..=6u32 {
        let g = format!("G{i}");
        register(&mut p, &mut at, &g);
        let t = at + 1;
        testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 50, 52, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 48, 50, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
        for k in 0..20u16 {
            let t = at + 1;
            testkit::feed(
                &mut p,
                &mut at,
                testkit::quote(&g, (k % 2) as usize, 50 + k % 4, 52 + k % 4, t),
            )
            .unwrap();
        }
    }
    // refusals leave state and WAL untouched
    let t = at + 1;
    assert!(testkit::feed(&mut p, &mut at, testkit::quote("NOPE", 0, 50, 52, t)).is_err());
    let t = at + 1;
    assert!(testkit::feed(&mut p, &mut at, testkit::quote("G2", 5, 50, 52, t)).is_err());
    // an out-of-order older quote is ignored; a stale quote clears history
    testkit::feed(&mut p, &mut at, testkit::quote("G3", 0, 60, 62, 5)).unwrap();
    let old = at - 60_000;
    testkit::feed(&mut p, &mut at, testkit::quote("G4", 0, 60, 62, old)).unwrap();
    // pregame high quote with no fresh state, then in-game: history uncertain
    let t = at + 1;
    testkit::feed(&mut p, &mut at, testkit::quote("G5", 0, 78, 80, t)).unwrap();
    let t = at + 1;
    testkit::feed(&mut p, &mut at, testkit::sports("G5", "in", 3, 600, t)).unwrap();
    // sports regression on G6, then a gap across everything
    let t = at + 1;
    testkit::feed(&mut p, &mut at, testkit::sports("G6", "in", 2, 300, t)).unwrap();
    let t = at + 1;
    testkit::feed(&mut p, &mut at, testkit::sports("G6", "in", 1, 300, t)).unwrap();
    testkit::feed(
        &mut p,
        &mut at,
        Input::Gap {
            reason: "equiv".into(),
        },
    )
    .unwrap();
    testkit::feed(&mut p, &mut at, Input::Tick).unwrap();
    let rows = std::fs::read_to_string(dir.join("replay.jsonl")).unwrap();
    let engine = serde_json::to_vec(p.engine()).unwrap();
    let mut outbox = String::new();
    for e in std::fs::read_dir(dir.join("outbox")).unwrap() {
        let path = e.unwrap().path();
        let s = std::fs::read_to_string(&path).unwrap();
        outbox.push_str(&format!(
            "{}\n{s}",
            path.file_name().unwrap().to_string_lossy()
        ));
    }
    (
        hex(rows.as_bytes()),
        hex(&engine),
        hex(outbox.as_bytes()),
        rows.lines().count(),
    )
}

#[test]
fn golden_wal_engine_and_outbox_digests_are_unchanged() {
    let a = scenario();
    let b = scenario();
    assert_eq!(a, b, "scenario must be deterministic");
    println!("EQUIV {a:?}");
    assert_eq!(a.0, GOLDEN_WAL, "replay.jsonl bytes changed");
    assert_eq!(a.1, GOLDEN_ENGINE, "final engine state changed");
    assert_eq!(a.2, GOLDEN_OUTBOX, "outbox contents changed");
    assert_eq!(a.3, GOLDEN_ROWS);
}

const GOLDEN_WAL: &str = "8a0dd7f23b51c0e9d6ccedd87a59d124b247903e31935b225cfd53aa422be154";
const GOLDEN_ENGINE: &str = "e9227e6156dc340d8d6d530a3da16cc3bce64725ff6619ab483547868f7c21b5";
const GOLDEN_OUTBOX: &str = "e1f3445106bea6754881a41e5fb1893538239aee8ee48471c50d251d6f4aa2d3";
const GOLDEN_ROWS: usize = 157;

// ---------------------------------------------------------------------------------------------
// Confined in-place application (with an undo) must equal copy-then-commit for every input,
// including refusals and commits that never happen.

struct Xs(u64);
impl Xs {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }
    fn below(&mut self, n: u64) -> u64 {
        self.next() % n
    }
}

fn random_input(r: &mut Xs, now: i64, games: &[String], with_orders: bool) -> Input {
    let g = games[r.below(games.len() as u64) as usize].clone();
    // 1 in 25 targets an unknown game; 1 in 30 uses an invalid side
    let g = if r.below(25) == 0 {
        "NOPE".to_string()
    } else {
        g
    };
    let side = if r.below(30) == 0 {
        7
    } else {
        r.below(2) as usize
    };
    match r.below(100) {
        0..=54 => {
            let bid = [48u16, 50, 60, 70, 76, 77, 78, 79, 80][r.below(9) as usize];
            let spread = 1 + r.below(3) as u16;
            let recv = match r.below(12) {
                0 => now - 90_000, // stale / out of order
                1 => now + 2,
                _ => now,
            };
            Input::Quote {
                event_id: g,
                quote: momento_strategy_nba::live_v1::Quote {
                    side,
                    bid,
                    ask: bid + spread,
                    receive_ms: recv,
                    exchange_ms: Some(recv),
                },
            }
        }
        55..=79 => {
            let (st, p, c) = match r.below(6) {
                0 => ("pre", 0u8, 0u16),
                1 => ("in", 1, 600),
                2 => ("in", 2, 400),
                3 => ("in", 3, 700),
                4 => ("in", 1, 100),
                _ => ("post", 4, 0),
            };
            let recv = if r.below(15) == 0 {
                now + 5
            } else {
                now - r.below(3) as i64
            };
            testkit::sports(&g, st, p, c, recv)
        }
        80..=86 => Input::Depth {
            event_id: g,
            side,
            bids: vec![(70, 10), (69, 20)],
            receive_ms: now - r.below(2) as i64,
        },
        87..=92 => Input::MarketStatus {
            event_id: g,
            side,
            active: r.below(4) != 0,
            receive_ms: now,
        },
        93..=94 if r.below(8) == 0 => Input::Gap {
            reason: "prop".into(),
        },
        95..=96 => Input::Tick,
        97 => Input::GameHistoryUncertain {
            event_id: g,
            reason: "prop".into(),
        },
        _ if with_orders => Input::Account {
            clean: true,
            cash_centicents: 2_000_000_000,
            equity_cents: 20_000_000,
            snapshot_id: "s".into(),
            observed_ms: now - 1,
        },
        _ => Input::Tick,
    }
}

/// A step that moves a game toward a live trade (history, in-game state, then a first touch), so
/// the random walk reaches trades often instead of dying in a history blocker.
fn guided_input(
    r: &mut Xs,
    now: i64,
    engine: &momento_strategy_nba::live_v1::Engine,
    games: &[String],
) -> Input {
    let id = &games[r.below(games.len() as u64) as usize];
    let g = &engine.games[id];
    let in_game = g.sports.as_ref().is_some_and(|s| s.status == "in");
    if g.quotes[0].is_none() || g.quotes[1].is_none() {
        let side = if g.quotes[0].is_none() { 0 } else { 1 };
        return testkit::quote(id, side, 48 + side as u16 * 2, 50 + side as u16 * 2, now);
    }
    if g.sports.is_none() || (!in_game && r.below(2) == 0) {
        return testkit::sports(id, "pre", 0, 0, now);
    }
    if !in_game {
        return testkit::sports(id, "in", 3, 700, now);
    }
    if g.first_touch.is_none() {
        return testkit::quote(id, 0, 78, 80, now);
    }
    // a live trade: keep the opponent moving around the hedge trigger
    testkit::quote(id, 1, 33 + r.below(6) as u16, 35 + r.below(6) as u16, now)
}

fn random_order_input(
    r: &mut Xs,
    now: i64,
    engine: &momento_strategy_nba::live_v1::Engine,
) -> Option<Input> {
    use momento_strategy_nba::{Fill, OrderEvent};
    let with_trade: Vec<(&String, &momento_strategy_nba::live_v1::Trade)> = engine
        .games
        .iter()
        .filter_map(|(k, g)| g.trade.as_ref().map(|t| (k, t)))
        .collect();
    if with_trade.is_empty() {
        return None;
    }
    let (game, t) = with_trade[r.below(with_trade.len() as u64) as usize];
    let cid = if r.below(15) == 0 || t.book.orders.is_empty() {
        "no-such-order".to_string()
    } else {
        t.book.orders[r.below(t.book.orders.len() as u64) as usize]
            .spec
            .client_order_id
            .clone()
    };
    let n = 1 + r.below(5) as u32;
    let evidence = match r.below(11) {
        0..=2 => OrderEvent::Sending,
        3 | 4 => OrderEvent::Acked {
            venue_order_id: format!("v-{cid}"),
            fill_count: 0,
            remaining_count: n,
        },
        5 => OrderEvent::Rejected {
            http_status: 400,
            code: "x".into(),
        },
        6 => OrderEvent::Ambiguous {
            reason: "timeout".into(),
        },
        7 => OrderEvent::LocalRefusal {
            reason: "prop".into(),
        },
        8 => OrderEvent::CancelAcked { reduced_by: n },
        9 => OrderEvent::CancelNotFound,
        _ => OrderEvent::Fill(Fill {
            fill_id: format!("f{}", r.below(6)),
            count: n,
            yes_price_centicents: 7_800,
            is_taker: Some(false),
            fee_centicents: Some(r.below(3) as i64 * 7),
            ts: now,
        }),
    };
    Some(Input::Order {
        event_id: game.clone(),
        client_order_id: cid,
        evidence,
    })
}

#[test]
fn confined_apply_equals_copy_then_commit() {
    let mut confined_used = 0u64;
    let mut order_events = 0u64;
    let mut trades_seen = 0u64;
    let mut total = 0u64;
    for seed in 1..=300u64 {
        let mut r = Xs(seed.wrapping_mul(0x9E37_79B9_7F4A_7C15) | 1);
        let games: Vec<String> = (0..4).map(|i| format!("P{i}")).collect();
        let policy = testkit::policy();
        let mut reference = momento_strategy_nba::live_v1::Engine::new(policy.clone(), 0).unwrap();
        let mut optimized = momento_strategy_nba::live_v1::Engine::new(policy, 0).unwrap();
        let mut now = 10_000i64;
        let boot = [Input::Account {
            clean: true,
            cash_centicents: 2_000_000_000,
            equity_cents: 20_000_000,
            snapshot_id: "s".into(),
            observed_ms: now - 1,
        }];
        let regs = games.iter().map(|g| Input::Register {
            mapping: Mapping {
                event_id: g.clone(),
                sport: Sport::NBA,
                tickers: testkit::tickers(g),
                espn_event_id: "1".into(),
                espn_team_ids: ["1".into(), "2".into()],
                season: "s".into(),
                membership_evidence: None,
                both_p5: false,
                complement_evidence: "f".into(),
            },
        });
        for i in boot.into_iter().chain(regs) {
            now += 1;
            for e in [&mut reference, &mut optimized] {
                let mut c = e.clone();
                c.apply(now, i.clone()).unwrap();
                *e = c;
            }
        }
        for _ in 0..160 {
            now += 1 + r.below(400) as i64;
            let input = if r.below(100) < 30 {
                guided_input(&mut r, now, &optimized, &games)
            } else if r.below(100) < 35 {
                random_order_input(&mut r, now, &optimized)
                    .unwrap_or_else(|| random_input(&mut r, now, &games, true))
            } else {
                random_input(&mut r, now, &games, true)
            };
            if matches!(input, Input::Order { .. }) {
                order_events += 1;
            }
            total += 1;
            // reference: always copy-then-commit
            let mut c = reference.clone();
            let want = c.apply(now, input.clone());
            if want.is_ok() {
                reference = c;
            }
            // optimized: in place when the predicate says it is game-local
            let before = serde_json::to_string(&optimized).unwrap();
            let got = if optimized.confined_game(&input).is_some() {
                confined_used += 1;
                let g = optimized.apply_confined(now, input.clone());
                // an accepted confined input that is then not committed must be fully undoable
                let (g, undo) = match g {
                    Ok((a, u)) => (Ok(a), Some(u)),
                    Err(e) => (Err(e), None),
                };
                if r.below(7) == 0
                    && let Some(u) = undo
                {
                    optimized.rollback(u);
                    assert_eq!(
                        before,
                        serde_json::to_string(&optimized).unwrap(),
                        "seed {seed}: rollback after a failed commit did not restore: {input:?}"
                    );
                    // the commit did not happen: the reference must not move either
                    reference = serde_json::from_str(&before).unwrap();
                    continue;
                }
                if g.is_err() {
                    assert_eq!(
                        before,
                        serde_json::to_string(&optimized).unwrap(),
                        "seed {seed}: a refused confined update was not rolled back: {input:?}"
                    );
                }
                g
            } else {
                let mut c = optimized.clone();
                let g = c.apply(now, input.clone());
                if g.is_ok() {
                    optimized = c;
                }
                g
            };
            assert_eq!(
                format!("{want:?}"),
                format!("{got:?}"),
                "seed {seed}: result differs for {input:?}"
            );
            trades_seen += optimized
                .games
                .values()
                .filter(|g| g.trade.is_some())
                .count() as u64;
            assert_eq!(
                serde_json::to_string(&reference).unwrap(),
                serde_json::to_string(&optimized).unwrap(),
                "seed {seed}: state diverged after {input:?}"
            );
        }
    }
    println!(
        "PROP total={total} confined={confined_used} orders={order_events} live_trade_observations={trades_seen}"
    );
    assert!(
        confined_used > 5_000,
        "confined path barely exercised: {confined_used}/{total}"
    );
    assert!(
        order_events > 3_000,
        "order inputs barely exercised: {order_events}/{total}"
    );
    assert!(
        trades_seen > 2_000,
        "too few trades were ever live: {trades_seen}"
    );
}

/// The rollback of a refused confined input is exact: game, trade, orders and `account_clean`
/// come back byte-for-byte, even though the input ran in place first and changed them.
#[test]
fn refused_confined_input_is_rolled_back_exactly() {
    use momento_strategy_nba::OrderEvent;
    let dir = testkit::tmp("rollback");
    let mut p: super::pipeline::Pipeline<Rests> = super::pipeline::Pipeline::open(
        &dir,
        momento_strategy_nba::live_v1::Engine::new(testkit::policy(), 0).unwrap(),
        "cfg",
        Rests,
        false,
        4096,
        1,
    )
    .unwrap();
    let mut at = 1_000i64;
    let (cid, _n) = testkit::open_trade(&mut p, "R1", &mut at, 100_000, "s1");
    for fault in [true, false] {
        let mut e = p.engine().clone();
        let before = serde_json::to_string(&e).unwrap();
        e.fault_after_confined_apply = fault;
        let input = Input::Order {
            event_id: "R1".into(),
            client_order_id: cid.clone(),
            evidence: OrderEvent::CancelAcked { reduced_by: 1 },
        };
        let r = e.apply_confined(at + 50, input);
        let after = serde_json::to_string(&e).unwrap();
        if fault {
            assert!(r.is_err());
            assert_eq!(
                before, after,
                "refused input must leave the engine untouched"
            );
        } else {
            assert!(r.is_ok());
            assert_ne!(
                before, after,
                "the control (no fault) must have changed state"
            );
        }
    }
}
