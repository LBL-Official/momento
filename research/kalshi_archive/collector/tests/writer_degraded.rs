//! Disk trouble never panics the writer: it degrades, keeps buffering, retries, and flushes
//! everything in order once the disk works again. (Simulated by revoking directory write
//! permission; skipped when running as a user for whom that has no effect.)

mod common;

use std::fs;
use std::os::unix::fs::PermissionsExt;
use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::Ordering;
use std::thread;
use std::time::Duration;

use common::{scratch, wait_until};
use momento_tape::health::SharedStats;
use momento_tape::queue::{Item, queue};
use momento_tape::runtime::{WriterOpts, writer_loop};
use momento_tape::tape::{
    self, KIND_WS_CTL, KIND_WS_FRAME, STREAM_KALSHI, StepClock, SystemClock, TapeWriter,
    WriterConfig,
};

fn can_block_writes(dir: &Path) -> bool {
    let probe = dir.join("probe");
    fs::create_dir_all(&probe).unwrap();
    fs::set_permissions(&probe, fs::Permissions::from_mode(0o555)).unwrap();
    let blocked = fs::File::create(probe.join("x")).is_err();
    fs::set_permissions(&probe, fs::Permissions::from_mode(0o755)).unwrap();
    blocked
}

fn frame(i: u64) -> Vec<u8> {
    format!(r#"{{"type":"orderbook_delta","sid":1,"seq":{i},"msg":{{"market_ticker":"T"}}}}"#)
        .into_bytes()
}

#[test]
fn tape_writer_survives_a_failing_disk_and_loses_nothing() {
    let root = scratch("degr-tape");
    if !can_block_writes(&root) {
        eprintln!("directory permissions are not enforced for this user; skipping");
        return;
    }
    let mut w = TapeWriter::open(
        &root,
        STREAM_KALSHI,
        WriterConfig {
            block_interval_ns: 0,
            ..WriterConfig::default()
        },
        StepClock::new(1_790_000_000_000_000_000, 1, 1_000_000),
    )
    .unwrap();
    let dir = root.join("tape").join("kalshi");
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o555)).unwrap();
    for i in 0..50 {
        w.append(KIND_WS_FRAME, &frame(i));
    }
    for _ in 0..3 {
        assert!(
            w.tick(true).is_err(),
            "segment cannot be opened while the disk refuses"
        );
    }
    assert!(w.buffered_bytes() > 0, "records stay buffered");
    for i in 50..80 {
        w.append(KIND_WS_FRAME, &frame(i));
    }
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
    w.tick(true).unwrap();
    w.close().unwrap();
    let recs = tape::read_all_records(&tape::list_segments(&dir, false)).unwrap();
    let seqs: Vec<u64> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_WS_FRAME)
        .map(|(_, r)| {
            let v: serde_json::Value = serde_json::from_slice(&r.payload).unwrap();
            v["seq"].as_u64().unwrap()
        })
        .collect();
    assert_eq!(seqs, (0..80).collect::<Vec<_>>());
    assert!(tape::verify_stream(&dir).iter().all(|r| r.ok));
}

#[test]
fn writer_thread_degrades_retries_and_recovers() {
    let root = scratch("degr-thread");
    if !can_block_writes(&root) {
        eprintln!("directory permissions are not enforced for this user; skipping");
        return;
    }
    let clock = SystemClock::new();
    let w = TapeWriter::open(&root, STREAM_KALSHI, WriterConfig::default(), clock).unwrap();
    let dir = root.join("tape").join("kalshi");
    let (producer, consumer) = queue(10_000, 1 << 26);
    let stats = Arc::new(SharedStats::new(
        "00".into(),
        0,
        "reconnect",
        "shared",
        producer.shared.clone(),
    ));
    let st2 = stats.clone();
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o555)).unwrap();
    let h = thread::spawn(move || {
        writer_loop(
            w,
            consumer,
            st2,
            WriterOpts {
                checkpoint_every: Duration::from_secs(60),
                drop_report_every: Duration::from_secs(1),
                buffer_cap: 1 << 26,
                retry: Duration::from_millis(100),
            },
        )
    });
    for i in 0..200u64 {
        let (wall, mono) = clock.stamp();
        assert!(producer.push_frame(Item {
            kind: KIND_WS_FRAME,
            conn_gen: 1,
            wall_ns: wall,
            mono_ns: mono,
            payload: frame(i),
            market: Some("T".into()),
        }));
    }
    wait_until("degraded flag", Duration::from_secs(10), || {
        stats.degraded.load(Ordering::Relaxed)
    });
    assert!(!stats.writer_error.lock().unwrap().is_empty());
    fs::set_permissions(&dir, fs::Permissions::from_mode(0o755)).unwrap();
    wait_until("recovered", Duration::from_secs(10), || {
        !stats.degraded.load(Ordering::Relaxed)
    });
    drop(producer);
    h.join().unwrap();
    let recs = tape::read_all_records(&tape::list_segments(&dir, false)).unwrap();
    assert_eq!(
        recs.iter().filter(|(_, r)| r.kind == KIND_WS_FRAME).count(),
        200
    );
    assert!(recs.iter().any(|(_, r)| r.kind == KIND_WS_CTL
        && serde_json::from_slice::<serde_json::Value>(&r.payload).unwrap()["ev"]
            == "writer_recovered"));
    assert!(tape::verify_stream(&dir).iter().all(|r| r.ok));
}
