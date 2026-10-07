"""Generate the Python-written conformance tape used by collector/tests/tape_conformance.rs.

Run (from the repo root) with:
    PYTHONPATH=research/kalshi_archive/python ROLLER/.venv/bin/python \
        research/kalshi_archive/schemas/fixtures/make_python_tape_fixture.py

Everything is deterministic (fixed incarnation/boot ids, step clock). The tape covers: header +
blocks + CHECKPOINT + HTTP_RESP + REGISTRY + SEAL with market_index, a rotation, a clean restart
(PROCESS_RESTART), and a crash with a torn tail that the next incarnation recovers
(TORN_TAIL_TRUNCATED + UNSEALED_RECOVERED). `expected.json` is the Python reader's view of it.
"""

from __future__ import annotations

import base64
import json
import shutil
import sys
from pathlib import Path

from momento_archive import tape as T

OUT = Path(__file__).resolve().parent / "python_written"
BASE_WALL = 1_790_000_000_000_000_000


class StepClock:
    def __init__(self, wall: int, mono: int):
        self.wall, self.mono = wall, mono

    def __call__(self):
        self.wall += 1_000_000
        self.mono += 1_000_000
        return self.wall, self.mono


def frame(seq: int, ticker: str, sid: int = 1) -> bytes:
    return json.dumps({"type": "orderbook_delta", "sid": sid, "seq": seq,
                       "msg": {"market_ticker": ticker, "price_dollars": "0.6000",
                               "delta_fp": "1.00", "side": "yes"}}).encode()


MIA = "KXNBAGAME-26OCT06MIATOR-MIA"
TOR = "KXNBAGAME-26OCT06MIATOR-TOR"


def writer(inc: int, clock: StepClock) -> T.TapeWriter:
    return T.TapeWriter(OUT, T.STREAM_KALSHI, market_of=T.market_of_ws_frame, clock=clock,
                        block_interval_s=0.0, checkpoint_every=7,
                        incarnation_id=bytes([inc]) * 16, boot_id=bytes([0xB0]) * 16)


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    # --- incarnation 1: rotation, checkpoints, http + registry records
    w = writer(0xA1, StepClock(BASE_WALL, 1_000))
    w.new_connection()
    w.append(T.KIND_WS_CTL, json.dumps({"ev": "connect", "conn_gen": 1}).encode())
    for i in range(1, 13):
        w.append(T.KIND_WS_FRAME, frame(i, MIA if i % 2 else TOR))
    w.append(T.KIND_QUALITY, json.dumps({"ev": "SEQ_GAP", "sid": 1, "expected": 13, "got": 15}).encode())
    meta = {"source": "kalshi_rest", "method": "GET", "url": "https://x/y", "status": 200,
            "date_header": "Mon, 05 Oct 2026 12:00:00 GMT", "req_start_wall_ns": 1, "resp_recv_wall_ns": 2,
            "attempt": 1, "error": None}
    w.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, b'{"orderbook":{"yes":[],"no":[]}}'))
    w.append(T.KIND_REGISTRY, json.dumps({"registry_version": 1, "tickers": [MIA, TOR]}).encode())
    w.rotate()
    for i in range(15, 20):
        w.append(T.KIND_WS_FRAME, frame(i, MIA))
    w.close()
    # --- incarnation 2: clean restart, then a crash (no seal) with a torn final block
    w = writer(0xA2, StepClock(BASE_WALL + 3_600_000_000_000, 500))
    w.new_connection()
    for i in range(1, 6):
        w.append(T.KIND_WS_FRAME, frame(i, TOR, sid=2))
    w.flush()
    open_path = w._open_path
    with open(open_path, "ab") as fh:
        fh.write((999).to_bytes(4, "little") + (4000).to_bytes(4, "little") + b"partial")
    w._lock_fh.close()  # process death releases the lock
    del w
    # --- incarnation 3: recovers the torn segment, continues
    w = writer(0xA3, StepClock(BASE_WALL + 7_200_000_000_000, 250))
    w.new_connection()
    for i in range(1, 4):
        w.append(T.KIND_WS_FRAME, frame(i, MIA, sid=3))
    w.close()

    stream = OUT / "tape" / "kalshi"
    reps = T.verify_stream(stream)
    assert reps and all(r.ok for r in reps), [r.errors for r in reps]
    segs = []
    for p in T.list_segments(stream):
        seg = T.read_segment(p)
        h = seg.header
        segs.append({
            "file": str(p.relative_to(OUT)),
            "header": {"stream_kind": h.stream_kind, "segment_seq": h.segment_seq,
                       "first_rec_idx": h.first_rec_idx, "created_wall_ns": h.created_wall_ns,
                       "created_mono_ns": h.created_mono_ns, "incarnation_id": h.incarnation_id.hex(),
                       "boot_id": h.boot_id.hex(), "prev_chain": h.prev_chain.hex()},
            "chain_end": seg.chain_end.hex(),
            "records": [{"kind": r.kind, "conn_gen": r.conn_gen, "rec_idx": r.rec_idx, "wall_ns": r.wall_ns,
                         "mono_ns": r.mono_ns, "payload_b64": base64.b64encode(r.payload).decode()}
                        for r in seg.records],
        })
    (OUT / "expected.json").write_text(json.dumps({"python_verify": "ok", "segments": segs}, indent=1) + "\n")
    # drop the lock files: not part of the format
    for p in stream.glob(".writer.lock"):
        p.unlink()
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"wrote {len(segs)} segments, {total} bytes under {OUT}")


if __name__ == "__main__":
    sys.exit(main())
