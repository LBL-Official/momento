//! End-to-end: the real run loop (threads, queue, writer, registry, health) against a local
//! scripted WebSocket server. Verifies verbatim frames, the QUALITY trail, per-market
//! isolation, the recovery ladder, reconnect with a new conn_gen, health output, and that the
//! tape verifies (also with the Python reference verifier when it is available).

mod common;

use std::collections::BTreeMap;
use std::path::Path;
use std::process::Command;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use common::*;
use momento_tape::core::{Rung, SubscriptionMode};
use momento_tape::runtime::{RunConfig, RunError, run};
use momento_tape::tape::{
    self, KIND_CHECKPOINT, KIND_QUALITY, KIND_REGISTRY, KIND_WS_CTL, KIND_WS_FRAME,
};
use momento_tape::ws::Auth;
use serde_json::Value;

fn fast_cfg(root: &Path, url: String) -> RunConfig {
    let mut cfg = RunConfig::new(root.to_path_buf());
    cfg.ws_url = url;
    cfg.auth = Auth::None;
    cfg.caffeinate = false;
    cfg.registry_poll = Duration::from_millis(200);
    cfg.health_interval = Duration::from_millis(300);
    cfg.checkpoint_every = Duration::from_millis(300);
    cfg.core.recovery_start = Rung::GetSnapshot;
    cfg.core.rung_timeout_ns = 300_000_000;
    cfg.core.backoff_min_ns = 50_000_000;
    cfg.core.backoff_max_ns = 200_000_000;
    cfg.core.ack_deadline_ns = 3_000_000_000;
    cfg.core.idle_dead_ns = 20_000_000_000;
    cfg.timeouts.read_poll = Duration::from_millis(50);
    cfg
}

fn kalshi_dir(root: &Path) -> std::path::PathBuf {
    root.join("tape").join("kalshi")
}

fn all_records(root: &Path) -> Vec<(tape::Header, tape::Record)> {
    tape::read_all_records(&tape::list_segments(&kalshi_dir(root), false)).unwrap()
}

fn quality_evs(recs: &[(tape::Header, tape::Record)]) -> Vec<String> {
    recs.iter()
        .filter(|(_, r)| r.kind == KIND_QUALITY)
        .map(|(_, r)| r.json().unwrap()["ev"].as_str().unwrap().to_string())
        .collect()
}

fn python_verify(root: &Path) {
    let py = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../ROLLER/.venv/bin/python");
    let pkg = Path::new(env!("CARGO_MANIFEST_DIR")).join("../python");
    if !py.exists() || !pkg.join("momento_archive/tape.py").exists() {
        eprintln!("python reference verifier not available; skipping cross-check");
        return;
    }
    let code = format!(
        "import sys\nfrom momento_archive import tape as T\nreps=T.verify_stream({:?})\n\
         bad=[(r.path,r.errors) for r in reps if not r.ok]\nprint(len(reps),'segments');\n\
         sys.exit(1 if bad or not reps else 0)\n",
        kalshi_dir(root).display().to_string()
    );
    let out = Command::new(&py)
        .env("PYTHONPATH", &pkg)
        .args(["-c", &code])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "python verify_stream failed: {}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
}

