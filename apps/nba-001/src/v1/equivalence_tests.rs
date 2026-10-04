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
