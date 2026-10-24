"""Parallel filtered extraction of the kalshi tape (winner markets + control/quality) to per-segment Parquet.

Usage: python -m lgm.extract [--days 2026-10-20 ...] [--workers 8]
Output: $LGM_DATA/extract/kalshi/<day>/seg_NNNNNNNN.parquet  (frames)
        $LGM_DATA/extract/kalshi/<day>/seg_NNNNNNNN.json     (header, seq ranges, anomalies, frame-type counts)
Resumable: a segment whose .json exists is skipped (the .json is written last).
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import DATA
from .tapefast import scan_segment

SCHEMA = pa.schema([("rec_idx", pa.int64()), ("kind", pa.int8()), ("conn_gen", pa.int32()),
                    ("wall_ns", pa.int64()), ("payload", pa.binary())])


def _one(src: str, dst_dir: str) -> dict:
    t0 = time.time()
    r = scan_segment(src)
    name = Path(src).stem
    fr = r["frames"]
    cols = list(zip(*fr)) if fr else [[], [], [], [], []]
    tbl = pa.table([pa.array(cols[0], pa.int64()), pa.array(cols[1], pa.int8()), pa.array(cols[2], pa.int32()),
                    pa.array(cols[3], pa.int64()), pa.array(cols[4], pa.binary())], schema=SCHEMA)
    out = Path(dst_dir)
    pq.write_table(tbl, out / f"{name}.parquet", compression="zstd")
    meta = {"segment": str(src), "header": r["header"], "n_rec": r["n_rec"], "n_kept": len(fr),
            "first_rec_idx": r["first_rec_idx"], "last_rec_idx": r["last_rec_idx"],
            "first_wall_ns": r["first_wall_ns"], "last_wall_ns": r["last_wall_ns"], "types": r["types"],
            "seq": [[c, s, *v] for (c, s), v in sorted(r["seq"].items())], "anoms": r["anoms"],
            "secs": round(time.time() - t0, 2)}
    tmp = out / f"{name}.json.tmp"
    tmp.write_text(json.dumps(meta))
    os.replace(tmp, out / f"{name}.json")
    return meta


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", nargs="*", default=None)
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args(argv)
    root = DATA / "tape" / "kalshi"
    days = a.days or sorted(p.name for p in root.iterdir() if p.is_dir())
    jobs = []
    for d in days:
        dst = DATA / "extract" / "kalshi" / d
        dst.mkdir(parents=True, exist_ok=True)
        for seg in sorted((root / d).glob("seg_*.mkt")):
            if not (dst / f"{seg.stem}.json").exists():
                jobs.append((str(seg), str(dst)))
    print(f"{len(jobs)} segments to scan", flush=True)
    t0 = time.time()
    with ProcessPoolExecutor(a.workers) as ex:
        futs = {ex.submit(_one, s, d): s for s, d in jobs}
        for i, f in enumerate(as_completed(futs), 1):
            m = f.result()
            if i % 20 == 0 or i == len(jobs):
                print(f"{i}/{len(jobs)} {time.time() - t0:.0f}s last={Path(m['segment']).name} kept={m['n_kept']}",
                      flush=True)


if __name__ == "__main__":
    main()
