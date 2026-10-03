//! Software-path benchmark for MLB 001's event-driven hot path, on the same synthetic stream and
//! the same kind of measurement as the NBA benchmark. Run:
//!   cargo test --release -p momento-trading-engine --test fastpath_bench -- --ignored --nocapture
//! It prints `BENCH {json}` lines. No network: the order transport is a scripted stand-in, so the
//! numbers are software overhead only (a real send is a Kalshi round trip).

use std::time::{Instant, SystemTime, UNIX_EPOCH};

use momento_core::{
    Bps, ExchangeTimestamp, GameId, MarketEvent, Money, Price, ReceivedAt, Side, SnapshotSource,
    utc_now,
};
use momento_kalshi::{
    KalshiVenue, LocalOrderBook, MarketBinding, ScriptedTransport, StaticIdentity,
    TransportOutcome, encode_venue_order_id, game_id_for_event_ticker, market_id_for_ticker,
    parse_orderbook_delta, parse_orderbook_snapshot, parse_ws_frame,
};
use momento_positions::InMemoryPositionTracker;
use momento_risk::{PaperRiskEngine, RiskConfig};
use momento_strategy_mlb::MlbStrategy;
use momento_trading_engine::live::observe_live_event;
use momento_trading_engine::runtime::load_live_config;

struct Rng(u64);

impl Rng {
    fn next(&mut self) -> u64 {
        self.0 ^= self.0 >> 12;
        self.0 ^= self.0 << 25;
        self.0 ^= self.0 >> 27;
        self.0.wrapping_mul(0x2545_F491_4F6C_DD1D)
    }
}

/// Identical generator to the NBA benchmark (`apps/nba-001/src/v1/bench.rs`).
fn synthetic_stream(markets: usize, depth: usize, deltas: usize) -> (Vec<String>, Vec<String>) {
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
            levels(10),
            levels(10)
        ));
    }
    let mut rng = Rng(0x9E37_79B9_7F4A_7C15);
    for _ in 0..deltas {
        seq += 1;
        let t = &tickers[(rng.next() % markets as u64) as usize];
        let side = if rng.next() % 2 == 0 { "yes" } else { "no" };
        let price = (10 + (rng.next() % depth as u64)) * 100;
        msgs.push(format!(
            "{{\"type\":\"orderbook_delta\",\"sid\":1,\"seq\":{seq},\"msg\":{{\"market_ticker\":\"{t}\",\"market_id\":\"m\",\"price_dollars\":\"0.{price:04}\",\"delta_fp\":\"1.00\",\"side\":\"{side}\",\"ts_ms\":1}}}}"
        ));
    }
    (tickers, msgs)
}

fn pct(v: &mut [u64], p: f64) -> u64 {
    v.sort_unstable();
    v[((v.len() - 1) as f64 * p).round() as usize]
}

fn report(name: &str, mut ns: Vec<u64>, extra: serde_json::Value) {
    let n = ns.len();
    let total: u64 = ns.iter().sum();
    let max = *ns.iter().max().unwrap_or(&0);
    let (p50, p95, p99) = (pct(&mut ns, 0.5), pct(&mut ns, 0.95), pct(&mut ns, 0.99));
    println!(
        "BENCH {}",
        serde_json::json!({
            "bench": name, "impl": "MLB", "count": n,
            "p50_us": p50 as f64 / 1000.0, "p95_us": p95 as f64 / 1000.0,
            "p99_us": p99 as f64 / 1000.0, "max_us": max as f64 / 1000.0,
            "events_per_sec_single_thread": if total > 0 { n as f64 / (total as f64 / 1e9) } else { 0.0 },
            "extra": extra,
        })
    );
}

