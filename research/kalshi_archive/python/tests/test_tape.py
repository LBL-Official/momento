"""Tape v1 conformance: round trip, torn tail, corruption, chain, restart idempotency."""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import pytest

from momento_archive import tape as T


class FakeClock:
    def __init__(self, wall_ns: int = 1_790_000_000_000_000_000):
        self.wall = wall_ns
        self.mono = 1_000

    def __call__(self):
        self.wall += 1_000_000
        self.mono += 1_000_000
        return self.wall, self.mono


def frame(i: int, ticker: str = "KXNBAGAME-26OCT06MIATOR-MIA") -> bytes:
    return json.dumps({"type": "orderbook_delta", "sid": 1, "seq": i,
                       "msg": {"market_ticker": ticker, "price_dollars": "0.6000",
                               "delta_fp": "1.00", "side": "yes"}}).encode()


def writer(root: Path, clock=None, **kw) -> T.TapeWriter:
    return T.TapeWriter(root, T.STREAM_KALSHI, market_of=T.market_of_ws_frame,
                        clock=clock or FakeClock(), block_interval_s=0.0, **kw)


def test_round_trip_and_seal(tmp_path):
    w = writer(tmp_path)
    for i in range(1, 201):
        w.append(T.KIND_WS_FRAME, frame(i))
    w.append(T.KIND_QUALITY, json.dumps({"ev": "SEQ_GAP"}).encode())
    w.close()
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    assert len(segs) == 1
    seg = T.read_segment(segs[0])
    assert seg.sealed and not seg.torn_tail
    assert [r.rec_idx for r in seg.records] == list(range(len(seg.records)))
    frames = [r for r in seg.records if r.kind == T.KIND_WS_FRAME]
    assert frames[0].payload == frame(1)            # verbatim bytes
    rep = T.verify_segment(segs[0])
    assert rep.ok, rep.errors
    idx = seg.seal["market_index"]["KXNBAGAME-26OCT06MIATOR-MIA"]
    assert idx["n"] == 200 and idx["first_rec_idx"] == 0


def test_http_resp_payload_round_trip():
    meta = {"source": "kalshi_rest", "status": 200, "url": "https://x/y",
            "req_start_wall_ns": 1, "resp_recv_wall_ns": 2}
    body = b'{"orderbook":{}}'
    m2, b2 = T.parse_http_resp(T.http_resp_payload(meta, body))
    assert m2 == meta and b2 == body


def test_torn_tail_is_recovered_and_marked(tmp_path):
    clock = FakeClock()
    w = writer(tmp_path, clock)
    for i in range(1, 51):
        w.append(T.KIND_WS_FRAME, frame(i))
    w.flush()
    open_path = w._open_path
    good_size = os.path.getsize(open_path)
    # Simulate a crash mid-block: append garbage that looks like the start of a block.
    with open(open_path, "ab") as fh:
        fh.write((999).to_bytes(4, "little") + (4000).to_bytes(4, "little") + b"partial")
    w._lock_fh.close()          # simulate process death releasing the lock
    del w
    w2 = writer(tmp_path, clock)
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    assert len(segs) >= 1
    first = T.read_segment(segs[0])
    assert first.sealed
    evs = [r.json()["ev"] for r in first.records if r.kind == T.KIND_QUALITY]
    assert "TORN_TAIL_TRUNCATED" in evs and "UNSEALED_RECOVERED" in evs
    assert sum(1 for r in first.records if r.kind == T.KIND_WS_FRAME) == 50
    assert T.verify_segment(segs[0]).ok
    # New record continues the index without a hole or duplicate.
    w2.append(T.KIND_WS_FRAME, frame(51))
    w2.close()
    reps = T.verify_stream(tmp_path / "tape" / "kalshi")
    assert all(r.ok for r in reps), [r.errors for r in reps]
    all_idx = [r.rec_idx for _, r in T.iter_records(T.list_segments(tmp_path / "tape" / "kalshi"))]
    assert all_idx == list(range(len(all_idx)))
    assert good_size > T.HEADER_LEN


def test_crash_with_unflushed_block_loses_only_the_memory_block(tmp_path):
    clock = FakeClock()
    w = T.TapeWriter(tmp_path, T.STREAM_KALSHI, clock=clock, block_interval_s=3600.0,
                     checkpoint_every=10**9)
    for i in range(10):
        w.append(T.KIND_WS_FRAME, frame(i))
    w.flush()                                   # durable
    for i in range(10, 15):
        w.append(T.KIND_WS_FRAME, frame(i))     # still in memory
    w._lock_fh.close()
    del w                                       # "crash": the memory block is gone
    w2 = T.TapeWriter(tmp_path, T.STREAM_KALSHI, clock=clock)
    w2.close()
    recs = [r for _, r in T.iter_records(T.list_segments(tmp_path / "tape" / "kalshi"))]
    assert sum(1 for r in recs if r.kind == T.KIND_WS_FRAME) == 10
    assert [r.rec_idx for r in recs] == list(range(len(recs)))


