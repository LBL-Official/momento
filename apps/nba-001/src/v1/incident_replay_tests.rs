//! Deterministic replay of the 2026-10-04 incident: the preserved WS tape (top-of-book changes with the
//! ESPN state of the moment) of GSW@LAC and UTA@DEN, from two minutes before tip-off to the final
//! buzzer, through the real reducer and WAL pipeline exactly as the supervisor feeds it (stream
//! quotes through `cents_conservative`/`ws_quote_input`, a 2 s refresh of unchanged books, sports and
//! account snapshots). Both games produced a FIRST79 signal in Q3.
//!
//! WITH the fix nothing invalidates the games, so both first touches are admitted. WITH the defect
//! (the false reconnect becomes a global `Gap` early in the game) neither can trade.
//! Evidence class: SIMULATED (no fills): this proves eligibility, not P&L.

use std::collections::BTreeMap;
use std::io::Read;
use std::time::Instant;

use momento_strategy_nba::live_v1::{Input, Mapping, Sport};

use crate::v1::testkit::{self, Rests};
use crate::v1::wsauth::{cents_conservative, ws_quote_input};

struct Row {
    t: i64,
    game: String,
    side: usize,
    bid_cc: i64,
    ask_cc: i64,
    status: String,
    period: u8,
    clock: u16,
}

fn rows() -> Vec<Row> {
    let gz = include_bytes!("testdata/incident_2026-10-04_gswlac_utaden_ws_tape.csv.gz");
    let mut s = String::new();
    flate2::read::GzDecoder::new(&gz[..])
        .read_to_string(&mut s)
        .unwrap();
    s.lines()
        .filter(|l| !l.is_empty())
        .map(|l| {
            let f: Vec<&str> = l.split(',').collect();
            Row {
                t: f[0].parse().unwrap(),
                game: f[1].into(),
                side: f[2].parse().unwrap(),
                bid_cc: f[3].parse().unwrap(),
                ask_cc: f[4].parse().unwrap(),
                status: f[5].into(),
                period: f[6].parse().unwrap(),
                clock: f[7].parse().unwrap(),
            }
        })
        .collect()
}

/// admitted?, selected side, entry price, period/clock of the touch, blocker
type GameOutcome = (
    bool,
    Option<usize>,
    Option<u16>,
    Option<(u8, u16)>,
    Option<String>,
);

#[derive(Debug)]
struct Outcome {
    /// game -> (admitted?, selected side, entry price, period/clock of the touch, blocker)
    games: BTreeMap<String, GameOutcome>,
    engine_digest: String,
}