#[test]
#[ignore]
fn bench_stream_decode_to_canonical_book() {
    let (_, msgs) = synthetic_stream(54, 60, 200_000);
    let mut book = LocalOrderBook::new();
    let mut ns = Vec::with_capacity(msgs.len());
    let wall = Instant::now();
    let mut gaps = 0u64;
    for m in &msgs {
        let t = Instant::now();
        let env = parse_ws_frame(m).unwrap();
        match env.msg_type.as_str() {
            "orderbook_snapshot" => {
                let msg = parse_orderbook_snapshot(&env).unwrap();
                let _ = book.apply_snapshot(env.sid.unwrap(), env.seq.unwrap(), &msg);
            }
            "orderbook_delta" => {
                let msg = parse_orderbook_delta(&env).unwrap();
                if matches!(
                    book.apply_delta(env.sid.unwrap(), env.seq.unwrap(), &msg),
                    Ok(momento_kalshi::ApplyResult::Gap)
                ) {
                    gaps += 1;
                }
            }
            _ => {}
        }
        ns.push(t.elapsed().as_nanos() as u64);
    }
    report(
        "ws_text_to_canonical_book",
        ns,
        serde_json::json!({"markets": 54, "depth_per_side": 60, "messages": msgs.len(), "wall_s": wall.elapsed().as_secs_f64(), "gaps": gaps, "books": book.market_count(),
            "note": "LocalOrderBook::apply_delta clones the whole market book per delta"}),
    );
}

fn tmp_dir() -> std::path::PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!("momento-bench-{nanos}"));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn event(bid: u16, ask: u16, market: momento_core::MarketId, game: GameId) -> MarketEvent {
    let t = utc_now();
    MarketEvent {
        game_id: game,
        market_id: market,
        side: Some(Side::Yes),
        exchange_ts: ExchangeTimestamp::from_utc(t),
        received_at: ReceivedAt::from_utc(t),
        last: Some(Price::from_cents(99).unwrap()),
        bid: Some(Price::from_cents(bid).unwrap()),
        ask: Some(Price::from_cents(ask).unwrap()),
        mid: None,
        bid_depth: Some(10),
        ask_depth: Some(4),
        game_state: None,
    }
}

#[test]
#[ignore]
fn bench_book_event_to_order_boundary() {
    let cfg = load_live_config(
        &std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("../../config/live.toml"),
    )
    .unwrap();
    let dir = tmp_dir();
    let mut ns = Vec::new();
    // MLB risk allows 5 concurrent positions: 40 independent batches of 5 games
    for batch in 0..40 {
        let snap = momento_core::WeeklyBankrollSnapshot::capture(
            Money::from_usd(50, 0).unwrap(),
            Bps::PCT_12_5,
            utc_now(),
            SnapshotSource::Test,
        )
        .unwrap();
        let mut identity = StaticIdentity::new();
        let mut games = Vec::new();
        for g in 0..5 {
            let ticker = format!("KXMLBGAME-B{batch}G{g}");
            let ev = format!("KXMLBGAME-EVT{batch}G{g}");
            let market = market_id_for_ticker(&ticker);
            let game = game_id_for_event_ticker(&ev);
            identity.bind(
                ticker,
                MarketBinding {
                    market_id: market,
                    game_id: game,
                    position_id: None,
                },
            );
            games.push((market, game));
        }
        let acks: Vec<TransportOutcome> = (0..5)
            .map(|k| TransportOutcome::Http {
                status: 201,
                body: format!(
                    r#"{{"order_id":"{}","fill_count":"0.00","remaining_count":"7.00","ts_ms":1715793600123}}"#,
                    encode_venue_order_id(momento_core::VenueOrderId::from_raw(1 + batch * 5 + k))
                ),
            })
            .collect();
        let mut venue = KalshiVenue::production(
            ScriptedTransport::new(acks),
            identity,
            ReceivedAt::from_utc(utc_now()),
        );
        let mut strategy = MlbStrategy::new();
        let mut tracker = InMemoryPositionTracker::new();
        let risk =
            PaperRiskEngine::paper(snap.clone(), RiskConfig::mlb_paper_experimental().unwrap());
        for (market, game) in games {
            observe_live_event(
                &dir,
                &cfg,
                &mut strategy,
                &mut tracker,
                &risk,
                &mut venue,
                &snap,
                event(80, 81, market, game),
            );
            let t = Instant::now();
            observe_live_event(
                &dir,
                &cfg,
                &mut strategy,
                &mut tracker,
                &risk,
                &mut venue,
                &snap,
                event(81, 82, market, game),
            );
            ns.push(t.elapsed().as_nanos() as u64);
            assert_eq!(tracker.snapshot_persist().orders.len() > 0, true);
        }
    }
    report(
        "book_event_to_order_boundary_returned",
        ns,
        serde_json::json!({"includes": "strategy observe + risk approve + in-memory order tracking + audit file append + order-send call (scripted, no network). NO durable intent / fsync."}),
    );
}
