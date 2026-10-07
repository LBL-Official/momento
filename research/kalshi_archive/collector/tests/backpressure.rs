//! Backpressure: the reader must never block on disk. A loopback server pumps frames as fast
//! as the collector will read them; the bounded queue stays bounded, every drop is counted,
//! and every counted drop is recorded on the tape (`DROPPED_BACKPRESSURE`).
//!
//! `cargo test --release -- --ignored` runs the >= 50 000 frames/s scenarios.

mod common;

use std::net::{TcpListener, TcpStream};
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::thread;
use std::time::{Duration, Instant};

use common::{MIA, scratch, wait_until, write_registry};
use momento_tape::runtime::{RunConfig, run};
use momento_tape::tape::{self, KIND_QUALITY, KIND_WS_FRAME};
use momento_tape::ws::Auth;
use serde_json::{Value, json};
use tungstenite::{Message, WebSocket};

struct Pump {
    port: u16,
    pumped: Arc<AtomicU64>,
    done: Arc<AtomicBool>,
    elapsed_ms: Arc<AtomicU64>,
    stop: Arc<AtomicBool>,
}

fn spawn_pump(secs: u64) -> Pump {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let port = listener.local_addr().unwrap().port();
    let pumped = Arc::new(AtomicU64::new(0));
    let done = Arc::new(AtomicBool::new(false));
    let elapsed_ms = Arc::new(AtomicU64::new(0));
    let stop = Arc::new(AtomicBool::new(false));
    let (p2, d2, e2, s2) = (
        pumped.clone(),
        done.clone(),
        elapsed_ms.clone(),
        stop.clone(),
    );
    thread::spawn(move || {
        let (stream, _) = listener.accept().unwrap();
        let mut ws: WebSocket<TcpStream> = tungstenite::accept(stream).unwrap();
        // wait for the four subscribe commands
        ws.get_mut()
            .set_read_timeout(Some(Duration::from_millis(50)))
            .unwrap();
        let mut seen = 0;
        while seen < 4 {
            match ws.read() {
                Ok(Message::Text(_)) => seen += 1,
                Ok(_) => {}
                Err(tungstenite::Error::Io(e)) if e.kind() == std::io::ErrorKind::WouldBlock => {}
                Err(_) => return,
            }
        }
        let send = |ws: &mut WebSocket<TcpStream>, v: Value| {
            ws.send(Message::Text(v.to_string().into())).unwrap()
        };
        for (id, ch, sid) in [
            (1, "orderbook_delta", 11),
            (2, "trade", 12),
            (3, "ticker", 13),
            (4, "market_lifecycle_v2", 14),
        ] {
            send(
                &mut ws,
                json!({"id": id, "type": "subscribed", "msg": {"channel": ch, "sid": sid}}),
            );
        }
        send(
            &mut ws,
            json!({"type": "orderbook_snapshot", "sid": 11, "seq": 1, "msg": {"market_ticker": MIA,
                   "yes_dollars_fp": [["0.6000", "1000000.00"]], "no_dollars_fp": []}}),
        );
        let t0 = Instant::now();
        let mut seq = 2u64;
        let mut n = 0u64;
        while t0.elapsed() < Duration::from_secs(secs) && !s2.load(Ordering::Relaxed) {
            for _ in 0..256 {
                let d = if seq.is_multiple_of(2) {
                    "1.00"
                } else {
                    "-1.00"
                };
                let f = format!(
                    r#"{{"type":"orderbook_delta","sid":11,"seq":{seq},"msg":{{"market_ticker":"{MIA}","price_dollars":"0.6000","delta_fp":"{d}","side":"yes"}}}}"#
                );
                if ws.write(Message::Text(f.into())).is_err() {
                    return;
                }
                seq += 1;
                n += 1;
            }
            if ws.flush().is_err() {
                return;
            }
            p2.store(n, Ordering::Relaxed);
        }
        let _ = ws.flush();
        e2.store(t0.elapsed().as_millis() as u64, Ordering::Relaxed);
        p2.store(n, Ordering::Relaxed);
        d2.store(true, Ordering::Relaxed);
        while !s2.load(Ordering::Relaxed) {
            thread::sleep(Duration::from_millis(20));
            let _ = ws.read();
        }
    });
    Pump {
        port,
        pumped,
        done,
        elapsed_ms,
        stop,
    }
}

fn read_health(root: &Path) -> Option<Value> {
    serde_json::from_str(&std::fs::read_to_string(root.join("health/collector.json")).ok()?).ok()
}