#[test]
fn scripted_session_with_gap_malformed_delta_ladder_and_reconnects() {
    let root = scratch("e2e");
    write_registry(&root, &[MIA, TOR]);

    let mut conn1 = vec![S::WaitCmd("market_lifecycle_v2")];
    conn1.extend(acks(11));
    conn1.extend([
        snapshot(11, 1, MIA),
        snapshot(11, 2, TOR),
        delta(11, 3, MIA, "0.6000", "-4.00", "yes"),
        delta(11, 4, TOR, "0.3900", "2.00", "no"),
        // ONE malformed delta on MIA only
        delta(11, 5, MIA, "0.60001", "1.00", "yes"),
        S::WaitCmd("get_snapshot"),
        // the venue answers with a fresh snapshot for MIA: it is released; TOR never stopped
        snapshot(11, 6, MIA),
        delta(11, 7, TOR, "0.3900", "1.00", "no"),
        // a sequence gap (8 lost) on the shared sid
        delta(11, 9, TOR, "0.3900", "1.00", "no"),
        S::WaitCmd("\"get_snapshot\""),
        // nobody answers: the ladder walks to resubscribe, then to a full reconnect
        S::Hold,
    ]);
    let mut conn2 = vec![S::WaitCmd("market_lifecycle_v2")];
    conn2.extend(acks(21));
    conn2.extend([
        snapshot(21, 1, MIA),
        snapshot(21, 2, TOR),
        delta(21, 3, MIA, "0.6000", "1.00", "yes"),
        S::SleepMs(100),
        S::Drop, // abrupt TCP loss mid-stream
    ]);
    let mut conn3 = vec![S::WaitCmd("market_lifecycle_v2")];
    conn3.extend(acks(31));
    conn3.extend([
        snapshot(31, 1, MIA),
        snapshot(31, 2, TOR),
        delta(31, 3, TOR, "0.3900", "1.00", "no"),
        S::Mark,
        S::Hold,
    ]);
    let server = MockServer::spawn(vec![conn1, conn2, conn3]);
    let cfg = fast_cfg(&root, server.url());
    let stop = Arc::new(AtomicBool::new(false));
    let (stop2, cfg2) = (stop.clone(), cfg.clone());
    let runner = thread::spawn(move || run(cfg2, stop2));

    wait_until("third connection settled", Duration::from_secs(30), || {
        server.marks.load(Ordering::Relaxed) >= 1
    });
    // health: the live heartbeat shows a connected, healthy collector
    wait_until("healthy heartbeat", Duration::from_secs(10), || {
        std::fs::read_to_string(root.join("health/collector.json"))
            .ok()
            .and_then(|s| serde_json::from_str::<Value>(&s).ok())
            .is_some_and(|v| v["ws_connected"] == true && v["markets_healthy"] == 2)
    });
    let health: Value =
        serde_json::from_str(&std::fs::read_to_string(root.join("health/collector.json")).unwrap())
            .unwrap();
    for k in [
        "pid",
        "incarnation_id",
        "started_at",
        "now",
        "conn_gen",
        "ws_connected",
        "desired_markets",
        "subscribed_markets",
        "markets_healthy",
        "markets_degraded",
        "last_event_age_s",
        "queue_depth",
        "drops_total",
        "records_total",
        "bytes_today",
        "disk_free_bytes",
        "segment_seq",
        "power",
    ] {
        assert!(health.get(k).is_some(), "health missing {k}");
    }
    assert_eq!(health["conn_gen"], 3);
    assert_eq!(health["desired_markets"], 2);
    assert_eq!(health["markets_degraded"], 0);
    assert!(health["last_event_age_s"].as_f64().unwrap() < 10.0);

    stop.store(true, Ordering::Relaxed);
    let report = runner.join().unwrap().expect("collector run");
    assert_eq!(report.drops_total, 0);
    assert_eq!(report.conn_gen, 3);
    let sent = server.sent.lock().unwrap().clone();
    let received = server.received.lock().unwrap().clone();
    server.shutdown();

    // ---- the tape
    let recs = all_records(&root);
    let reps = tape::verify_stream(&kalshi_dir(&root));
    assert!(reps.iter().all(|r| r.ok), "{reps:?}");
    assert!(reps.iter().all(|r| r.sealed));
    assert!(
        tape::list_segments(&kalshi_dir(&root), true)
            .iter()
            .all(|p| !p.to_string_lossy().ends_with(".open"))
    );
    python_verify(&root);

    // 1. every frame the server sent is on the tape, verbatim and in order
    let tape_frames: Vec<&[u8]> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_WS_FRAME)
        .map(|(_, r)| r.payload.as_slice())
        .collect();
    let sent_frames: Vec<&[u8]> = sent.iter().map(|(_, t)| t.as_bytes()).collect();
    assert_eq!(tape_frames.len(), sent_frames.len(), "frame count");
    assert_eq!(
        tape_frames, sent_frames,
        "verbatim, ordered frames (including the malformed one)"
    );

    // 2. conn_gen per connection
    let gens: Vec<u32> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_WS_FRAME)
        .map(|(_, r)| r.conn_gen)
        .collect();
    let mut expect = Vec::new();
    for (c, _) in &sent {
        expect.push(*c as u32);
    }
    assert_eq!(gens, expect, "each frame carries its connection generation");
    assert!(gens.windows(2).all(|w| w[0] <= w[1]));

    // 3. quality trail
    let evs = quality_evs(&recs);
    let pos = |name: &str, from: usize| -> usize {
        evs[from..]
            .iter()
            .position(|e| e == name)
            .map(|p| p + from)
            .unwrap_or_else(|| panic!("{name} missing after {from} in {evs:?}"))
    };
    let mal = pos("MALFORMED_FRAME", 0);
    let quar = pos("MARKET_QUARANTINE", mal);
    let req = pos("RESYNC_REQUESTED", quar);
    let done = pos("RESYNC_COMPLETE", req);
    let rel = pos("MARKET_RELEASED", done);
    let gap = pos("SEQ_GAP", rel);
    let req2 = pos("RESYNC_REQUESTED", gap);
    let req3 = pos("RESYNC_REQUESTED", req2 + 1);
    let req4 = pos("RESYNC_REQUESTED", req3 + 1);
    let disc = pos("WS_DISCONNECT", req4);
    let reco = pos("WS_RECONNECT", disc);
    let disc2 = pos("WS_DISCONNECT", reco);
    let _reco2 = pos("WS_RECONNECT", disc2);
    // the malformed delta isolated MIA: the first snapshot request names ONLY MIA
    let q: Vec<Value> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_QUALITY)
        .map(|(_, r)| r.json().unwrap())
        .collect();
    assert_eq!(q[quar]["market"], MIA);
    assert_eq!(q[req]["markets"], serde_json::json!([MIA]));
    assert_eq!(q[req]["rung"], "get_snapshot");
    // the gap affected both markets of the sid and walked every rung
    assert_eq!(q[gap]["markets"].as_array().unwrap().len(), 2);
    assert_eq!(q[req2]["rung"], "get_snapshot");
    assert_eq!(q[req3]["rung"], "resubscribe");
    assert_eq!(q[req4]["rung"], "reconnect");
    assert_eq!(q[disc]["reason"], "RECOVERY_LADDER_RECONNECT");
    assert!(!q[disc2]["reason"].as_str().unwrap().is_empty());

    // 4. control/registry/checkpoint records exist and carry the commands we sent
    assert!(recs.iter().any(|(_, r)| r.kind == KIND_REGISTRY));
    assert!(
        recs.iter()
            .filter(|(_, r)| r.kind == KIND_CHECKPOINT)
            .count()
            >= 2
    );
    let ctl_sent: Vec<String> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_WS_CTL)
        .filter_map(|(_, r)| r.json().ok())
        .filter(|v| v["ev"] == "sent")
        .map(|v| v["text"].as_str().unwrap().to_string())
        .collect();
    let received_texts: Vec<&str> = received.iter().map(|(_, t)| t.as_str()).collect();
    assert_eq!(
        ctl_sent.len(),
        received_texts.len(),
        "every command is logged and was received"
    );
    for (a, b) in ctl_sent.iter().zip(received_texts.iter()) {
        assert_eq!(a, b);
    }
    // only allowlisted commands ever left the process
    for t in &received_texts {
        momento_tape::protocol::check_allowed(t).unwrap();
    }
    assert!(
        received_texts[0].contains("orderbook_delta")
            && received_texts[0].contains(MIA)
            && received_texts[0].contains(TOR)
    );
    assert!(received.iter().filter(|(c, _)| *c == 1).count() >= 4);

    // 5. seal market indexes add up to the framed markets
    let mut idx: BTreeMap<String, u64> = BTreeMap::new();
    for p in tape::list_segments(&kalshi_dir(&root), false) {
        let seg = tape::read_segment(&p).unwrap();
        if let Some(Value::Object(m)) = seg.seal().map(|s| s["market_index"].clone()) {
            for (k, v) in m {
                *idx.entry(k).or_default() += v["n"].as_u64().unwrap();
            }
        }
    }
    let framed: u64 = idx.values().sum();
    let market_frames = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_WS_FRAME && tape::market_of_ws_frame(&r.payload).is_some())
        .count() as u64;
    assert_eq!(framed, market_frames);
    assert!(idx.contains_key(MIA) && idx.contains_key(TOR));
}

