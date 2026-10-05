//! Software-path benchmark for the NBA fast path. `cargo test --release -p momento-nba-001 bench -- --ignored --nocapture`
//! prints one `BENCH {json}` line per measurement. This measures software overhead on a synthetic
//! stream, not strategy profitability and not network round trips (the order boundary is a no-I/O
//! stand-in; real send+ACK time is a Kalshi round trip and is reported separately by the supervisor).

use std::time::Instant;

use momento_kalshi::WsEnvelope;
use momento_strategy_nba::live_v1::{Input, Mapping, Sport};

use super::testkit::{self, Rests};
use super::ws_book::Feed;

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        // xorshift64*: deterministic, allocation-free
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }
}

fn pct(v: &mut [u64], p: f64) -> u64 {
    v.sort_unstable();
    v[((v.len() - 1) as f64 * p).round() as usize]
}

fn summary(name: &str, mut ns: Vec<u64>, extra: serde_json::Value) {
    let n = ns.len();
    let total: u64 = ns.iter().sum();
    let max = *ns.iter().max().unwrap_or(&0);
    let p50 = pct(&mut ns, 0.5);
    let p95 = pct(&mut ns, 0.95);
    let p99 = pct(&mut ns, 0.99);
    println!(
        "BENCH {}",
        serde_json::json!({
            "bench": name, "impl": "NBA", "count": n,
            "p50_us": p50 as f64 / 1000.0, "p95_us": p95 as f64 / 1000.0,
            "p99_us": p99 as f64 / 1000.0, "max_us": max as f64 / 1000.0,
            "events_per_sec_single_thread": if total > 0 { n as f64 / (total as f64 / 1e9) } else { 0.0 },
            "extra": extra,
        })
    );
}

/// The shared synthetic book stream: `markets` snapshots of `depth` levels per side, then
/// `deltas` deterministic level changes. Returned as raw JSON text so parsing is part of the cost.
pub fn synthetic_stream(markets: usize, depth: usize, deltas: usize) -> (Vec<String>, Vec<String>) {
    let tickers: Vec<String> = (0..markets)
        .map(|i| {
            format!(
                "KXNBAGAME-26OCT03G{i:03}-{}",
                if i % 2 == 0 { "A" } else { "B" }
            )
        })
        .collect();
    let mut msgs = Vec::new();
    let mut seq = 0u64;
    for t in &tickers {
        seq += 1;
        let levels = |lo: usize| -> String {
            (0..depth)
                .map(|k| format!("[\"0.{:04}\",\"{}.00\"]", (lo + k) * 100, 10 + k))
                .collect::<Vec<_>>()
                .join(",")
        };
        msgs.push(format!(
            "{{\"type\":\"orderbook_snapshot\",\"sid\":1,\"seq\":{seq},\"msg\":{{\"market_ticker\":\"{t}\",\"market_id\":\"m\",\"yes_dollars_fp\":[{}],\"no_dollars_fp\":[{}]}}}}",
            levels(10), levels(10)
        ));
    }
    let mut rng = Rng(0x9E37_79B9_7F4A_7C15);
    for _ in 0..deltas {
        seq += 1;
        let t = &tickers[(rng.next() % markets as u64) as usize];
        let side = if rng.next().is_multiple_of(2) {
            "yes"
        } else {
            "no"
        };
        // only touch levels that exist (10..10+depth cents) so quantities never go negative
        let price = (10 + (rng.next() % depth as u64)) * 100;
        msgs.push(format!(
            "{{\"type\":\"orderbook_delta\",\"sid\":1,\"seq\":{seq},\"msg\":{{\"market_ticker\":\"{t}\",\"market_id\":\"m\",\"price_dollars\":\"0.{price:04}\",\"delta_fp\":\"1.00\",\"side\":\"{side}\",\"ts_ms\":1}}}}"
        ));
    }
    (tickers, msgs)
}

#[test]
#[ignore]
fn bench_stream_decode_to_canonical_book() {
    let (tickers, msgs) = synthetic_stream(54, 60, 200_000);
    let mut feed = Feed::new(tickers);
    let mut ns = Vec::with_capacity(msgs.len());
    let wall = Instant::now();
    for m in &msgs {
        let t = Instant::now();
        let env: WsEnvelope = serde_json::from_str(m).unwrap();
        let _ = feed.on_message(&env);
        ns.push(t.elapsed().as_nanos() as u64);
    }
    let elapsed = wall.elapsed();
    summary(
        "ws_text_to_canonical_book",
        ns,
        serde_json::json!({"markets": 54, "depth_per_side": 60, "messages": msgs.len(), "wall_s": elapsed.as_secs_f64(), "gaps": feed.stats.gaps, "synced": feed.synced_count()}),
    );
    assert_eq!(feed.stats.gaps, 0);
}

