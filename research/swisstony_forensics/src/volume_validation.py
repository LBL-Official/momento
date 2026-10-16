"""Integrity checks: wallet daily counts, market volume identity, role consistency.

wallet   per UTC day, downloaded fill rows vs /v2/user-volume trade_count
         (verified equal on 2026-06-25: 44,833 = 44,833), and shares/USDC
         volume vs the endpoint's `volume` / `volume_usdc`.
markets  per in-scope market, taker-side shares from the public tape vs Gamma
         `volume` (a SHARE count; maker shares = taker shares = volume on the
         sampled market). Flags >3% shortfall, the creator's exclusion rule.

Usage: python src/volume_validation.py wallet-fetch | wallet-report | markets-report
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA_API, NORM, RAW, WALLET, RawWriter, get, iter_raw  # noqa: E402
from fill_downloader import day_range  # noqa: E402


def wallet_fetch() -> None:
    out = RAW / "user_volume_daily.jsonl.gz"
    days = list(day_range(dt.date(2025, 7, 29), dt.date(2026, 10, 15)))
    w = RawWriter(out)

    def one(d):
        t0 = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp())
        return d, get(f"{DATA_API}/v2/user-volume", {"user": WALLET, "start": t0, "end": t0 + 86399})

    with ThreadPoolExecutor(8) as ex:
        for d, (status, final, body) in ex.map(one, days):
            w.write(final, status, body, day=d.isoformat())
    w.close()


def wallet_report() -> dict:
    import duckdb
    api = {}
    for rec in iter_raw(RAW / "user_volume_daily.jsonl.gz"):
        api[rec["day"]] = json.loads(rec["body"])["data"]
    con = duckdb.connect()
    ours = {r[0]: r[1:] for r in con.execute(f"""
        select day, count(*), sum(size), sum(notional), count(*) filter (where role='TAKER'),
               count(distinct tx_hash) filter (where role='TAKER')
        from read_parquet('{NORM / 'wallet_fills.parquet'}') group by 1""").fetchall()}
    rows, bad = [], []
    for day in sorted(set(api) | set(ours)):
        a = api.get(day, {"trade_count": 0, "volume": 0, "volume_usdc": 0})
        o = ours.get(day, (0, 0.0, 0.0, 0, 0))
        r = {"day": day, "api_count": a["trade_count"], "our_rows": o[0], "count_diff": o[0] - a["trade_count"],
             "api_shares": a["volume"], "our_shares": o[1], "api_usdc": a["volume_usdc"], "our_usdc": o[2],
             "taker_rows": o[3], "taker_txs": o[4]}
        rows.append(r)
        if r["count_diff"] != 0:
            bad.append(r)
    mixed = con.execute(f"""
        select count(*) from (select tx_hash from read_parquet('{NORM / 'wallet_fills.parquet'}')
        group by tx_hash having count(distinct role) > 1)""").fetchone()[0]
    multi_taker = con.execute(f"""
        select count(*) from (select tx_hash from read_parquet('{NORM / 'wallet_fills.parquet'}')
        where role='TAKER' group by tx_hash having count(*) > 1)""").fetchone()[0]
    dups = con.execute(f"""
        select count(*), coalesce(sum(n),0) from (select count(*) n from read_parquet('{NORM / 'wallet_fills.parquet'}')
        group by tx_hash, token_id, side, size, price having count(*) > 1)""").fetchone()
    summ = {
        "days": len(rows),
        "days_with_count_mismatch": len(bad),
        "api_total_count": sum(r["api_count"] for r in rows),
        "our_total_rows": sum(r["our_rows"] for r in rows),
        "api_total_shares": sum(r["api_shares"] for r in rows),
        "our_total_shares": sum(r["our_shares"] for r in rows),
        "api_total_usdc": sum(r["api_usdc"] for r in rows),
        "our_total_usdc": sum(r["our_usdc"] for r in rows),
        "mismatch_days": bad[:50],
        "txs_with_mixed_roles": mixed,
        "taker_txs_with_more_than_one_wallet_row": multi_taker,
        "identical_fill_keys": {"keys": dups[0], "rows": dups[1]},
    }
    (NORM / "wallet_daily_integrity.json").write_text(json.dumps({"summary": summ, "days": rows}, indent=1))
    print(json.dumps({k: v for k, v in summ.items() if k != "mismatch_days"}, indent=1))
    for r in bad[:15]:
        print(r)
    return summ


def markets_report() -> None:
    import duckdb
    con = duckdb.connect()
    con.execute(f"create view markets as select * from read_parquet('{NORM / 'markets.parquet'}')")
    con.execute(f"create view tape as select * from read_parquet('{NORM / 'market_tape.parquet'}')")
    con.execute(f"""
    copy (
      with t as (select condition_id, count(*) taker_rows, sum(size) taker_shares, sum(size*price) taker_usdc,
                        count(distinct wallet) takers from tape group by 1)
      select m.condition_id, m.league, m.game_key, m.slug, m.market_type, m.resolved, m.volume_shares,
             t.taker_rows, t.taker_shares, t.taker_usdc, t.takers,
             (m.volume_shares - t.taker_shares) / nullif(m.volume_shares,0) * 100 missing_pct,
             coalesce(abs(m.volume_shares - t.taker_shares) / nullif(m.volume_shares,0) * 100 > 3, false) flag_gt3pct,
             case when m.volume_shares = 0 then 'NO_REPORTED_VOLUME'
                  when (m.volume_shares - t.taker_shares) / m.volume_shares * 100 > 3 then 'SHORT_GT3PCT'
                  when (m.volume_shares - t.taker_shares) / m.volume_shares * 100 < -3 then 'EXCESS_GT3PCT'
                  else 'OK' end status
      from markets m join t using (condition_id)
    ) to '{NORM / 'market_volume_validation.parquet'}' (format parquet)""")
    print(con.sql(f"""select league, status, count(*) markets, round(sum(volume_shares)) reported,
                      round(sum(taker_shares)) reconstructed
                      from read_parquet('{NORM / 'market_volume_validation.parquet'}') group by 1,2 order by 1,2"""))
    print(con.sql(f"""select league, count(*) markets, sum(flag_gt3pct::int) flagged,
                      round(sum(volume_shares)) reported, round(sum(taker_shares)) reconstructed,
                      round(100*(1-sum(taker_shares)/sum(volume_shares)),3) missing_pct_total,
                      round(median(missing_pct),4) median_missing_pct
                      from read_parquet('{NORM / 'market_volume_validation.parquet'}') where status <> 'NO_REPORTED_VOLUME' group by 1"""))


def maker_identity() -> None:
    """On the sampled markets, split taker_only=false rows into taker / maker rows and check
    maker shares == taker shares == Gamma volume (the creator's 2x identity, in shares)."""
    import collections

    import duckdb
    con = duckdb.connect()
    vol = dict(con.execute(f"select condition_id, volume_shares from read_parquet('{NORM / 'markets.parquet'}')").fetchall())
    out = []
    for f in sorted((RAW / "market_tapes" / "all").glob("*.jsonl.gz")):
        cid = f.name.split(".")[0]
        tk = RAW / "market_tapes" / "taker" / f.name
        if not tk.exists():
            continue
        key = lambda r: (r["transaction_hash"], r["proxy_wallet"], r["token_id"], r["side"], r["size"], r["price"])  # noqa: E731
        taker = collections.Counter(key(r) for rec in iter_raw(tk) for r in json.loads(rec["body"])["data"])
        allr = [r for rec in iter_raw(f) for r in json.loads(rec["body"])["data"]]
        left = taker.copy()
        t_sh = m_sh = t_usd = m_usd = 0.0
        unmatched_taker = 0
        for r in allr:
            k = key(r)
            if left.get(k, 0) > 0:
                left[k] -= 1
                t_sh += r["size"]; t_usd += r["size"] * r["price"]
            else:
                m_sh += r["size"]; m_usd += r["size"] * r["price"]
        unmatched_taker = sum(v for v in left.values() if v > 0)
        out.append({"condition_id": cid, "gamma_volume_shares": vol.get(cid), "taker_shares": t_sh, "maker_shares": m_sh,
                    "taker_usdc": t_usd, "maker_usdc": m_usd, "rows_all": len(allr), "taker_rows_not_in_all": unmatched_taker,
                    "maker_minus_taker_pct": (m_sh - t_sh) / t_sh * 100 if t_sh else None,
                    "taker_vs_gamma_pct": (t_sh - vol.get(cid, 0)) / vol[cid] * 100 if vol.get(cid) else None})
    (NORM / "maker_taker_identity.json").write_text(json.dumps(out, indent=1))
    import statistics
    mm = [abs(o["maker_minus_taker_pct"]) for o in out if o["maker_minus_taker_pct"] is not None]
    tg = [abs(o["taker_vs_gamma_pct"]) for o in out if o["taker_vs_gamma_pct"] is not None]
    print(f"{len(out)} markets; |maker-taker| shares %: median {statistics.median(mm):.5f} max {max(mm):.5f}; "
          f"|taker-gamma| %: median {statistics.median(tg):.5f} max {max(tg):.5f}; "
          f"usdc maker/taker ratio median {statistics.median([o['maker_usdc']/o['taker_usdc'] for o in out if o['taker_usdc']]):.3f}")


if __name__ == "__main__":
    {"wallet-fetch": wallet_fetch, "wallet-report": wallet_report, "markets-report": markets_report,
     "maker-identity": maker_identity}[sys.argv[1]]()
