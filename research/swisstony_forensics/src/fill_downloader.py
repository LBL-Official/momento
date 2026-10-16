"""Download every SwissTony fill from Polymarket Data API v2 `/v2/trades`.

Two passes over the wallet's whole history, partitioned by UTC day:

  all    taker_only=false  -> maker rows + taker rows (every fill touching the wallet)
  taker  taker_only=true   -> only fills where the wallet was the taker

A fill row carries no maker/taker flag, so the role is recovered by matching
the `all` rows against the `taker` rows (see normalize.py). Each day is one
immutable raw file; a day is written to `.part` and renamed only when its
cursor walk finished, so reruns resume by skipping completed days.

Integrity: each day's row count is later compared with
`/v2/user-volume?start=&end=` trade_count (see volume_validation.py).

Usage: python src/fill_downloader.py [--mode all|taker] [--start 2025-07-29] [--end 2026-10-15] [--workers 12]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import DATA_API, RAW, WALLET, RawWriter, paginate  # noqa: E402


def day_range(start: dt.date, end: dt.date):
    d = start
    while d <= end:
        yield d
        d += dt.timedelta(days=1)


def fetch_day(day: dt.date, mode: str, user: str) -> dict:
    out = RAW / "wallet_fills" / mode / f"{day.isoformat()}.jsonl.gz"
    if out.exists():
        return {"day": day.isoformat(), "skipped": True}
    t0 = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
    params = {
        "user": user,
        "taker_only": "false" if mode == "all" else "true",
        "start": t0,
        "end": t0 + 86399,
        "limit": 1000,
        "filter_amount": 0,
    }
    w = RawWriter(out)
    rows = 0
    try:
        for page in paginate(f"{DATA_API}/v2/trades", params, writer=w, partition=day.isoformat(), mode=mode):
            rows += len(page)
    except BaseException:
        w.abort()
        raise
    w.close()
    return {"day": day.isoformat(), "rows": rows, "pages": w.pages}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["all", "taker"], default="all")
    ap.add_argument("--start", default="2025-07-29")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--user", default=WALLET)
    a = ap.parse_args()
    days = list(day_range(dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)))
    log = RAW / "wallet_fills" / f"download_log_{a.mode}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    t = time.time()
    total = 0
    with ThreadPoolExecutor(a.workers) as ex, open(log, "a") as lf:
        futs = {ex.submit(fetch_day, d, a.mode, a.user): d for d in days}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                r = f.result()
            except Exception as e:  # recorded, day stays missing and is retried next run
                r = {"day": futs[f].isoformat(), "error": repr(e)[:500]}
            r["logged_at"] = time.time()
            lf.write(json.dumps(r) + "\n")
            lf.flush()
            total += r.get("rows", 0)
            if i % 20 == 0 or "error" in r:
                print(f"[{a.mode}] {i}/{len(days)} days, {total:,} rows, {time.time()-t:.0f}s  last={r}", flush=True)
    print(f"[{a.mode}] done: {total:,} new rows in {time.time()-t:.0f}s", flush=True)


if __name__ == "__main__":
    main()