fn big_policy() -> momento_strategy_nba::live_v1::Policy {
    let mut p = testkit::policy();
    p.max_filled_trades_per_session = 100_000;
    p.lanes.portfolio_capacity_units = 300_000;
    p
}

#[test]
#[ignore]
fn bench_reducer_and_wal_for_book_events() {
    // quote events that change nothing economically: the cost of "book event -> committed state"
    let dir = testkit::tmp("bench-q");
    let mut p: super::pipeline::Pipeline<Rests> = super::pipeline::Pipeline::open(
        &dir,
        momento_strategy_nba::live_v1::Engine::new(big_policy(), 0).unwrap(),
        "cfg",
        Rests,
        false,
        4096,
        1,
    )
    .unwrap();
    let mut at = 1_000i64;
    let g = "g0";
    testkit::feed(
        &mut p,
        &mut at,
        Input::Register {
            mapping: Mapping {
                event_id: g.into(),
                sport: Sport::NBA,
                tickers: testkit::tickers(g),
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
    let t = at;
    testkit::feed(&mut p, &mut at, testkit::sports(g, "pre", 0, 0, t)).unwrap();
    let mut ns = Vec::new();
    for i in 0..5_000i64 {
        let t = at + 1;
        let started = Instant::now();
        testkit::feed(
            &mut p,
            &mut at,
            testkit::quote(
                g,
                (i % 2) as usize,
                50 + (i % 5) as u16,
                52 + (i % 5) as u16,
                t,
            ),
        )
        .unwrap();
        ns.push(started.elapsed().as_nanos() as u64);
    }
    summary(
        "book_event_to_committed_state_market_row",
        ns,
        serde_json::json!({"events": 5000, "includes": "reducer + WAL append (fsync grouped for pure market rows, at most 1 s)"}),
    );
}

#[test]
#[ignore]
fn bench_book_event_to_order_boundary() {
    // A pipeline can hold 8 concurrent trades (collateral), so run 25 independent pipelines of 8.
    let mut ns = Vec::new();
    let mut stage: Vec<serde_json::Value> = Vec::new();
    for round in 0..25 {
        let dir = testkit::tmp(&format!("bench-o{round}"));
        let mut p: super::pipeline::Pipeline<Rests> = super::pipeline::Pipeline::open(
            &dir,
            momento_strategy_nba::live_v1::Engine::new(big_policy(), 0).unwrap(),
            "cfg",
            Rests,
            false,
            4096,
            1,
        )
        .unwrap();
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 2_000_000_000,
                equity_cents: 20_000_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        for n in 0..8 {
            let g = format!("game{n:03}");
            testkit::feed(
                &mut p,
                &mut at,
                Input::Register {
                    mapping: Mapping {
                        event_id: g.clone(),
                        sport: Sport::NBA,
                        tickers: testkit::tickers(&g),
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
            let t = at + 1;
            testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 50, 52, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 48, 50, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::sports(&g, "in", 3, 700, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 20, 22, t)).unwrap();
            let t = at + 1;
            let started = Instant::now();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 78, 80, t)).unwrap();
            ns.push(started.elapsed().as_nanos() as u64);
            assert!(
                p.engine().games[&g].trade.is_some(),
                "entry admitted: {:?}",
                p.engine().games[&g].blocker
            );
        }
        stage.push(p.metrics.snapshot());
    }
    let med = |key: &str| -> f64 {
        let mut v: Vec<f64> = stage
            .iter()
            .filter_map(|m| m[key]["p50_ms"].as_f64())
            .collect();
        v.sort_by(|a, b| a.partial_cmp(b).unwrap());
        v[v.len() / 2]
    };
    summary(
        "book_event_to_order_boundary_returned",
        ns,
        serde_json::json!({
            "includes": "reducer decision + admission/risk + WAL commit (fsync) + durable outbox intent + boundary call (no-I/O stand-in)",
            "stage_p50_ms_median_over_25_pipelines": {"decision": med("decision"), "durable_commit": med("durable_commit"), "signal_to_durable_intent": med("signal_to_durable_intent"), "intent_to_boundary": med("intent_to_boundary"), "event_to_send": med("event_to_send")},
        }),
    );
}

#[test]
#[ignore]
fn bench_hedge_trigger_event_to_first_action() {
    // entry fills, then the opponent mid reaches 36c: book event -> hedge decision -> durable intent -> boundary.
    let mut ns = Vec::new();
    let mut stage: Vec<serde_json::Value> = Vec::new();
    for round in 0..25 {
        let dir = testkit::tmp(&format!("bench-h{round}"));
        let mut p: super::pipeline::Pipeline<Rests> = super::pipeline::Pipeline::open(
            &dir,
            momento_strategy_nba::live_v1::Engine::new(big_policy(), 0).unwrap(),
            "cfg",
            Rests,
            false,
            4096,
            1,
        )
        .unwrap();
        let mut at = 1_000i64;
        testkit::feed(
            &mut p,
            &mut at,
            Input::Account {
                clean: true,
                cash_centicents: 2_000_000_000,
                equity_cents: 20_000_000,
                snapshot_id: "s".into(),
                observed_ms: 1_001,
            },
        )
        .unwrap();
        for n in 0..8 {
            let g = format!("game{n:03}");
            testkit::feed(
                &mut p,
                &mut at,
                Input::Register {
                    mapping: Mapping {
                        event_id: g.clone(),
                        sport: Sport::NBA,
                        tickers: testkit::tickers(&g),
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
            let t = at + 1;
            testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 50, 52, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 48, 50, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::sports(&g, "in", 3, 700, t)).unwrap();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 20, 22, t)).unwrap();
            let t = at + 1;
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 78, 80, t)).unwrap();
            let (cid, cnt) = {
                let o = &p.engine().games[&g].trade.as_ref().unwrap().book.orders[0];
                (o.spec.client_order_id.clone(), o.spec.count)
            };
            testkit::fill(&mut p, &mut at, g.as_str(), &cid, "f1", cnt, 78, 0);
            let t = at + 1;
            let started = Instant::now();
            testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 35, 37, t)).unwrap();
            ns.push(started.elapsed().as_nanos() as u64);
            assert!(
                p.engine().games[&g]
                    .trade
                    .as_ref()
                    .is_some_and(|t| t.hedge_trigger_ms.is_some()),
                "hedge trigger recorded"
            );
        }
        stage.push(p.metrics.snapshot());
    }
    let med = |key: &str| -> f64 {
        let mut v: Vec<f64> = stage
            .iter()
            .filter_map(|m| m[key]["p50_ms"].as_f64())
            .collect();
        v.sort_by(|a, b| a.partial_cmp(b).unwrap());
        v.get(v.len() / 2).copied().unwrap_or(f64::NAN)
    };
    summary(
        "hedge_trigger_event_to_first_action_returned",
        ns,
        serde_json::json!({
            "includes": "reducer hedge decision + WAL commit (fsync) + durable intent + boundary call (no-I/O stand-in)",
            "stage_p50_ms_median_over_25_pipelines": {"hedge_trigger_to_first_action": med("hedge_trigger_to_first_action"), "durable_commit": med("durable_commit")},
        }),
    );
}

