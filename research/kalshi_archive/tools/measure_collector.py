#!/usr/bin/env python3
"""Measure the REAL collector binary under synthetic load: CPU, RSS, disk write rate, compression, fsync cost.

Drives `momento-tape` against the scripted mock exchange from tests/test_chaos_system.py (loopback only,
no Kalshi, no credentials). Reports what was measured and what was not; the load is synthetic, so the
numbers bound the collector's own overhead, not Kalshi's real update rates.

    ROLLER/.venv/bin/python research/kalshi_archive/tools/measure_collector.py --seconds 30 --rate 5000 --out report.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "python"))
sys.path.insert(0, str(HERE.parent / "python" / "tests"))
import test_chaos_system as X  # noqa: E402  (mock exchange + helpers)

from momento_archive import storage as ST  # noqa: E402
from momento_archive import tape as T  # noqa: E402


def sample(pid: int) -> tuple[float, int]:
    out = subprocess.run(["ps", "-o", "%cpu=,rss=", "-p", str(pid)], capture_output=True, text=True).stdout.split()
    return (float(out[0]), int(out[1]) * 1024) if len(out) == 2 else (0.0, 0)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=int, default=30)
    ap.add_argument("--rate", type=int, default=5000, help="target frames/s (best effort; Python sender)")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if X.BINARY is None:
        print("collector binary not built")
        return 2
    root = Path(tempfile.mkdtemp(prefix="measure_collector_"))
    done = threading.Event()
    sent = {"n": 0, "t0": None, "t1": None}

    def plan(idx, c):
        c.pump_commands()
        sid = c.sids["orderbook_delta"]
        sent["t0"] = time.time()
        deadline = sent["t0"] + args.seconds
        batch = max(1, args.rate // 100)
        while time.time() < deadline:
            t = time.time()
            c.stream(batch, sid=sid)
            sent["n"] += batch
            sleep = 0.01 - (time.time() - t)
            if sleep > 0:
                time.sleep(sleep)
        sent["t1"] = time.time()
        done.set()
        time.sleep(20)

    ex = X.Exchange(plan)
    X.write_registry(root)
    p = X.start_collector(root, ex.port)
    cpu, rss = [], []
    try:
        t_start = time.time()
        while not done.is_set() and time.time() - t_start < args.seconds + 60:
            c, r = sample(p.pid)
            cpu.append(c)
            rss.append(r)
            time.sleep(0.5)
        time.sleep(2)
        health = {}
        try:
            health = json.loads((root / "health" / "collector.json").read_text())
        except (OSError, ValueError):
            pass
        X.stop_collector(p)
    finally:
        if p.poll() is None:
            p.kill()
        ex.close()
    rep = ST.stream_report(root, "kalshi")["total"]
    elapsed = (sent["t1"] or time.time()) - (sent["t0"] or time.time())
    frames = sum(1 for _, r in T.iter_records(T.list_segments(root / "tape" / "kalshi")) if r.kind == T.KIND_WS_FRAME)
    result = {
        "load": {"target_frames_per_s": args.rate, "seconds": args.seconds, "frames_sent_after_snapshots": sent["n"],
                 "achieved_frames_per_s": round(sent["n"] / elapsed, 1) if elapsed else None, "synthetic": True},
        "recorded": {"ws_frames_on_tape": frames, "dropped_total": health.get("drops_total"),
                     "lossless": health.get("drops_total") == 0 and frames >= sent["n"]},
        "collector_cpu_percent": {"mean": round(sum(cpu) / len(cpu), 1) if cpu else None, "max": max(cpu) if cpu else None},
        "collector_rss_mb": {"max": round(max(rss) / 1e6, 1) if rss else None},
        "tape": {"compressed_bytes": rep["compressed_bytes"], "uncompressed_bytes": rep["uncompressed_bytes"],
                 "compression_ratio": round(rep["ratio"], 2) if rep["ratio"] else None,
                 "disk_write_mb_per_s": round(rep["file_bytes"] / 1e6 / elapsed, 3) if elapsed else None,
                 "bytes_per_frame_on_disk": round(rep["file_bytes"] / frames, 1) if frames else None},
        "queue_depth_at_end": health.get("queue_depth"),
        "not_measured": ["real Kalshi update rates", "network bandwidth from Kalshi", "real ENOSPC", "idle-sleep behaviour"],
    }
    shutil.rmtree(root, ignore_errors=True)
    text = json.dumps(result, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
