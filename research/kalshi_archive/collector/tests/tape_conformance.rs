//! Byte-level conformance with the Python reference (`momento_archive/tape.py`,
//! `schemas/tape_v1.md`):
//!   * the Rust reader reads a tape written by the PYTHON writer (rotation, checkpoints,
//!     HTTP_RESP, REGISTRY, clean restart, torn-tail recovery) and re-verifies chain and records;
//!   * the Rust WRITER continues that Python-written tape (recovery, rec_idx, conn_gen, chain);
//!   * `selftest-write` output is deterministic and pinned.

mod common;

use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

use common::scratch;
use momento_tape::selftest::selftest_write;
use momento_tape::tape::{
    self, KIND_QUALITY, KIND_WS_FRAME, STREAM_KALSHI, SystemClock, TapeWriter, WriterConfig, hex,
};
use serde_json::Value;
use sha2::{Digest, Sha256};

fn fixture() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../schemas/fixtures/python_written")
}

fn copy_dir(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for e in fs::read_dir(from).unwrap().flatten() {
        let p = e.path();
        if p.is_dir() {
            copy_dir(&p, &to.join(e.file_name()));
        } else {
            fs::copy(&p, to.join(e.file_name())).unwrap();
        }
    }
}

fn b64(s: &str) -> Vec<u8> {
    const T: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = Vec::new();
    let (mut acc, mut bits) = (0u32, 0);
    for c in s.bytes().filter(|c| *c != b'=') {
        acc = (acc << 6) | T.iter().position(|t| *t == c).unwrap() as u32;
        bits += 6;
        if bits >= 8 {
            bits -= 8;
            out.push((acc >> bits) as u8);
            acc &= (1 << bits) - 1;
        }
    }
    out
}

fn python() -> Option<(PathBuf, PathBuf)> {
    let py = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../../ROLLER/.venv/bin/python");
    let pkg = Path::new(env!("CARGO_MANIFEST_DIR")).join("../python");
    (py.exists() && pkg.join("momento_archive/tape.py").exists()).then_some((py, pkg))
}

fn python_verify(stream_dir: &Path) {
    let Some((py, pkg)) = python() else {
        eprintln!("python reference not available; skipping cross-check");
        return;
    };
    let code = format!(
        "import sys\nfrom momento_archive import tape as T\nr=T.verify_stream({:?})\n\
         bad=[(x.path,x.errors) for x in r if not x.ok]\nprint(bad)\nsys.exit(1 if bad or not r else 0)\n",
        stream_dir.display().to_string()
    );
    let out = Command::new(py)
        .env("PYTHONPATH", pkg)
        .args(["-c", &code])
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "python verify_stream rejected the tape: {}{}",
        String::from_utf8_lossy(&out.stdout),
        String::from_utf8_lossy(&out.stderr)
    );
}