/// Production-sized pipeline: `games` registered games (pregame, both books set), optional real disk
/// via BENCH_DIR (default: the temp dir, which is tmpfs on the builder, so fsync is free there).
fn sized_pipeline(tag: &str, games: usize) -> (super::pipeline::Pipeline<Rests>, i64) {
    let dir = match std::env::var("BENCH_DIR") {
        Ok(d) => {
            let p = std::path::PathBuf::from(d).join(format!("{tag}-{}", std::process::id()));
            std::fs::create_dir_all(&p).unwrap();
            p
        }
        Err(_) => testkit::tmp(tag),
    };
    let mut p: super::pipeline::Pipeline<Rests> = super::pipeline::Pipeline::open(
        &dir,
        momento_strategy_nba::live_v1::Engine::new(big_policy(), 0).unwrap(),
        "cfg",
        Rests,
        false,
        4096,
        1,
    )
    .unwrap();
    let mut at = 1_000i64;
    testkit::feed(
        &mut p,
        &mut at,
        Input::Account {
            clean: true,
            cash_centicents: 2_000_000_000,
            equity_cents: 20_000_000,
            snapshot_id: "s".into(),
            observed_ms: 1_001,
        },
    )
    .unwrap();
    for n in 0..games {
        let g = format!("KXNBAGAME-26OCT04GAME{n:03}");
        testkit::feed(
            &mut p,
            &mut at,
            Input::Register {
                mapping: Mapping {
                    event_id: g.clone(),
                    sport: Sport::NBA,
                    tickers: testkit::tickers(&g),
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
        let t = at + 1;
        testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 50, 52, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 48, 50, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::sports(&g, "pre", 0, 0, t)).unwrap();
    }
    (p, at)
}

#[test]
#[ignore]
fn bench_no_action_book_event() {
    // The overwhelmingly common event: a book update that crosses no boundary, 23 games registered.
    let (mut p, mut at) = sized_pipeline("bench-na", 23);
    let mut ns = Vec::new();
    for i in 0..3000u32 {
        let g = format!("KXNBAGAME-26OCT04GAME{:03}", i % 23);
        let t = at + 1;
        let bid = 50 + (i % 3) as u16;
        let started = Instant::now();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, bid, bid + 2, t)).unwrap();
        ns.push(started.elapsed().as_nanos() as u64);
    }
    summary(
        "no_action_book_event",
        ns,
        serde_json::json!({"games": 23, "includes": "full pipeline feed: clone+reduce+encode+hash+WAL write (fsync only when due)"}),
    );
}

