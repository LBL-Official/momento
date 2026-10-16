"""Download the full public trade tape (all wallets) for each in-scope market.

/v2/trades?condition=<cid>&taker_only=true serves every fill once, on its
taker side, oldest-to-newest unordered pages walked by keyset cursor. This is
the counterfactual price source for delay replication and markouts, and its
share total is the market's reported volume (verified: Gamma `volume` is the
taker-side SHARE count, and maker shares equal taker shares exactly).

`--mode both` additionally fetches taker_only=false (maker rows too) for the
maker/taker volume identity check on a sample of markets.

Usage: python src/market_tape_downloader.py --conditions data/markets/scope_conditions.txt [--mode taker|both] [--workers 12]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_API, RAW, RawWriter, paginate  # noqa: E402


def fetch(cid: str, mode: str) -> dict:
    out = RAW / "market_tapes" / mode / f"{cid}.jsonl.gz"
    if out.exists():
        return {"condition": cid, "mode": mode, "skipped": True}
    params = {"condition": cid, "taker_only": "true" if mode == "taker" else "false", "limit": 1000,
              "filter_amount": 0}
    w = RawWriter(out)
    rows = 0
    try:
        for page in paginate(f"{DATA_API}/v2/trades", params, writer=w, condition=cid, mode=mode):
            rows += len(page)
    except BaseException:
        w.abort()
        raise
    w.close()
    return {"condition": cid, "mode": mode, "rows": rows, "pages": w.pages}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--conditions", required=True)
    ap.add_argument("--mode", choices=["taker", "all"], default="taker")
    ap.add_argument("--workers", type=int, default=12)
    a = ap.parse_args()
    cids = [c.strip() for c in Path(a.conditions).read_text().split() if c.strip()]
    log = RAW / "market_tapes" / f"download_log_{a.mode}.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    t, total = time.time(), 0
    with ThreadPoolExecutor(a.workers) as ex, open(log, "a") as lf:
        futs = {ex.submit(fetch, c, a.mode): c for c in cids}
        for i, f in enumerate(as_completed(futs), 1):
            try:
                r = f.result()
            except Exception as e:
                r = {"condition": futs[f], "error": repr(e)[:500]}
            lf.write(json.dumps(r) + "\n")
            lf.flush()
            total += r.get("rows", 0)
            if i % 100 == 0 or "error" in r:
                print(f"[tape:{a.mode}] {i}/{len(cids)} markets {total:,} rows {time.time()-t:.0f}s", flush=True)
    print(f"[tape:{a.mode}] done {total:,} rows in {time.time()-t:.0f}s", flush=True)


if __name__ == "__main__":
    main()