#[test]
fn per_game_mode_runs_end_to_end_against_the_mock() {
    let root = scratch("pergame");
    write_registry(&root, &[MIA, TOR]);
    let mut conn = vec![S::WaitCmd("market_lifecycle_v2")];
    conn.extend(acks(41));
    conn.extend([snapshot(41, 1, MIA), snapshot(41, 2, TOR), S::Mark, S::Hold]);
    let server = MockServer::spawn(vec![conn]);
    let mut cfg = fast_cfg(&root, server.url());
    cfg.core.mode = SubscriptionMode::PerGame;
    let stop = Arc::new(AtomicBool::new(false));
    let (stop2, cfg2) = (stop.clone(), cfg);
    let runner = thread::spawn(move || run(cfg2, stop2));
    wait_until("snapshots recorded", Duration::from_secs(15), || {
        server.marks.load(Ordering::Relaxed) >= 1
    });
    thread::sleep(Duration::from_millis(400));
    stop.store(true, Ordering::Relaxed);
    runner.join().unwrap().unwrap();
    let received = server.received.lock().unwrap().clone();
    server.shutdown();
    let ob: Vec<&String> = received
        .iter()
        .map(|(_, t)| t)
        .filter(|t| t.contains("orderbook_delta"))
        .collect();
    assert_eq!(ob.len(), 1, "one game -> one orderbook subscribe: {ob:?}");
    assert!(verify_ok(&root));
}