def test_corrupt_middle_block_is_an_error_not_silently_skipped(tmp_path):
    w = writer(tmp_path)
    for i in range(1, 30):
        w.append(T.KIND_WS_FRAME, frame(i))
        w.flush()
    w.close()
    seg = T.list_segments(tmp_path / "tape" / "kalshi")[0]
    raw = bytearray(seg.read_bytes())
    raw[T.HEADER_LEN + 20] ^= 0xFF              # flip a byte inside the first block
    seg.write_bytes(bytes(raw))
    rep = T.verify_segment(seg)
    assert not rep.ok and rep.errors


def test_bit_flip_in_payload_fails_crc_or_zstd_checksum(tmp_path):
    w = writer(tmp_path)
    for i in range(1, 6):
        w.append(T.KIND_WS_FRAME, frame(i))
    w.close()
    seg = T.list_segments(tmp_path / "tape" / "kalshi")[0]
    raw = bytearray(seg.read_bytes())
    raw[-30] ^= 0x01
    seg.write_bytes(bytes(raw))
    assert not T.verify_segment(seg).ok


def test_chain_continues_across_rotation_and_restart(tmp_path):
    clock = FakeClock()
    w = writer(tmp_path, clock, rotate_s=0.0)       # rotate on every tick
    for i in range(1, 25):
        w.append(T.KIND_WS_FRAME, frame(i))
    w.close()
    w2 = writer(tmp_path, clock)                    # restart
    for i in range(25, 40):
        w2.append(T.KIND_WS_FRAME, frame(i))
    w2.close()
    d = tmp_path / "tape" / "kalshi"
    reps = T.verify_stream(d)
    assert len(reps) > 2
    assert all(r.ok for r in reps), [r.errors for r in reps]
    frames = [r for _, r in T.iter_records(T.list_segments(d)) if r.kind == T.KIND_WS_FRAME]
    assert [json.loads(r.payload)["seq"] for r in frames] == list(range(1, 40))


def test_reopen_without_new_data_is_idempotent(tmp_path):
    clock = FakeClock()
    w = writer(tmp_path, clock)
    w.append(T.KIND_WS_FRAME, frame(1))
    w.close()
    before = sorted(p.read_bytes() for p in T.list_segments(tmp_path / "tape" / "kalshi"))
    for _ in range(3):
        writer(tmp_path, clock).close()
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    # Sealed segments from earlier incarnations are never mutated.
    assert before[0] in [p.read_bytes() for p in segs]
    assert all(r.ok for r in T.verify_stream(tmp_path / "tape" / "kalshi"))


def test_second_writer_is_refused(tmp_path):
    w = writer(tmp_path)
    with pytest.raises(T.TapeError):
        writer(tmp_path)
    w.close()


def test_conn_gen_recovered_after_restart(tmp_path):
    clock = FakeClock()
    w = writer(tmp_path, clock)
    g = w.new_connection()
    w.new_connection()
    w.append(T.KIND_WS_FRAME, frame(1))
    w.close()
    w2 = writer(tmp_path, clock)
    assert w2.conn_gen >= g + 1
    w2.close()


def test_random_payloads_survive_verbatim(tmp_path):
    rng = random.Random(7)
    payloads = [bytes(rng.randrange(256) for _ in range(rng.randrange(0, 600))) for _ in range(200)]
    w = T.TapeWriter(tmp_path, T.STREAM_ESPN, clock=FakeClock(), block_interval_s=0.0)
    for p in payloads:
        w.append(T.KIND_HTTP_RESP, p)
    w.close()
    got = [r.payload for _, r in T.iter_records(T.list_segments(tmp_path / "tape" / "espn"))
           if r.kind == T.KIND_HTTP_RESP]
    assert got == payloads


def test_checkpoint_before_any_append_reports_the_new_segment(tmp_path):
    w = writer(tmp_path)
    w.checkpoint({})
    w.close()
    seg = T.read_segment(T.list_segments(tmp_path / "tape" / "kalshi")[0])
    cp = [r for r in seg.records if r.kind == T.KIND_CHECKPOINT][0].json()
    assert cp["seg"] == seg.header.segment_seq and cp["n_records"] == 0
    assert T.verify_segment(T.list_segments(tmp_path / "tape" / "kalshi")[0]).ok


def test_non_json_checkpoint_is_reported_not_raised(tmp_path):
    w = writer(tmp_path)
    w.append(T.KIND_CHECKPOINT, b"not json")
    w.close()
    rep = T.verify_segment(T.list_segments(tmp_path / "tape" / "kalshi")[0])
    assert not rep.ok and any("not JSON" in e for e in rep.errors)


def test_segments_sorted_by_segment_seq_not_path(tmp_path):
    d = tmp_path / "tape" / "kalshi"
    for day, seq in (("2026-10-07", 2), ("2026-10-06", 10), ("2026-10-08", 1)):
        (d / day).mkdir(parents=True, exist_ok=True)
        (d / day / f"seg_{seq:08d}.mkt").write_bytes(b"x")
    order = [int(p.name[4:12]) for p in T.list_segments(d)]
    assert order == [1, 2, 10]
