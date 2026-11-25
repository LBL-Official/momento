"""Extract NCAAB O/U (+ spread / moneyline for pregame priors) quotes and prints from OUR archive.

Source: s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/normalized/{ticker_updates,trades}
(the archive host's canonical replay of the raw tape). No Kalshi API calls.

Column projection only (raw_msg_json is ~70% of ticker_updates bytes and is skipped), filtered to the
NCAAB series below, one local parquet per (table, date, hour) under ~/MomentoArchive/ncaab/h2pace/ext/.
Idempotent: hours already extracted are skipped, so re-running after the normalizer catches up adds the
new hours only.

  uv run --with duckdb python extract.py [--from 2026-11-01] [--to 2026-11-24]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import duckdb

S3 = "s3://momento-paper-artifacts-895492487332/kalshi-archive/2026-27/normalized"
OUT = Path.home() / "MomentoArchive/ncaab/h2pace/ext"
SERIES = ("KXNCAAMBTOTAL-", "KXNCAAMB1HTOTAL-", "KXNCAAMBTEAMTOTAL-", "KXNCAAMBSPREAD-", "KXNCAAMBGAME-")
COLS = {
    "ticker_updates": "rec_idx, ticker, conn_gen, wall_ns, src_ts_ms, price_e4, yes_bid_e4, yes_ask_e4, "
                      "volume_h, open_interest_h",
    "trades": "rec_idx, ticker, wall_ns, src_ts_ms, trade_id, yes_price_e4, no_price_e4, count_h, taker_side, "
              "is_block_trade",
}


def hours(table: str, d: date) -> list[str]:
    r = subprocess.run(["aws", "s3", "ls", f"{S3}/{table}/date={d}/"], capture_output=True, text=True)
    return [ln.split("PRE ")[1].strip("/") for ln in r.stdout.splitlines() if "PRE hour=" in ln]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="d0", default="2026-11-01")
    ap.add_argument("--to", dest="d1", default=date.today().isoformat())
    a = ap.parse_args()
    c = duckdb.connect()
    c.sql("install httpfs; load httpfs; create secret (type s3, provider credential_chain, region 'us-east-1')")
    c.sql("set threads=2"); c.sql("set memory_limit='2GB'"); c.sql("set preserve_insertion_order=false")
    where = " or ".join(f"starts_with(ticker, '{s}')" for s in SERIES)
    d, d1 = date.fromisoformat(a.d0), date.fromisoformat(a.d1)
    while d <= d1:
        for table, cols in COLS.items():
            for h in hours(table, d):
                out = OUT / table / f"date={d}" / f"{h}.parquet"
                if out.exists():
                    continue
                out.parent.mkdir(parents=True, exist_ok=True)
                t = time.time()
                tmp = out.with_suffix(".tmp")
                c.sql(f"copy (select {cols} from read_parquet('{S3}/{table}/date={d}/{h}/*.parquet') "
                      f"where {where} order by ticker, rec_idx) to '{tmp}' (format parquet, compression zstd)")
                tmp.rename(out)
                n = c.sql(f"select count(*) from read_parquet('{out}')").fetchall()[0][0]
                print(f"{table} {d} {h}: {n} rows {time.time() - t:.0f}s", flush=True)
        d += timedelta(days=1)


if __name__ == "__main__":
    sys.exit(main())
