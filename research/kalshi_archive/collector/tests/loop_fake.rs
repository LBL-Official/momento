//! The reader loop driven by a scripted fake connector (no sockets): frames are queued
//! verbatim with their connection generation, commands are logged and allowlisted, and a
//! sequence gap reconnects with a new generation.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::channel;
use std::thread;
use std::time::Duration;

use momento_tape::core::{Core, CoreConfig, Desired};
use momento_tape::health::SharedStats;
use momento_tape::queue::{Recv, queue};
use momento_tape::runtime::{WsLoopCtx, ws_loop};
use momento_tape::tape::{KIND_QUALITY, KIND_WS_CTL, KIND_WS_FRAME, SystemClock};
use momento_tape::ws::{FakeConnector, Step};
use serde_json::{Value, json};

const A: &str = "KXNBAGAME-26OCT06MIATOR-MIA";
const B: &str = "KXNBAGAME-26OCT06MIATOR-TOR";

fn text(v: Value) -> Step {
    Step::Text(v.to_string())
}

fn session(ob_sid: u64, tail: Vec<Step>) -> Vec<Step> {
    let mut v = vec![
        text(
            json!({"id": 1, "type": "subscribed", "msg": {"channel": "orderbook_delta", "sid": ob_sid}}),
        ),
        text(
            json!({"id": 2, "type": "subscribed", "msg": {"channel": "trade", "sid": ob_sid + 1}}),
        ),
        text(
            json!({"id": 3, "type": "subscribed", "msg": {"channel": "ticker", "sid": ob_sid + 2}}),
        ),
        text(
            json!({"id": 4, "type": "subscribed", "msg": {"channel": "market_lifecycle_v2", "sid": ob_sid + 3}}),
        ),
        text(
            json!({"type": "orderbook_snapshot", "sid": ob_sid, "seq": 1,
                    "msg": {"market_ticker": A, "yes_dollars_fp": [["0.6000", "10.00"]], "no_dollars_fp": []}}),
        ),
        text(
            json!({"type": "orderbook_snapshot", "sid": ob_sid, "seq": 2,
                    "msg": {"market_ticker": B, "yes_dollars_fp": [["0.4000", "10.00"]], "no_dollars_fp": []}}),
        ),
    ];
    v.extend(tail);
    v
}

#[test]
fn frames_are_queued_verbatim_and_a_gap_reconnects_with_a_new_generation() {
    let delta = |sid: u64, seq: u64| {
        text(json!({"type": "orderbook_delta", "sid": sid, "seq": seq,
                    "msg": {"market_ticker": A, "price_dollars": "0.6000", "delta_fp": "1.00", "side": "yes"}}))
    };
    let s1 = session(11, vec![Step::Ping(0), delta(11, 3), delta(11, 9)]); // 4..8 missing
    let s2 = session(21, vec![delta(21, 3), Step::Idle]);
    let mut script_texts = Vec::new();
    for s in [&s1, &s2] {
        for st in s {
            if let Step::Text(t) = st {
                script_texts.push(t.clone());
            }
        }
    }
    let connector = FakeConnector::new(vec![Ok(s1), Ok(s2)]);
    let sent = connector.sent.clone();
    let (producer, consumer) = queue(10_000, 1 << 26);
    let stats = Arc::new(SharedStats::new(
        "00".into(),
        0,
        "reconnect",
        "shared",
        producer.shared.clone(),
    ));
    let stop = Arc::new(AtomicBool::new(false));
    let (tx, rx) = channel();
    tx.send(Desired::from_tickers([A, B])).unwrap();
    let cfg = CoreConfig {
        backoff_min_ns: 20_000_000,
        backoff_max_ns: 40_000_000,
        ..CoreConfig::default()
    };
    let ctx = WsLoopCtx {
        queue: producer,
        stats: stats.clone(),
        stop: stop.clone(),
        desired_rx: rx,
        clock: SystemClock::new(),
        probe_snapshot_after: None,
    };
    let handle = thread::spawn(move || ws_loop(connector, Core::new(cfg, 0), ctx));
    let deadline = std::time::Instant::now() + Duration::from_secs(10);
    while stats.frames_received.load(Ordering::Relaxed) < script_texts.len() as u64 {
        assert!(
            std::time::Instant::now() < deadline,
            "loop did not consume the script"
        );
        thread::sleep(Duration::from_millis(10));
    }
    thread::sleep(Duration::from_millis(100));
    stop.store(true, Ordering::Relaxed);
    let core = handle.join().unwrap();
    assert_eq!(core.conn_gen(), 2);

    let mut frames = Vec::new();
    let mut gens = Vec::new();
    let mut quality = Vec::new();
    let mut ctl = Vec::new();
    while let Recv::Item(i) = consumer.try_recv() {
        match i.kind {
            KIND_WS_FRAME => {
                frames.push(String::from_utf8(i.payload).unwrap());
                gens.push(i.conn_gen);
            }
            KIND_QUALITY => quality.push(serde_json::from_slice::<Value>(&i.payload).unwrap()),
            KIND_WS_CTL => ctl.push(serde_json::from_slice::<Value>(&i.payload).unwrap()),
            k => panic!("unexpected kind {k}"),
        }
    }
    assert_eq!(frames, script_texts, "verbatim and in order");
    assert_eq!(
        gens.iter().filter(|g| **g == 1).count(),
        s1_len(),
        "first connection frames carry gen 1"
    );
    assert!(gens.iter().all(|g| *g == 1 || *g == 2));
    let evs: Vec<&str> = quality.iter().map(|q| q["ev"].as_str().unwrap()).collect();
    for want in [
        "SEQ_GAP",
        "RESYNC_REQUESTED",
        "WS_DISCONNECT",
        "WS_RECONNECT",
    ] {
        assert!(evs.contains(&want), "{want} missing in {evs:?}");
    }
    assert!(
        ctl.iter()
            .any(|c| c["ev"] == "connect" && c["conn_gen"] == 2)
    );
    assert!(ctl.iter().any(|c| c["ev"] == "ping"));
    // 4 subscribes on each of the 2 connections, all allowlisted by the fake connection
    assert_eq!(sent.lock().unwrap().log.len(), 8);
    let sent_ctl = ctl.iter().filter(|c| c["ev"] == "sent").count();
    assert_eq!(sent_ctl, 8);
}

fn s1_len() -> usize {
    // 4 acks + 2 snapshots + 2 deltas
    8
}
