"""Download SwissTony's non-trade ledger from /v2/activity, partitioned by UTC day.

Types: SPLIT, MERGE, REDEEM, CONVERSION (neg-risk NO->YES conversion),
REWARD, MAKER_REBATE, TAKER_REBATE, YIELD, DEPOSIT, WITHDRAWAL, TIP.
TRADE rows are not fetched here (fill_downloader.py owns them).
Probed 2026-10-15: REBATE / FEE_REFUND / REFERRAL / TRANSFER are rejected as
unknown types; TIP is opt-in and must be named.

Usage: python src/activity_downloader.py [--start 2025-07-29] [--end today] [--workers 8]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_API, RAW, WALLET, RawWriter, paginate  # noqa: E402
from fill_downloader import day_range  # noqa: E402

TYPES = "SPLIT,MERGE,REDEEM,CONVERSION,REWARD,MAKER_REBATE,TAKER_REBATE,YIELD,DEPOSIT,WITHDRAWAL,TIP"


def fetch_day(day: dt.date) -> dict:
    out = RAW / "wallet_activity" / f"{day.isoformat()}.jsonl.gz"
    if out.exists():
        return {"day": day.isoformat(), "skipped": True}
    t0 = int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp())
    params = {"user": WALLET, "type": TYPES, "start": t0, "end": t0 + 86399, "limit": 1000,
              "sort_direction": "ASC", "exclude_deposits_withdrawals": "false"}
    w = RawWriter(out)
    rows = 0
    try:
        for page in paginate(f"{DATA_API}/v2/activity", params, writer=w, partition=day.isoformat()):
            rows += len(page)
    except BaseException:
        w.abort()
        raise
    w.close()
    return {"day": day.isoformat(), "rows": rows, "pages": w.pages}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2025-07-29")
    ap.add_argument("--end", default=dt.date.today().isoformat())
    ap.add_argument("--workers", type=int, default=8)
    a = ap.parse_args()
    days = list(day_range(dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)))
    log = RAW / "wallet_activity" / "download_log.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    t, total = time.time(), 0
    with ThreadPoolExecutor(a.workers) as ex, open(log, "a") as lf:
        futs = {ex.submit(fetch_day, d): d for d in days}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                r = f.result()
            except Exception as e:
                r = {"day": futs[f].isoformat(), "error": repr(e)[:500]}
            lf.write(json.dumps(r) + "\n")
            total += r.get("rows", 0)
            if i % 40 == 0 or "error" in r:
                print(f"[activity] {i}/{len(days)} days {total:,} rows {time.time()-t:.0f}s last={r}", flush=True)
    print(f"[activity] done {total:,} rows", flush=True)


if __name__ == "__main__":
    main()