fn verify_ok(root: &Path) -> bool {
    let reps = tape::verify_stream(&kalshi_dir(root));
    !reps.is_empty() && reps.iter().all(|r| r.ok)
}

#[test]
fn a_second_collector_on_the_same_root_is_refused_and_does_not_disturb_the_first() {
    let root = scratch("lock");
    let mut cfg = fast_cfg(&root, "ws://127.0.0.1:9/trade-api/ws/v2".into());
    cfg.registry_poll = Duration::from_millis(100);
    let stop = Arc::new(AtomicBool::new(false));
    let (stop2, cfg2) = (stop.clone(), cfg.clone());
    let first = thread::spawn(move || run(cfg2, stop2));
    wait_until("first collector up", Duration::from_secs(10), || {
        root.join("health/collector.json").exists()
    });
    let second = run(cfg, Arc::new(AtomicBool::new(false)));
    assert!(matches!(second, Err(RunError::Locked(_))), "{second:?}");
    stop.store(true, Ordering::Relaxed);
    first.join().unwrap().unwrap();
    assert!(verify_ok(&root));
}

#[test]
fn refuses_unsafe_targets_before_touching_the_network() {
    let root = scratch("unsafe");
    let mut cfg = RunConfig::new(root.clone());
    cfg.auth = Auth::None; // production URL without credentials: refused
    let err = run(cfg.clone(), Arc::new(AtomicBool::new(false))).unwrap_err();
    assert!(matches!(err, RunError::Config(_)), "{err}");
    cfg.ws_url = "ws://example.com/x".into();
    assert!(matches!(
        run(cfg.clone(), Arc::new(AtomicBool::new(false))),
        Err(RunError::Config(_))
    ));
    cfg.auth = Auth::Kalshi {
        secret_path: root.join("missing.json"),
    };
    cfg.ws_url = "ws://127.0.0.1:1/x".into();
    assert!(matches!(
        run(cfg, Arc::new(AtomicBool::new(false))),
        Err(RunError::Config(_))
    ));
    assert!(
        !root.join("tape").exists(),
        "nothing may be written before the target is validated"
    );
}

#[test]
fn stop_file_seals_the_tape_cleanly() {
    let root = scratch("stopfile");
    let cfg = fast_cfg(&root, "ws://127.0.0.1:9/trade-api/ws/v2".into());
    let stop_file = cfg.stop_file.clone().unwrap();
    let stop = Arc::new(AtomicBool::new(false));
    let runner = thread::spawn(move || run(cfg, stop));
    wait_until("running", Duration::from_secs(10), || {
        root.join("health/collector.json").exists()
    });
    thread::sleep(Duration::from_millis(400));
    std::fs::write(&stop_file, b"stop").unwrap();
    runner.join().unwrap().unwrap();
    assert!(!stop_file.exists(), "STOP is consumed on a clean exit");
    assert!(verify_ok(&root));
    assert!(
        tape::list_segments(&kalshi_dir(&root), true)
            .iter()
            .all(|p| !p.to_string_lossy().ends_with(".open"))
    );
    // restart continues the same tape (PROCESS_RESTART, continuous rec_idx, chain)
    let cfg = fast_cfg(&root, "ws://127.0.0.1:9/trade-api/ws/v2".into());
    let stop = Arc::new(AtomicBool::new(false));
    let (stop2, cfg2) = (stop.clone(), cfg);
    let runner = thread::spawn(move || run(cfg2, stop2));
    wait_until("restarted", Duration::from_secs(10), || {
        std::fs::read_to_string(root.join("health/collector.json"))
            .map(|s| s.contains("\"pid\""))
            .unwrap_or(false)
    });
    thread::sleep(Duration::from_millis(300));
    stop.store(true, Ordering::Relaxed);
    runner.join().unwrap().unwrap();
    assert!(verify_ok(&root));
    assert!(quality_evs(&all_records(&root)).contains(&"PROCESS_RESTART".to_string()));
}