#[test]
fn rust_reader_reads_and_reverifies_the_python_written_tape() {
    let stream = fixture().join("tape").join("kalshi");
    let reps = tape::verify_stream(&stream);
    assert_eq!(reps.len(), 4);
    assert!(reps.iter().all(|r| r.ok && r.sealed), "{reps:?}");

    let expected: Value =
        serde_json::from_str(&fs::read_to_string(fixture().join("expected.json")).unwrap())
            .unwrap();
    let segs = expected["segments"].as_array().unwrap();
    let paths = tape::list_segments(&stream, false);
    assert_eq!(paths.len(), segs.len());
    let mut prev_chain = tape::ZERO_CHAIN;
    for (p, e) in paths.iter().zip(segs) {
        let seg = tape::read_segment(p).unwrap();
        let h = &e["header"];
        assert_eq!(
            seg.header.stream_kind as u64,
            h["stream_kind"].as_u64().unwrap()
        );
        assert_eq!(seg.header.segment_seq, h["segment_seq"].as_u64().unwrap());
        assert_eq!(
            seg.header.first_rec_idx,
            h["first_rec_idx"].as_u64().unwrap()
        );
        assert_eq!(
            seg.header.created_wall_ns,
            h["created_wall_ns"].as_i64().unwrap()
        );
        assert_eq!(
            seg.header.created_mono_ns,
            h["created_mono_ns"].as_u64().unwrap()
        );
        assert_eq!(
            hex(&seg.header.incarnation_id),
            h["incarnation_id"].as_str().unwrap()
        );
        assert_eq!(hex(&seg.header.boot_id), h["boot_id"].as_str().unwrap());
        assert_eq!(
            hex(&seg.header.prev_chain),
            h["prev_chain"].as_str().unwrap()
        );
        assert_eq!(
            seg.header.prev_chain, prev_chain,
            "chain continues across segments"
        );
        assert_eq!(hex(&seg.chain_end), e["chain_end"].as_str().unwrap());
        prev_chain = seg.chain_end;
        let recs = e["records"].as_array().unwrap();
        assert_eq!(seg.records.len(), recs.len());
        for (r, x) in seg.records.iter().zip(recs) {
            assert_eq!(r.kind as u64, x["kind"].as_u64().unwrap());
            assert_eq!(r.conn_gen as u64, x["conn_gen"].as_u64().unwrap());
            assert_eq!(r.rec_idx, x["rec_idx"].as_u64().unwrap());
            assert_eq!(r.wall_ns, x["wall_ns"].as_i64().unwrap());
            assert_eq!(r.mono_ns, x["mono_ns"].as_u64().unwrap());
            assert_eq!(
                r.payload,
                b64(x["payload_b64"].as_str().unwrap()),
                "payload bytes at rec {}",
                r.rec_idx
            );
        }
    }
    // the interesting content really is there
    let all = tape::read_all_records(&paths).unwrap();
    let evs: Vec<String> = all
        .iter()
        .filter(|(_, r)| r.kind == KIND_QUALITY)
        .map(|(_, r)| r.json().unwrap()["ev"].as_str().unwrap().to_string())
        .collect();
    for want in [
        "SEQ_GAP",
        "PROCESS_RESTART",
        "TORN_TAIL_TRUNCATED",
        "UNSEALED_RECOVERED",
    ] {
        assert!(evs.contains(&want.to_string()), "{want} missing: {evs:?}");
    }
    assert!(all.iter().any(|(_, r)| r.kind == tape::KIND_HTTP_RESP));
    assert!(all.iter().any(|(_, r)| r.kind == tape::KIND_REGISTRY));
    assert!(all.iter().any(|(_, r)| r.kind == tape::KIND_CHECKPOINT));
    let (meta, body) = {
        let r = all
            .iter()
            .find(|(_, r)| r.kind == tape::KIND_HTTP_RESP)
            .unwrap();
        let (m, b) = tape::parse_http_resp(&r.1.payload).unwrap();
        (m, b.to_vec())
    };
    assert_eq!(meta["status"], 200);
    assert_eq!(body, br#"{"orderbook":{"yes":[],"no":[]}}"#);
    // seal market index agrees with a recount of the frames in that segment
    for p in &paths {
        let seg = tape::read_segment(p).unwrap();
        let mut recount = std::collections::BTreeMap::<String, u64>::new();
        for r in seg.records.iter().filter(|r| r.kind == KIND_WS_FRAME) {
            if let Some(t) = tape::market_of_ws_frame(&r.payload) {
                *recount.entry(t).or_default() += 1;
            }
        }
        let idx = seg.seal().unwrap()["market_index"].clone();
        let from_seal: std::collections::BTreeMap<String, u64> = idx
            .as_object()
            .unwrap()
            .iter()
            .map(|(k, v)| (k.clone(), v["n"].as_u64().unwrap()))
            .collect();
        assert_eq!(from_seal, recount, "{}", p.display());
    }
}

#[test]
fn rust_writer_continues_a_python_written_tape() {
    let root = scratch("conf-continue");
    copy_dir(&fixture().join("tape"), &root.join("tape"));
    let dir = root.join("tape").join("kalshi");
    let before = tape::read_all_records(&tape::list_segments(&dir, false)).unwrap();
    let last = before.last().unwrap().1.clone();
    let max_gen = before.iter().map(|(_, r)| r.conn_gen).max().unwrap();

    let mut w = TapeWriter::open(
        &root,
        STREAM_KALSHI,
        WriterConfig {
            block_interval_ns: 0,
            ..WriterConfig::default()
        },
        SystemClock::new(),
    )
    .unwrap();
    assert!(
        w.conn_gen() >= max_gen,
        "conn_gen continues from the Python tape"
    );
    assert!(w.next_rec_idx() > last.rec_idx);
    let g = w.new_connection();
    assert_eq!(g, max_gen + 1);
    for i in 0..10u64 {
        w.append_with(
            KIND_WS_FRAME,
            format!(
                r#"{{"type":"orderbook_delta","sid":9,"seq":{i},"msg":{{"market_ticker":"X"}}}}"#
            )
            .as_bytes(),
            tape::Append {
                conn_gen: Some(g),
                market: Some("X"),
                ..Default::default()
            },
        );
    }
    w.close().unwrap();
    let reps = tape::verify_stream(&dir);
    assert!(reps.iter().all(|r| r.ok), "{reps:?}");
    assert_eq!(reps.len(), 5);
    let all = tape::read_all_records(&tape::list_segments(&dir, false)).unwrap();
    assert!(
        all.iter()
            .enumerate()
            .all(|(i, (_, r))| r.rec_idx == i as u64),
        "rec_idx contiguous"
    );
    assert!(all.iter().any(|(_, r)| r.kind == KIND_QUALITY
        && r.json().unwrap()["ev"] == "PROCESS_RESTART"
        && r.rec_idx > last.rec_idx));
    // and the Python reference accepts the mixed Python+Rust tape
    python_verify(&dir);
}

#[test]
fn rust_recovers_a_torn_tail_exactly_like_the_python_writer() {
    // Build a Rust tape, tear it, let the Rust writer recover, then let PYTHON verify.
    let root = scratch("conf-torn");
    let mut w = TapeWriter::open(
        &root,
        STREAM_KALSHI,
        WriterConfig {
            block_interval_ns: 0,
            ..WriterConfig::default()
        },
        SystemClock::new(),
    )
    .unwrap();
    for i in 0..30u64 {
        w.append(
            KIND_WS_FRAME,
            format!(r#"{{"seq":{i},"msg":{{"market_ticker":"T"}}}}"#).as_bytes(),
        );
    }
    w.flush().unwrap();
    let open = tape::list_segments(&root.join("tape/kalshi"), true)
        .pop()
        .unwrap();
    use std::io::Write;
    let mut f = fs::OpenOptions::new().append(true).open(&open).unwrap();
    f.write_all(&999u32.to_le_bytes()).unwrap();
    f.write_all(&4000u32.to_le_bytes()).unwrap();
    f.write_all(b"partial").unwrap();
    drop(f);
    drop(w);
    let mut w2 = TapeWriter::open(
        &root,
        STREAM_KALSHI,
        WriterConfig::default(),
        SystemClock::new(),
    )
    .unwrap();
    w2.close().unwrap();
    python_verify(&root.join("tape/kalshi"));
    let recs =
        tape::read_all_records(&tape::list_segments(&root.join("tape/kalshi"), false)).unwrap();
    let evs: Vec<String> = recs
        .iter()
        .filter(|(_, r)| r.kind == KIND_QUALITY)
        .map(|(_, r)| r.json().unwrap()["ev"].as_str().unwrap().to_string())
        .collect();
    assert_eq!(
        evs,
        [
            "TORN_TAIL_TRUNCATED",
            "UNSEALED_RECOVERED",
            "PROCESS_RESTART"
        ]
    );
}

/// SHA-256 over every segment's header bytes and record bodies (compression-independent).
fn logical_digest(stream: &Path) -> String {
    let mut h = Sha256::new();
    for p in tape::list_segments(stream, false) {
        let seg = tape::read_segment(&p).unwrap();
        h.update(tape::encode_header(&seg.header));
        for r in &seg.records {
            h.update(r.body());
        }
    }
    hex(&h.finalize())
}

#[test]
fn selftest_write_is_deterministic_and_verifies() {
    let a = scratch("conf-self-a");
    let b = scratch("conf-self-b");
    selftest_write(&a).unwrap();
    selftest_write(&b).unwrap();
    let (da, db) = (a.join("tape/kalshi"), b.join("tape/kalshi"));
    let reps = tape::verify_stream(&da);
    assert_eq!(reps.len(), 3);
    assert!(reps.iter().all(|r| r.ok && r.sealed), "{reps:?}");
    // identical bytes, run to run
    let pa = tape::list_segments(&da, false);
    let pb = tape::list_segments(&db, false);
    assert_eq!(pa.len(), pb.len());
    for (x, y) in pa.iter().zip(&pb) {
        assert_eq!(
            fs::read(x).unwrap(),
            fs::read(y).unwrap(),
            "{}",
            x.display()
        );
    }
    // pinned: any change to the wire format or the selftest content must be deliberate
    assert_eq!(
        logical_digest(&da),
        "f21c8e48ba582b06b9a204faf02db6ad89915e18ea5cc0dfddb830ebaed8a0c9",
        "selftest logical digest changed"
    );
    python_verify(&da);
}