/// `gap_after_inplay_ms`: Some(x) injects the defect's global Gap x ms after the first in-game row.
fn replay(gap_after_inplay_ms: Option<i64>) -> Outcome {
    let rows = rows();
    let dir = testkit::tmp("incident_replay");
    let mut p: crate::v1::pipeline::Pipeline<Rests> = testkit::open(&dir, 1);
    let mut at = rows[0].t - 10_000;
    let mut last_book: BTreeMap<(String, usize), (u16, u16)> = BTreeMap::new();
    let mut last_sports: BTreeMap<String, (String, u8, u16)> = BTreeMap::new();
    let mut last_refresh = 0i64;
    let mut last_account = 0i64;
    let mut gap_at: Option<i64> = None;
    let mut gap_done = false;
    // the defect's false reconnect became a GLOBAL gap while both games were in play
    if let Some(d) = gap_after_inplay_ms {
        let mut first_in: BTreeMap<String, i64> = BTreeMap::new();
        for r in rows.iter().filter(|r| r.status == "in") {
            first_in.entry(r.game.clone()).or_insert(r.t);
        }
        gap_at = first_in.values().max().map(|t| t + d);
    }
    let games: Vec<String> = ["26OCT04GSWLAC", "26OCT04UTADEN"]
        .map(String::from)
        .to_vec();
    let id = |g: &str| format!("KXNBAGAME-{g}");
    for g in &games {
        testkit::feed(
            &mut p,
            &mut at,
            Input::Register {
                mapping: Mapping {
                    event_id: id(g),
                    sport: Sport::NBA,
                    tickers: testkit::tickers(&id(g)),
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
    // ESPN reported both games pregame before tip-off. The tape's status column is the ENGINE's own
    // view, which the defect had already reset for GSW@LAC, so the pregame state is seeded here.
    for g in &games {
        last_sports.insert(g.clone(), ("pre".to_string(), 0, 0));
    }
    let mut touch: BTreeMap<String, (u8, u16)> = BTreeMap::new();
    let mut dbg: BTreeMap<String, String> = BTreeMap::new();
    let mut prevq: BTreeMap<String, Vec<Option<i64>>> = BTreeMap::new();
    for r in &rows {
        // keep the engine clock monotone and in step with the tape
        // The supervisor's housekeeping runs through silent stretches too (halftime, timeouts):
        // account every 30 s, a 2 s refresh of every unchanged synchronized book and ESPN state.
        let mut next = if last_refresh == 0 {
            r.t
        } else {
            last_refresh + 2_000
        };
        while next <= r.t {
            last_refresh = next;
            at = at.max(next);
            if next - last_account >= 30_000 {
                last_account = next;
                testkit::feed(
                    &mut p,
                    &mut at,
                    Input::Account {
                        clean: true,
                        cash_centicents: 575_682,
                        equity_cents: 5_797,
                        snapshot_id: "s".into(),
                        observed_ms: next,
                    },
                )
                .unwrap();
            }
            for ((g, side), (b, a)) in last_book.clone() {
                at += 1;
                let inp = ws_quote_input(&id(&g), side, b, a, at, at);
                let _ = p.feed(at, inp, Instant::now());
            }
            for (g, (s, per, clk)) in last_sports.clone() {
                at += 1;
                let _ = p.feed(
                    at,
                    testkit::sports(&id(&g), &s, per, clk, at),
                    Instant::now(),
                );
            }
            next += 2_000;
        }
        at = at.max(r.t);
        // ESPN state: on change, and refreshed every 2 s like the poller keeps it fresh
        let key = r.game.clone();
        let st = (r.status.clone(), r.period, r.clock);
        let changed = !r.status.is_empty() && last_sports.get(&key) != Some(&st);
        if changed {
            last_sports.insert(key.clone(), st.clone());
            let t = at.max(r.t);
            at = t;
            let _ = p.feed(
                t,
                testkit::sports(&id(&r.game), &r.status, r.period, r.clock, t),
                Instant::now(),
            );
        }
        if let Some(g_at) = gap_at
            && !gap_done
            && r.t >= g_at
        {
            gap_done = true;
            at = at.max(r.t);
            p.feed(
                at,
                Input::Gap {
                    reason: "WS_MALFORMED".into(),
                },
                Instant::now(),
            )
            .unwrap();
        }
        // the stream quote
        if let Some((bc, ac, _)) = cents_conservative(r.bid_cc, r.ask_cc) {
            last_book.insert((r.game.clone(), r.side), (bc, ac));
            at = at.max(r.t);
            let inp = ws_quote_input(&id(&r.game), r.side, bc, ac, r.t, at);
            let _ = p.feed(at, inp, Instant::now());
        }
        for g in &games {
            if std::env::var("REPLAY_DEBUG").is_ok() {
                let gm = &p.engine().games[&id(g)];
                let curq: Vec<Option<i64>> = gm
                    .quotes
                    .iter()
                    .map(|q| q.as_ref().map(|q| q.receive_ms))
                    .collect();
                let sig = format!(
                    "{} hist={} pre={} blk={:?}",
                    g, gm.history_complete, gm.pregame_ready, gm.blocker
                );
                if dbg.get(g) != Some(&sig) {
                    eprintln!(
                        "t={} p{} c{} {} | {} | at={} last_refresh={} q={:?} prev_row_q={:?}",
                        r.t,
                        r.period,
                        r.clock,
                        r.status,
                        sig,
                        at,
                        last_refresh,
                        gm.quotes
                            .iter()
                            .map(|q| q.as_ref().map(|q| q.receive_ms))
                            .collect::<Vec<_>>(),
                        prevq.get(g)
                    );
                    dbg.insert(g.clone(), sig);
                }
                prevq.insert(g.clone(), curq);
            }
            if !touch.contains_key(g)
                && p.engine().games[&id(g)].first_touch.is_some()
                && let Some(sp) = last_sports.get(g)
            {
                touch.insert(g.clone(), (sp.1, sp.2));
            }
        }
    }
    let mut out = BTreeMap::new();
    for g in &games {
        let gm = &p.engine().games[&id(g)];
        let order = gm.trade.as_ref().and_then(|t| t.book.orders.first());
        out.insert(
            g.clone(),
            (
                gm.trade.is_some(),
                gm.trade.as_ref().map(|t| t.selected),
                order.map(|o| o.spec.price_cents),
                touch.get(g).copied(),
                gm.blocker.clone(),
            ),
        );
    }
    let digest = {
        use sha2::{Digest, Sha256};
        format!(
            "{:x}",
            Sha256::digest(serde_json::to_vec(p.engine()).unwrap())
        )
    };
    Outcome {
        games: out,
        engine_digest: digest,
    }
}

#[test]
#[ignore = "slow on a laptop (71k rows, real fsync per action): run with --ignored; fast on tmpfs"]
fn the_fixed_system_admits_both_q3_first_touches_of_the_incident_and_is_deterministic() {
    let a = replay(None);
    let b = replay(None);
    println!("INCIDENT_REPLAY_FIXED {a:?}");
    assert_eq!(a.engine_digest, b.engine_digest, "deterministic replay");
    let gsw = &a.games["26OCT04GSWLAC"];
    let uta = &a.games["26OCT04UTADEN"];
    // GSW@LAC: the touch was LAC (side 1) in period 3; UTA@DEN: side 0 in period 3
    assert!(
        gsw.0 && gsw.1 == Some(1) && gsw.3.is_some_and(|(p, _)| p == 3),
        "{gsw:?}"
    );
    assert!(
        uta.0 && uta.1 == Some(0) && uta.3.is_some_and(|(p, _)| p == 3),
        "{uta:?}"
    );
    for v in [gsw, uta] {
        let px = v.2.expect("entry order");
        assert!(
            (77..=83).contains(&px),
            "entry joins the best bid inside 77-83: {px}"
        );
    }
}

#[test]
#[ignore = "slow on a laptop (71k rows, real fsync per action): run with --ignored; fast on tmpfs"]
fn with_the_defect_the_same_tape_blocks_both_games() {
    // the false reconnect arrived early in the first period and was treated as a global gap
    let a = replay(Some(120_000));
    println!("INCIDENT_REPLAY_DEFECT {a:?}");
    for (g, v) in &a.games {
        assert!(!v.0, "{g}: no trade after the false gap");
        assert!(
            v.4.as_deref()
                .is_some_and(|b| b.starts_with("FIRST79_HISTORY_UNCERTAIN")),
            "{g}: {v:?}"
        );
    }
}