#[test]
#[ignore]
fn bench_stage_costs() {
    let (p, _) = sized_pipeline("bench-st", 23);
    let e = p.engine().clone();
    let reps = 2000;
    let time = |f: &mut dyn FnMut()| -> f64 {
        let t = Instant::now();
        for _ in 0..reps {
            f();
        }
        t.elapsed().as_nanos() as f64 / reps as f64 / 1000.0
    };
    let c = time(&mut || {
        std::hint::black_box(e.clone());
    });
    let s = time(&mut || {
        std::hint::black_box(serde_json::to_vec(&e).unwrap());
    });
    println!(
        "BENCH {{\"bench\":\"engine_clone_us_23_games\",\"us\":{c:.2},\"engine_json_serialize_us\":{s:.2}}}"
    );
}

fn stats(mut v: Vec<u64>) -> serde_json::Value {
    if v.is_empty() {
        return serde_json::json!("PENDING");
    }
    v.sort_unstable();
    let g = |p: f64| v[((v.len() - 1) as f64 * p).round() as usize];
    serde_json::json!({"p50_ns": g(0.5), "p95_ns": g(0.95), "p99_ns": g(0.99), "max_ns": *v.last().unwrap(), "n": v.len()})
}

/// Stage attribution for the three event classes, production-sized (23 registered games).
/// `BENCH_DIR=/var/tmp` puts the WAL on a real disk (family B); the default temp dir is tmpfs on the
/// builder, where fsync is free (family A: CPU / in-process).
#[test]
#[ignore]
fn bench_hot_path_profile() {
    let reps: usize = std::env::var("BENCH_REPS")
        .ok()
        .and_then(|s| s.parse().ok())
        .unwrap_or(150);
    let mut entry: std::collections::BTreeMap<&str, Vec<u64>> = Default::default();
    let mut hedge: std::collections::BTreeMap<&str, Vec<u64>> = Default::default();
    let mut noact: Vec<u64> = Vec::new();
    for round in 0..reps {
        let (mut p, mut at) = sized_pipeline(&format!("prof{round}"), 23);
        let g = "KXNBAGAME-26OCT04GAME000".to_string();
        // no-action events across all games
        for i in 0..40u32 {
            let gg = format!("KXNBAGAME-26OCT04GAME{:03}", i % 23);
            let t = at + 1;
            let started = Instant::now();
            testkit::feed(
                &mut p,
                &mut at,
                testkit::quote(&gg, 0, 50 + (i % 3) as u16, 52 + (i % 3) as u16, t),
            )
            .unwrap();
            noact.push(started.elapsed().as_nanos() as u64);
        }
        let t = at + 1;
        testkit::feed(&mut p, &mut at, testkit::sports(&g, "in", 3, 700, t)).unwrap();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 20, 22, t)).unwrap();
        let t = at + 1;
        let started = Instant::now();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 0, 78, 80, t)).unwrap();
        let total = started.elapsed().as_nanos() as u64;
        let s = p.last_submit;
        entry
            .entry("event_to_return_total")
            .or_default()
            .push(total);
        entry
            .entry("recv_to_presend")
            .or_default()
            .push(s.presend_ns);
        entry
            .entry("intent_row_clone")
            .or_default()
            .push(s.intent.clone_ns);
        entry
            .entry("intent_row_reduce")
            .or_default()
            .push(s.intent.reduce_ns);
        entry
            .entry("intent_row_encode_hash")
            .or_default()
            .push(s.intent.encode_ns);
        entry
            .entry("intent_row_write")
            .or_default()
            .push(s.intent.write_ns);
        entry
            .entry("intent_row_fsync")
            .or_default()
            .push(s.intent.sync_ns);
        entry.entry("outbox_enqueue").or_default().push(s.outbox_ns);
        entry.entry("governor").or_default().push(s.governor_ns);
        entry
            .entry("outbox_mark_sending")
            .or_default()
            .push(s.sending_mark_ns);
        entry
            .entry("sending_row")
            .or_default()
            .push(s.sending_row_ns);
        let (cid, cnt) = {
            let o = &p.engine().games[&g].trade.as_ref().unwrap().book.orders[0];
            (o.spec.client_order_id.clone(), o.spec.count)
        };
        testkit::fill(&mut p, &mut at, g.as_str(), &cid, "f1", cnt, 78, 0);
        let before = p.last_submit;
        let t = at + 1;
        let started = Instant::now();
        testkit::feed(&mut p, &mut at, testkit::quote(&g, 1, 35, 37, t)).unwrap();
        let total = started.elapsed().as_nanos() as u64;
        hedge
            .entry("event_to_return_total")
            .or_default()
            .push(total);
        let s = p.last_submit;
        if s.presend_ns != before.presend_ns {
            hedge
                .entry("recv_to_presend")
                .or_default()
                .push(s.presend_ns);
            hedge
                .entry("intent_row_clone")
                .or_default()
                .push(s.intent.clone_ns);
            hedge
                .entry("intent_row_reduce")
                .or_default()
                .push(s.intent.reduce_ns);
            hedge
                .entry("intent_row_encode_hash")
                .or_default()
                .push(s.intent.encode_ns);
            hedge
                .entry("intent_row_write")
                .or_default()
                .push(s.intent.write_ns);
            hedge
                .entry("intent_row_fsync")
                .or_default()
                .push(s.intent.sync_ns);
        }
    }
    let to_json = |m: &std::collections::BTreeMap<&str, Vec<u64>>| {
        let mut o = serde_json::Map::new();
        for (k, v) in m {
            o.insert((*k).to_string(), stats(v.clone()));
        }
        serde_json::Value::Object(o)
    };
    println!(
        "BENCH {}",
        serde_json::json!({"bench": "hot_path_profile", "disk": std::env::var("BENCH_DIR").unwrap_or_else(|_| "temp_dir".into()),
            "no_action_event_total": stats(noact), "entry": to_json(&entry), "hedge": to_json(&hedge)})
    );
}

