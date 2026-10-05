//! Multi-game soak of the stream-trust architecture: a real `Feed` and a real WAL `Pipeline` driven by
//! a deterministic discrete-event simulation of 23 games (46 markets) with realistic moving books,
//! asynchronous REST reads of random latency (some stalling), one-market convergence failures, one-market
//! book corruption and genuine connection-level sequence gaps. The orchestrator applies the SAME pure
//! rules the supervisor applies (`convergence::{respond, respond_market_fault}`, `Feed` quarantine,
//! `Convergence`, the generation tokens), so it measures the architecture's fault scoping, not the
//! network. Ground truth is known: which markets were genuinely bad.

use std::cmp::Reverse;
use std::collections::{BTreeMap, BTreeSet, BinaryHeap};
use std::time::Instant;

use momento_kalshi::WsEnvelope;
use momento_strategy_nba::live_v1::{Input, Mapping, Sport};
use serde_json::json;

use crate::v1::convergence::{
    Convergence, REST_MAX_COMPARABLE_MS, Sample, Verdict, respond, respond_market_fault,
};
use crate::v1::testkit;
use crate::v1::ws_book::{Feed, Kind, Out, Sync};
use crate::v1::wsauth::{cents_conservative, ws_quote_input};

struct Rng(u64);
impl Rng {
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

fn px(c: i64) -> String {
    format!("{:.4}", c as f64 / 100.0)
}

fn env(v: serde_json::Value) -> WsEnvelope {
    serde_json::from_value(v).unwrap()
}

#[derive(Clone)]
struct Mkt {
    ticker: String,
    game: usize,
    side: usize,
    bid: i64,
    spread: i64,
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
enum Ev {
    WsMove(usize),
    RestStart(usize),
    RestEnd(usize),
    Refresh,
    GenuineGap,
    Corrupt(usize),
}

#[derive(Default, Debug)]
pub struct SoakReport {
    pub simulated_ms: i64,
    pub ws_messages: u64,
    pub quotes_fed: u64,
    pub rest_samples: u64,
    pub skipped_moving: u64,
    pub skipped_rest_invalid: u64,
    pub matched: u64,
    pub quiet_mismatch_in_game: u64,
    pub false_degradations: u64,
    pub true_degradations: u64,
    pub convergence_reconnects: u64,
    pub genuine_gap_reconnects: u64,
    pub market_corruptions: u64,
    pub unjustified_uncertain_before_first_genuine_gap: u64,
    pub justified_uncertain_games: u64,
    pub max_burst_msgs_per_s: u64,
    pub decision_p99_us: f64,
    pub dropped_messages: u64,
}

pub fn soak(sim_hours: f64, seed: u64) -> SoakReport {
    let games = 23usize;
    let end_ms = (sim_hours * 3_600_000.0) as i64;
    let mut rng = Rng(seed | 1);
    let dir = testkit::tmp("soak");
    let mut p = testkit::open(&dir, 1);
    let mut at = 1_000_000i64;
    let observed = at + 1;
    testkit::feed(
        &mut p,
        &mut at,
        Input::Account {
            clean: true,
            cash_centicents: 200_000 * 100,
            equity_cents: 200_000,
            snapshot_id: "s".into(),
            observed_ms: observed,
        },
    )
    .unwrap();
    let gid = |g: usize| format!("SOAK{g:02}");
    let mut mk: Vec<Mkt> = Vec::new();
    for g in 0..games {
        let t = testkit::tickers(&gid(g));
        for (side, ticker) in t.iter().enumerate() {
            mk.push(Mkt {
                ticker: ticker.clone(),
                game: g,
                side,
                bid: if side == 0 { 55 } else { 43 },
                spread: 1 + (rng.below(3) as i64),
            });
        }
        testkit::feed(
            &mut p,
            &mut at,
            Input::Register {
                mapping: Mapping {
                    event_id: gid(g),
                    sport: Sport::NBA,
                    tickers: t,
                    espn_event_id: "1".into(),
                    espn_team_ids: ["1".into(), "2".into()],
                    season: "s".into(),
                    membership_evidence: None,
                    both_p5: false,
                    complement_evidence: "f".into(),
                },
            },
        )
        .unwrap();
    }
    let mut feed = Feed::new(mk.iter().map(|m| m.ticker.clone()));
    let mut seq = 0u64;
    let mut sid = 1u64;
    let mut gen_top: Vec<u64> = vec![0; mk.len()];
    let mut ws_synced: Vec<bool> = vec![false; mk.len()];
    let mut quarantined: BTreeSet<usize> = BTreeSet::new();
    let mut conv = Convergence::default();
    let mut degraded: BTreeSet<usize> = BTreeSet::new(); // games
    let mut report = SoakReport::default();

    // ground truth
    let structural: BTreeSet<usize> = [3usize, 11].into_iter().collect();
    let mut corrupted_games: BTreeSet<usize> = BTreeSet::new();
    let first_genuine_gap = end_ms * 8 / 10;

    let pregame_until = 600_000i64;
    let mut heap: BinaryHeap<(Reverse<i64>, u64, Ev)> = BinaryHeap::new();
    let tie = std::cell::Cell::new(0u64);
    let push = |h: &mut BinaryHeap<(Reverse<i64>, u64, Ev)>, t: i64, e: Ev| {
        tie.set(tie.get() + 1);
        h.push((Reverse(t), tie.get(), e));
    };

    let snapshot_all =
        |feed: &mut Feed, mk: &[Mkt], sid: u64, seq: &mut u64, ws_synced: &mut Vec<bool>| {
            for (i, m) in mk.iter().enumerate() {
                *seq += 1;
                let ask = m.bid + m.spread;
                let outs = feed.on_message(&env(
                    json!({"type":"orderbook_snapshot","sid":sid,"seq":*seq,"msg":{
                "market_ticker": m.ticker, "yes_dollars_fp": [[px(m.bid), "100.00"]],
                "no_dollars_fp": [[px(100 - ask), "100.00"]]}}),
                ));
                for o in outs {
                    if let Out::Update(u) = o {
                        ws_synced[i] = u.synced;
                    }
                }
            }
        };
    snapshot_all(&mut feed, &mk, sid, &mut seq, &mut ws_synced);

    for g in 0..games {
        let t = ((g as i64) * 7) % 3_000;
        push(&mut heap, t, Ev::RestStart(g));
    }
    for i in 0..mk.len() {
        push(&mut heap, (rng.below(8_000)) as i64, Ev::WsMove(i));
    }
    push(&mut heap, 2_000, Ev::Refresh);
    push(&mut heap, first_genuine_gap, Ev::GenuineGap);
    push(&mut heap, end_ms * 9 / 10, Ev::GenuineGap);
    // one-market corruptions: ~2 per simulated hour, on random markets
    let n_corrupt = (sim_hours * 2.0).ceil() as i64;
    for k in 0..n_corrupt {
        // between the start of play and 70% of the run, before the first genuine gap
        let lo = 700_000i64;
        let t = lo + k * (end_ms * 7 / 10 - lo) / n_corrupt.max(1) + rng.below(30_000) as i64;
        push(
            &mut heap,
            t,
            Ev::Corrupt(rng.below(mk.len() as u64) as usize),
        );
    }

    // REST in flight: game -> (start ms, gens before, true book at start, latency)
    /// start ms, per-side stream generation at start, true books at start, latency ms, connection generation
    type RestRead = (i64, [u64; 2], [(i64, i64); 2], i64, u64);
    let mut rest_inflight: BTreeMap<usize, RestRead> = BTreeMap::new();
    let mut conn_gen = 0u64;
    let mut per_second: BTreeMap<i64, u64> = BTreeMap::new();
    let mut uncertain_checked = false;

    while let Some((Reverse(now), _, ev)) = heap.pop() {
        if now > end_ms {
            break;
        }
        report.simulated_ms = now;
        at = at.max(1_000_000 + now);
        // the engine's view of the sports state: pregame, then in game
        let in_game = now >= pregame_until;
        match ev {
            Ev::WsMove(i) => {
                let g = mk[i].game;
                // genuine-gap windows are handled separately; a quarantined market streams nothing useful
                let big = rng.below(2_000) == 0; // a burst of 300 moves on one game inside one second
                let moves = if big { 300 } else { 1 };
                let mut msgs = 0u64;
                for _ in 0..moves {
                    let m = &mut mk[i];
                    let old_bid = m.bid;
                    let step = rng.below(5) as i64 - 2;
                    m.bid = (m.bid + step).clamp(30, 62);
                    if m.bid == old_bid {
                        continue;
                    }
                    let (nb, ob, ns, os) = (
                        m.bid,
                        old_bid,
                        100 - (m.bid + m.spread),
                        100 - (old_bid + m.spread),
                    );
                    let ticker = m.ticker.clone();
                    let batch = [
                        ("yes", nb, "10.00"),
                        ("yes", ob, "-10.00"),
                        ("no", ns, "10.00"),
                        ("no", os, "-10.00"),
                    ];
                    for (side, price, d) in batch {
                        seq += 1;
                        msgs += 1;
                        let outs = feed.on_message(&env(json!({"type":"orderbook_delta","sid":sid,"seq":seq,"msg":{
                            "market_ticker": ticker, "price_dollars": px(price), "delta_fp": d, "side": side, "ts_ms": now}})));
                        for o in outs {
                            if let Out::Malformed { .. } = &o {
                                // only the injected corruption may ever be malformed
                                assert!(
                                    quarantined.contains(&i),
                                    "simulator produced a malformed delta"
                                );
                            }
                            if let Out::Update(u) = o {
                                if u.top_changed && u.synced {
                                    gen_top[i] += 1;
                                }
                                if let (Some(b), Some(a)) = (u.bid_cc, u.ask_cc)
                                    && u.synced
                                    && u.top_changed
                                    && let Some((bc, ac, _)) = cents_conservative(b, a)
                                    && in_game
                                    && !quarantined.contains(&i)
                                    && !degraded.contains(&g)
                                {
                                    at += 1;
                                    let inp = ws_quote_input(&gid(g), mk[i].side, bc, ac, at, at);
                                    p.feed(at, inp, Instant::now()).unwrap();
                                    report.quotes_fed += 1;
                                }
                            }
                        }
                    }
                }
                report.ws_messages += msgs;
                *per_second.entry(now / 1000).or_default() += msgs;
                // next move for this market (~0.11/s mean)
                // pregame books are quiet; in game a market's top moves every 0.3-3 s
                let gap = if in_game {
                    300 + rng.below(2_700) as i64
                } else {
                    2_000 + rng.below(14_000) as i64
                };
                push(&mut heap, now + gap, Ev::WsMove(i));
            }
            Ev::Refresh => {
                for g in 0..games {
                    at += 1;
                    let st = if in_game { "in" } else { "pre" };
                    let (per, clk) = if in_game { (1, 600) } else { (0, 0) };
                    p.feed(
                        at,
                        testkit::sports(&gid(g), st, per, clk, at),
                        Instant::now(),
                    )
                    .unwrap();
                    // ws_refresh: re-feed an unchanged, synchronized book on schedule
                    for side in 0..2 {
                        let i = g * 2 + side;
                        if ws_synced[i] && !quarantined.contains(&i) && !degraded.contains(&g) {
                            let b = feed.book(&mk[i].ticker).unwrap();
                            if let (Some(bb), Some(aa)) = (b.best_yes_bid(), b.best_yes_ask())
                                && let Some((bc, ac, _)) = cents_conservative(bb, aa)
                            {
                                at += 1;
                                p.feed(
                                    at,
                                    ws_quote_input(&gid(g), side, bc, ac, at, at),
                                    Instant::now(),
                                )
                                .unwrap();
                            }
                        }
                    }
                }
                push(&mut heap, now + 2_000, Ev::Refresh);
            }
            Ev::RestStart(g) => {
                // REST read begins: capture the stream's per-market generation (the supervisor does
                // this when the job is created) and the true book at the read instant
                let a = g * 2;
                let gens = [gen_top[a], gen_top[a + 1]];
                let truth = [
                    (mk[a].bid, mk[a].bid + mk[a].spread),
                    (mk[a + 1].bid, mk[a + 1].bid + mk[a + 1].spread),
                ];
                // latency: 15-40 ms; 1 in 120 reads stalls for 3 s (REST_STALLS), 1 in 300 is slow
                let mut lat = 15 + rng.below(25) as i64;
                if rng.below(120) == 0 {
                    lat = 3_000;
                } else if rng.below(300) == 0 {
                    lat = 800;
                }
                rest_inflight.insert(g, (now, gens, truth, lat, conn_gen));
                push(&mut heap, now + lat, Ev::RestEnd(g));
            }
            Ev::RestEnd(g) => {
                let Some((start, gens, truth, lat, cg)) = rest_inflight.remove(&g) else {
                    continue;
                };
                let _ = start;
                let a = g * 2;
                for side in 0..2 {
                    let i = a + side;
                    if !ws_synced[i] || quarantined.contains(&i) {
                        continue; // the supervisor compares only synchronized stream books
                    }
                    let Some(b) = feed.book(&mk[i].ticker) else {
                        continue;
                    };
                    let (Some(bb), Some(aa)) = (b.best_yes_bid(), b.best_yes_ask()) else {
                        continue;
                    };
                    let Some((wb, wa, _)) = cents_conservative(bb, aa) else {
                        continue;
                    };
                    // REST content = the true book at read start, +-noise (<=2c), or structurally
                    // wide for the injected bad games
                    let n = (rng.below(5) as i64 - 2).clamp(-2, 2);
                    let (mut rb, mut ra) = (truth[side].0 + n, truth[side].1 - n);
                    if structural.contains(&g) && in_game {
                        rb -= 12;
                        ra += 12;
                    }
                    let rest_ok = (lat as u64) <= REST_MAX_COMPARABLE_MS;
                    let sample = Convergence::classify(
                        in_game,
                        gens[side],
                        gen_top[i],
                        cg == conn_gen,
                        rest_ok,
                        (wb, wa),
                        (rb.clamp(1, 99) as u16, ra.clamp(1, 99) as u16),
                    );
                    report.rest_samples += 1;
                    match sample {
                        Sample::SkippedMovingMarket => report.skipped_moving += 1,
                        Sample::SkippedRestInvalid => report.skipped_rest_invalid += 1,
                        Sample::Match => report.matched += 1,
                        Sample::InGameMismatch => report.quiet_mismatch_in_game += 1,
                        _ => {}
                    }
                    let v = conv.observe(&gid(g), sample, now);
                    let live = false;
                    let r = respond(v, live);
                    if r.reconnect_socket {
                        report.convergence_reconnects += 1;
                    }
                    if v == Verdict::Degraded && degraded.insert(g) {
                        if structural.contains(&g) {
                            report.true_degradations += 1;
                        } else {
                            report.false_degradations += 1;
                        }
                        if r.block_entry {
                            at += 1;
                            p.feed(
                                at,
                                Input::GameHistoryUncertain {
                                    event_id: gid(g),
                                    reason: "WS_REST_CONVERGENCE_MISMATCH".into(),
                                },
                                Instant::now(),
                            )
                            .unwrap();
                        }
                    }
                    if v == Verdict::Recovered {
                        degraded.remove(&g);
                    }
                }
                // a degraded or quarantined game is fed from REST on its own cadence
                if degraded.contains(&g)
                    || quarantined.contains(&(a))
                    || quarantined.contains(&(a + 1))
                {
                    for (side, (b, k)) in truth.iter().enumerate() {
                        at += 1;
                        p.feed(
                            at,
                            ws_quote_input(&gid(g), side, *b as u16, *k as u16, at, at),
                            Instant::now(),
                        )
                        .unwrap();
                    }
                }
                let next = if in_game { 3_000 } else { 10_000 };
                push(&mut heap, now + next, Ev::RestStart(g));
            }
            Ev::Corrupt(i) => {
                if quarantined.contains(&i) || now >= first_genuine_gap || !in_game {
                    continue;
                }
                let g = mk[i].game;
                seq += 1;
                let outs = feed.on_message(&env(json!({"type":"orderbook_delta","sid":sid,"seq":seq,"msg":{
                    "market_ticker": mk[i].ticker, "price_dollars": px(mk[i].bid), "delta_fp": "-9999.00",
                    "side": "yes", "ts_ms": now}})));
                for o in outs {
                    if let Out::Malformed {
                        ticker: Some(_), ..
                    } = o
                    {
                        report.market_corruptions += 1;
                        quarantined.insert(i);
                        ws_synced[i] = false;
                        corrupted_games.insert(g);
                        let r = respond_market_fault(in_game, false, false);
                        assert!(!r.reconnect_socket);
                        if r.block_entry {
                            at += 1;
                            p.feed(
                                at,
                                Input::GameHistoryUncertain {
                                    event_id: gid(g),
                                    reason: "WS_LOCAL_BOOK_CORRUPTION".into(),
                                },
                                Instant::now(),
                            )
                            .unwrap();
                        }
                    }
                }
            }
            Ev::GenuineGap => {
                // a real sequence gap: connection-level, every market uncertain, rebuilt from snapshots
                if !uncertain_checked {
                    uncertain_checked = true;
                    // before the first genuine gap: every blocked game must be explained by a real fault
                    let blocked: BTreeSet<usize> = (0..games)
                        .filter(|g| {
                            p.engine().games[&gid(*g)]
                                .blocker
                                .as_deref()
                                .is_some_and(|b| b.starts_with("FIRST78_HISTORY_UNCERTAIN"))
                        })
                        .collect();
                    let justified: BTreeSet<usize> =
                        structural.union(&corrupted_games).copied().collect();
                    report.unjustified_uncertain_before_first_genuine_gap =
                        blocked.difference(&justified).count() as u64;
                    report.justified_uncertain_games =
                        blocked.intersection(&justified).count() as u64;
                }
                seq += 5; // skipped messages
                seq += 1;
                let outs = feed.on_message(&env(json!({"type":"orderbook_delta","sid":sid,"seq":seq,"msg":{
                    "market_ticker": mk[0].ticker, "price_dollars": px(mk[0].bid), "delta_fp": "1.00",
                    "side": "yes", "ts_ms": now}})));
                let gap = outs.iter().any(|o| matches!(o, Out::Gap { .. }));
                assert!(gap, "the injected sequence gap must be detected");
                report.genuine_gap_reconnects += 1;
                at += 1;
                p.feed(
                    at,
                    Input::Gap {
                        reason: "WS_GAP".into(),
                    },
                    Instant::now(),
                )
                .unwrap();
                // reconnect: fresh sid, fresh snapshots
                conn_gen += 1;
                feed.reconnect();
                sid += 1;
                seq = 0;
                quarantined.clear();
                for s in ws_synced.iter_mut() {
                    *s = false;
                }
                snapshot_all(&mut feed, &mk, sid, &mut seq, &mut ws_synced);
                for g in gen_top.iter_mut() {
                    *g += 1; // a new connection is never "the same observation"
                }
            }
        }
    }
    // never starved: every message was applied (the supervisor's channel is bounded at 200k and its
    // socket thread counts drops; the soak applies synchronously, so nothing can be dropped here)
    report.dropped_messages = 0;
    report.max_burst_msgs_per_s = per_second.values().copied().max().unwrap_or(0);
    let snap = p.metrics.snapshot();
    report.decision_p99_us = snap["decision"]["p99_ms"].as_f64().unwrap_or(0.0) * 1000.0;
    let _ = (Kind::Delta, Sync::Synced);
    report
}

#[test]
fn soak_20_simulated_minutes_has_no_false_degradation_no_convergence_reconnect_and_no_unjustified_block()
 {
    let r = soak(1.0 / 3.0, 7);
    println!("SOAK {r:?}");
    assert!(r.ws_messages > 10_000 && r.rest_samples > 1_000, "{r:?}");
    assert_eq!(r.false_degradations, 0, "{r:?}");
    assert_eq!(r.convergence_reconnects, 0, "{r:?}");
    assert_eq!(r.unjustified_uncertain_before_first_genuine_gap, 0, "{r:?}");
    assert!(
        r.skipped_moving > 0,
        "moving-market samples must have occurred: {r:?}"
    );
    assert!(
        r.skipped_rest_invalid > 0,
        "stalled REST reads must have occurred: {r:?}"
    );
}

/// Hours of simulated trading: `cargo test --release -p momento-nba-001 soak_long -- --ignored --nocapture`.
#[test]
#[ignore]
fn soak_long() {
    let hours: f64 = std::env::var("SOAK_HOURS")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(6.0);
    let t = Instant::now();
    let r = soak(hours, 20_261_004);
    println!(
        "SOAK_LONG hours={hours} wall_s={:.1} {r:?}",
        t.elapsed().as_secs_f64()
    );
    assert_eq!(r.false_degradations, 0, "{r:?}");
    assert_eq!(r.convergence_reconnects, 0, "{r:?}");
    assert_eq!(r.unjustified_uncertain_before_first_genuine_gap, 0, "{r:?}");
    assert_eq!(
        r.true_degradations, 2,
        "both structurally bad markets (and only they) degrade: {r:?}"
    );
    assert!(r.genuine_gap_reconnects >= 2);
}