fn scenario(
    tag: &str,
    queue_cap: usize,
    buffer_cap: usize,
    secs: u64,
    require_rate: bool,
    expect_drops: bool,
) {
    let root = scratch(tag);
    write_registry(&root, &[MIA]);
    let pump = spawn_pump(secs);
    let mut cfg = RunConfig::new(root.clone());
    cfg.ws_url = format!("ws://127.0.0.1:{}/trade-api/ws/v2", pump.port);
    cfg.auth = Auth::None;
    cfg.caffeinate = false;
    cfg.registry_poll = Duration::from_millis(100);
    cfg.health_interval = Duration::from_millis(250);
    cfg.queue_capacity = queue_cap;
    cfg.writer_buffer_cap = buffer_cap;
    cfg.drop_report_every = Duration::from_millis(200);
    let stop = Arc::new(AtomicBool::new(false));
    let (stop2, cfg2) = (stop.clone(), cfg);
    let runner = thread::spawn(move || run(cfg2, stop2));
    wait_until("pump finished", Duration::from_secs(secs + 120), || {
        pump.done.load(Ordering::Relaxed)
    });
    // let the collector drain what it already read
    let mut last = 0;
    let mut stable = 0;
    wait_until("drained", Duration::from_secs(120), || {
        let Some(h) = read_health(&root) else {
            return false;
        };
        let (fr, depth) = (
            h["frames_received"].as_u64().unwrap_or(0),
            h["queue_depth"].as_u64().unwrap_or(1),
        );
        if fr == last && depth == 0 {
            stable += 1;
        } else {
            stable = 0;
        }
        last = fr;
        stable >= 8
    });
    stop.store(true, Ordering::Relaxed);
    let report = runner.join().unwrap().unwrap();
    pump.stop.store(true, Ordering::Relaxed);

    let pumped = pump.pumped.load(Ordering::Relaxed);
    let secs_f = pump.elapsed_ms.load(Ordering::Relaxed) as f64 / 1000.0;
    let rate = pumped as f64 / secs_f;
    eprintln!(
        "[{tag}] pumped {pumped} frames in {secs_f:.2}s = {rate:.0}/s; received {}, drops {}, max queue depth {}",
        report.frames_received, report.drops_total, report.max_queue_depth
    );
    let server_total = pumped + 4 + 1; // acks + snapshot
    assert_eq!(
        report.frames_received, server_total,
        "the reader saw every frame the server sent"
    );

    let dir = root.join("tape").join("kalshi");
    let recs = tape::read_all_records(&tape::list_segments(&dir, false)).unwrap();
    let on_tape = recs.iter().filter(|(_, r)| r.kind == KIND_WS_FRAME).count() as u64;
    assert_eq!(
        on_tape + report.drops_total,
        report.frames_received,
        "every frame is either on the tape or counted as dropped"
    );
    let recorded: u64 = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_QUALITY)
        .map(|(_, r)| r.json().unwrap())
        .filter(|v| v["ev"] == "DROPPED_BACKPRESSURE")
        .map(|v| v["dropped"].as_u64().unwrap())
        .sum();
    assert_eq!(
        recorded, report.drops_total,
        "every counted drop is recorded on the tape"
    );
    assert!(
        report.max_queue_depth <= queue_cap + 1_000,
        "queue stayed bounded: {} vs cap {queue_cap}",
        report.max_queue_depth
    );
    if expect_drops {
        assert!(
            report.drops_total > 0,
            "the throttled writer must have forced drops"
        );
    }
    // frames that are on the tape keep their per-sid order (drops only create gaps)
    let seqs: Vec<u64> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_WS_FRAME)
        .filter_map(|(_, r)| {
            serde_json::from_slice::<Value>(&r.payload)
                .ok()?
                .get("seq")?
                .as_u64()
        })
        .collect();
    assert!(seqs.windows(2).all(|w| w[0] < w[1]));
    assert!(tape::verify_stream(&dir).iter().all(|r| r.ok));
    if require_rate {
        assert!(
            rate >= 50_000.0,
            "load generator reached only {rate:.0} frames/s"
        );
    }
}

/// Quick, deterministic: a throttled writer forces drops; accounting must be exact.
#[test]
fn drops_are_counted_recorded_and_the_queue_stays_bounded() {
    scenario("bp-small", 500, 64 * 1024, 1, false, true);
}

#[test]
#[ignore = "load test: run with `cargo test --release -- --ignored`"]
fn sustains_50k_frames_per_second_with_the_default_queue() {
    scenario("bp-default", 200_000, 128 * 1024 * 1024, 4, true, false);
}

#[test]
#[ignore = "load test: run with `cargo test --release -- --ignored`"]
fn throttled_writer_at_50k_frames_per_second_bounds_memory_and_records_every_drop() {
    scenario("bp-throttled", 20_000, 64 * 1024, 4, true, true);
}