/// Raw cost of the durability primitive on the bench disk: append one WAL-sized row, then
/// `sync_all` (fsync) vs `sync_data` (fdatasync). BENCH_DIR selects the disk.
#[test]
#[ignore]
fn bench_fsync_primitives() {
    use std::io::Write;
    let dir =
        std::env::var("BENCH_DIR").unwrap_or_else(|_| std::env::temp_dir().display().to_string());
    let row = vec![b'x'; 420];
    let mut out = serde_json::Map::new();
    for mode in ["sync_all", "sync_data"] {
        let path =
            std::path::PathBuf::from(&dir).join(format!("fsync-{mode}-{}", std::process::id()));
        let mut f = std::fs::OpenOptions::new()
            .create(true)
            .append(true)
            .open(&path)
            .unwrap();
        let mut ns = Vec::new();
        for _ in 0..400 {
            let t = Instant::now();
            f.write_all(&row).unwrap();
            if mode == "sync_all" {
                f.sync_all().unwrap();
            } else {
                f.sync_data().unwrap();
            }
            ns.push(t.elapsed().as_nanos() as u64);
        }
        std::fs::remove_file(&path).ok();
        out.insert(mode.into(), stats(ns));
    }
    println!(
        "BENCH {}",
        serde_json::json!({"bench": "fsync_primitives", "dir": dir, "result": out})
    );
}
