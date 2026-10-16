"""Normalize the public taker tapes into one outcome-0 ("YES-probability") trade stream per market.

A binary market trades in two tokens. Every taker fill maps to outcome-0 space:

  taker BUY  token0 @ p  -> buyer-initiated  at ask0 = p
  taker SELL token0 @ p  -> seller-initiated at bid0 = p
  taker BUY  token1 @ q  -> seller-initiated at bid0 = 1 - q   (NO bought = YES sold)
  taker SELL token1 @ q  -> buyer-initiated  at ask0 = 1 - q

`aggr0` = +1 buyer-initiated / -1 seller-initiated in outcome-0 space.
Rows keep the taker wallet, so SwissTony's own taker fills are flagged and his
maker fills can be joined by transaction hash.

Output data/normalized/market_tape.parquet (zstd).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM, RAW, WALLET, iter_raw  # noqa: E402

COLS = ("condition_id", "token_id", "ts", "seq", "side", "size", "price", "wallet", "tx_hash")


def main() -> None:
    con = duckdb.connect()
    out = NORM / "market_tape.parquet"
    writer = None
    n = 0
    files = sorted((RAW / "market_tapes" / "taker").glob("*.jsonl.gz"))
    buf = {k: [] for k in COLS}

    def flush():
        nonlocal writer, buf
        if not buf["ts"]:
            return
        t = pa.table(buf)
        if writer is None:
            writer = pq.ParquetWriter(out, t.schema, compression="zstd")
        writer.write_table(t)
        buf = {k: [] for k in COLS}

    for f in files:
        cid = f.name.split(".")[0]
        seq = 0
        for rec in iter_raw(f):
            if rec["status"] != 200:
                raise RuntimeError(f"non-200 page in {f}")
            for r in json.loads(rec["body"])["data"]:
                buf["condition_id"].append(cid)
                buf["token_id"].append(r["token_id"])
                buf["ts"].append(r["timestamp"])
                buf["seq"].append(seq)  # served order (newest first); used only to break same-second ties
                buf["side"].append(r["side"])
                buf["size"].append(float(r["size"]))
                buf["price"].append(float(r["price"]))
                buf["wallet"].append(r["proxy_wallet"])
                buf["tx_hash"].append(r["transaction_hash"])
                seq += 1
                n += 1
        if len(buf["ts"]) > 2_000_000:
            flush()
    flush()
    if writer:
        writer.close()
    print(f"{len(files):,} markets, {n:,} taker rows -> {out}")
    # outcome-0 view, materialized for fast joins
    con.execute(f"""
    copy (
      select t.*, m.tok_side,
             case when m.tok_side=0 then t.price else 1-t.price end px0,
             case when (m.tok_side=0) = (t.side='BUY') then 1 else -1 end aggr0,
             t.wallet = '{WALLET}' is_swiss
      from read_parquet('{out}') t
      join (select token0 token_id, 0 tok_side from read_parquet('{NORM / 'markets.parquet'}') union all
            select token1, 1 from read_parquet('{NORM / 'markets.parquet'}')) m using (token_id)
      order by condition_id, ts, seq desc
    ) to '{NORM / 'tape0.parquet'}' (format parquet, compression zstd, row_group_size 1000000)""")
    print(con.sql(f"select count(*), count(distinct condition_id), sum(is_swiss::int) from read_parquet('{NORM / 'tape0.parquet'}')"))


if __name__ == "__main__":
    main()
