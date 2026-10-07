"""Rust collector <-> Python reference conformance (tape_v1).

Skips when the collector binary has not been built (`cargo build --release --offline` inside
research/kalshi_archive/collector). The Rust side of the same contract is
collector/tests/tape_conformance.rs (Rust reads a Python-written fixture and continues it).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from momento_archive import tape as T

COLLECTOR = Path(__file__).resolve().parents[2] / "collector"
BINARIES = [COLLECTOR / "target" / "release" / "momento-tape", COLLECTOR / "target" / "debug" / "momento-tape"]


@pytest.fixture(scope="module")
def binary() -> Path:
    for b in BINARIES:
        if b.exists():
            return b
    pytest.skip("momento-tape binary not built (cargo build --release --offline in collector/)")


@pytest.fixture()
def selftest_root(binary: Path, tmp_path: Path) -> Path:
    out = subprocess.run([str(binary), "selftest-write", "--out", str(tmp_path)],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return tmp_path


# (segment_seq, kind, conn_gen, rec_idx, wall_ns, mono_ns, payload) -- JSON kinds are parsed,
# WS_FRAME is the exact text, HTTP_RESP the exact bytes. Pinned from `momento-tape selftest-write`.
EXPECTED = [
    (1, 2, 1, 0, 1790000000003000000, 3001000, {'conn_gen': 1, 'ev': 'connect'}),
    (1, 1, 1, 1, 1790000000001000000, 1005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":1,"sid":1,"type":"orderbook_delta"}'),
    (1, 1, 1, 2, 1790000000002000000, 2005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":2,"sid":1,"type":"orderbook_delta"}'),
    (1, 1, 1, 3, 1790000000003000000, 3005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":3,"sid":1,"type":"orderbook_delta"}'),
    (1, 1, 1, 4, 1790000000004000000, 4005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":4,"sid":1,"type":"orderbook_delta"}'),
    (1, 1, 1, 5, 1790000000005000000, 5005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":5,"sid":1,"type":"orderbook_delta"}'),
    (1, 4, 1, 6, 1790000000004000000, 4001000, {'ev': 'SEQ_GAP', 'expected': 6, 'got': 8, 'sid': 1}),
    (1, 1, 1, 7, 1790000000006000000, 6005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-TOR","price_dollars":"0.6000","side":"yes"},"seq":8,"sid":1,"type":"orderbook_delta"}'),
    (1, 1, 1, 8, 1790000000007000000, 7005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-TOR","price_dollars":"0.6000","side":"yes"},"seq":9,"sid":1,"type":"orderbook_delta"}'),
    (1, 5, 1, 9, 1790000000005000000, 5001000, {'chain': 'dca9deafcb95632c6d05dda82e5c5cd626369c91ed2da285805249cbb65fed00', 'n_records': 9, 'queue_depth': 0, 'seg': 1}),
    (1, 3, 1, 10, 1790000000006000000, 6001000, b'T\x00\x00\x00{"attempt":1,"method":"GET","source":"kalshi_rest","status":200,"url":"https://x/y"}{"orderbook":{}}'),
    (1, 6, 1, 11, 1790000000007000000, 7001000, {'registry_version': 1, 'tickers': ['KXNBAGAME-26OCT06MIATOR-MIA', 'KXNBAGAME-26OCT06MIATOR-TOR']}),
    (1, 7, 1, 12, 1790000000008000000, 8001000, {'chain': 'e359fc2fedb76cbb40ded9f84cb649141620c5a48442466fd57d32396fc4e095', 'first_rec_idx': 0, 'last_rec_idx': 11, 'market_index': {'KXNBAGAME-26OCT06MIATOR-MIA': {'first_rec_idx': 1, 'last_rec_idx': 5, 'n': 5}, 'KXNBAGAME-26OCT06MIATOR-TOR': {'first_rec_idx': 7, 'last_rec_idx': 8, 'n': 2}}, 'n_records': 12}),
    (2, 1, 1, 13, 1790000000008000000, 8005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":10,"sid":1,"type":"orderbook_delta"}'),
    (2, 1, 1, 14, 1790000000009000000, 9005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":11,"sid":1,"type":"orderbook_delta"}'),
    (2, 1, 1, 15, 1790000000010000000, 10005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-MIA","price_dollars":"0.6000","side":"yes"},"seq":12,"sid":1,"type":"orderbook_delta"}'),
    (2, 7, 1, 16, 1790000000011000000, 11001000, {'chain': '86668e56312b0e8786c97465da5183d57bbeaae3223211fbafab4fecfde4b974', 'first_rec_idx': 13, 'last_rec_idx': 15, 'market_index': {'KXNBAGAME-26OCT06MIATOR-MIA': {'first_rec_idx': 13, 'last_rec_idx': 15, 'n': 3}}, 'n_records': 3}),
    (3, 4, 1, 17, 1790003600003000000, 3000500, {'ev': 'PROCESS_RESTART', 'incarnation_id': '33333333333333333333333333333333'}),
    (3, 2, 2, 18, 1790003600004000000, 4000500, {'conn_gen': 2, 'ev': 'connect'}),
    (3, 1, 2, 19, 1790003600004000000, 4005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-TOR","price_dollars":"0.6000","side":"yes"},"seq":1,"sid":1,"type":"orderbook_delta"}'),
    (3, 1, 2, 20, 1790003600005000000, 5005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-TOR","price_dollars":"0.6000","side":"yes"},"seq":2,"sid":1,"type":"orderbook_delta"}'),
    (3, 1, 2, 21, 1790003600006000000, 6005000, '{"msg":{"delta_fp":"1.00","market_ticker":"KXNBAGAME-26OCT06MIATOR-TOR","price_dollars":"0.6000","side":"yes"},"seq":3,"sid":1,"type":"orderbook_delta"}'),
    (3, 7, 2, 22, 1790003600005000000, 5000500, {'chain': '70ebd1cb4c2315b4daa87f597ae71cf991bf15f81f01faa9158e21257827f355', 'first_rec_idx': 17, 'last_rec_idx': 21, 'market_index': {'KXNBAGAME-26OCT06MIATOR-TOR': {'first_rec_idx': 19, 'last_rec_idx': 21, 'n': 3}}, 'n_records': 5}),
]


def _actual(stream_dir: Path):
    out = []
    for header, rec in T.iter_records(T.list_segments(stream_dir)):
        if rec.kind == T.KIND_WS_FRAME:
            payload = rec.payload.decode()
        elif rec.kind == T.KIND_HTTP_RESP:
            payload = rec.payload
        else:
            payload = json.loads(rec.payload)
        out.append((header.segment_seq, rec.kind, rec.conn_gen, rec.rec_idx, rec.wall_ns, rec.mono_ns, payload))
    return out


def test_rust_selftest_tape_verifies_with_the_python_reference(selftest_root: Path):
    stream = selftest_root / "tape" / "kalshi"
    reports = T.verify_stream(stream)
    assert len(reports) == 3
    assert all(r.ok for r in reports), [r.errors for r in reports]
    assert all(r.sealed for r in reports)
    # fixed ids from the selftest: incarnation 0x11 then 0x33 after the restart
    segs = [T.read_segment(p) for p in T.list_segments(stream)]
    assert [s.header.incarnation_id for s in segs] == [bytes([0x11]) * 16, bytes([0x11]) * 16, bytes([0x33]) * 16]
    assert all(s.header.boot_id == bytes([0x22]) * 16 for s in segs)
    assert all(s.header.stream_kind == T.STREAM_KALSHI for s in segs)


def test_rust_selftest_records_equal_the_expected_list(selftest_root: Path):
    assert _actual(selftest_root / "tape" / "kalshi") == EXPECTED


def test_selftest_is_byte_deterministic(binary: Path, tmp_path: Path):
    outs = []
    for name in ("a", "b"):
        root = tmp_path / name
        subprocess.run([str(binary), "selftest-write", "--out", str(root)], check=True, capture_output=True, timeout=60)
        outs.append([p.read_bytes() for p in T.list_segments(root / "tape" / "kalshi")])
    assert outs[0] == outs[1]


def test_python_writer_continues_a_rust_written_tape(selftest_root: Path):
    stream = selftest_root / "tape" / "kalshi"
    before = _actual(stream)
    last_idx = before[-1][3]
    w = T.TapeWriter(selftest_root, T.STREAM_KALSHI, market_of=T.market_of_ws_frame, block_interval_s=0.0)
    assert w.conn_gen >= 2                       # conn_gen recovered from the Rust tape
    w.new_connection()
    w.append(T.KIND_WS_FRAME, json.dumps({"type": "orderbook_delta", "sid": 1, "seq": 1,
                                          "msg": {"market_ticker": "X"}}).encode())
    w.close()
    reports = T.verify_stream(stream)
    assert len(reports) == 4 and all(r.ok for r in reports), [r.errors for r in reports]
    after = _actual(stream)
    assert after[: len(before)] == before        # nothing sealed was rewritten
    assert [r[3] for r in after] == list(range(len(after)))
    assert after[-3][3] == last_idx + 1          # PROCESS_RESTART continues rec_idx
    assert after[-3][6]["ev"] == "PROCESS_RESTART"


def test_python_recovers_a_rust_tape_with_a_torn_tail(binary: Path, tmp_path: Path):
    # Rust writes via selftest; we then simulate a crash by appending garbage to an unsealed copy.
    subprocess.run([str(binary), "selftest-write", "--out", str(tmp_path)], check=True, capture_output=True, timeout=60)
    stream = tmp_path / "tape" / "kalshi"
    last = T.list_segments(stream)[-1]
    open_path = last.with_name(last.name + ".open")
    last.rename(open_path)
    raw = open_path.read_bytes()
    seal_block_start = None
    pos = T.HEADER_LEN
    while pos < len(raw):
        comp_len = int.from_bytes(raw[pos:pos + 4], "little")
        seal_block_start = pos
        pos += 8 + comp_len
    open_path.write_bytes(raw[:seal_block_start] + (999).to_bytes(4, "little") + (4000).to_bytes(4, "little") + b"partial")
    w = T.TapeWriter(tmp_path, T.STREAM_KALSHI, market_of=T.market_of_ws_frame, block_interval_s=0.0)
    w.close()
    reports = T.verify_stream(stream)
    assert all(r.ok for r in reports), [r.errors for r in reports]
    evs = [rec.json()["ev"] for _, rec in T.iter_records(T.list_segments(stream)) if rec.kind == T.KIND_QUALITY]
    assert "TORN_TAIL_TRUNCATED" in evs and "UNSEALED_RECOVERED" in evs


def test_binary_reports_a_version(binary: Path):
    out = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0 and out.stdout.startswith("momento-tape ")
