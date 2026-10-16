"""Phase VI: what the fill stream says about the execution engine.

All timing uses block timestamps (1 s resolution, Polygon ~2 s blocks); a fill
time is when the match settled on chain, not when the order was placed, and
cancels are invisible. So inter-fill gaps below ~2 s and any statement about
order-placement latency are NOT identifiable here.

Outputs data/normalized/execution_stats.json and execution_*.parquet tables.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402


def main() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute(f"create view fe as select * from read_parquet('{NORM / 'fills_enriched.parquet'}')")
    stats = {}
    # wallet-wide cadence
    stats["wallet"] = dict(zip(["fills", "active_days", "first", "last", "maker_share_rows", "maker_share_usdc",
                                "median_fill_usdc", "p90_fill_usdc", "max_fill_usdc"], con.execute("""
        select count(*), count(distinct day), min(day), max(day), avg((role='MAKER')::int),
               sum(notional) filter (where role='MAKER')/sum(notional), median(notional),
               quantile_cont(notional, 0.9), max(notional) from fe""").fetchone()))
    # inter-fill gaps within one market (same condition), per league
    con.execute("""create temp table gaps as
        select league, role, phase, ts - lag(ts) over (partition by condition_id order by ts, day, page desc, idx desc) gap
        from fe where game_key is not null""")
    stats["intra_market_gap_s"] = [dict(zip(["league", "n", "p10", "p25", "median", "p75", "p90", "share_same_second",
                                              "share_le_10s"], r)) for r in con.execute("""
        select league, count(gap), quantile_cont(gap,0.1), quantile_cont(gap,0.25), median(gap),
               quantile_cont(gap,0.75), quantile_cont(gap,0.9), avg((gap=0)::int), avg((gap<=10)::int)
        from gaps where gap is not null group by 1 order by 1""").fetchall()]
    # concurrency: distinct markets / games touched per minute while active
    con.execute(f"""copy (
        select date_trunc('minute', to_timestamp(ts)) as minute_utc, count(*) fills, count(distinct condition_id) markets,
               count(distinct event_slug) events, sum(notional) usdc
        from fe group by 1 order by 1) to '{NORM / 'execution_minutes.parquet'}' (format parquet)""")
    stats["concurrency_per_active_minute"] = dict(zip(["minutes", "median_markets", "p90_markets", "max_markets",
                                                       "median_events", "p90_events", "max_events", "max_fills"],
        con.execute(f"""select count(*), median(markets), quantile_cont(markets,0.9), max(markets), median(events),
                        quantile_cont(events,0.9), max(events), max(fills)
                        from read_parquet('{NORM / 'execution_minutes.parquet'}')""").fetchone()))
    # hour-of-day (UTC) profile and the stop
    stats["hour_of_day_utc"] = con.execute("""select hour(to_timestamp(ts)) h, count(*) from fe group by 1 order by 1""").fetchall()
    stats["last_fill_utc"] = con.execute("select max(to_timestamp(ts))::varchar from fe").fetchone()[0]
    # size distribution and round-lot evidence
    stats["size_quantiles_shares"] = con.execute("""select quantile_cont(size,[0.1,0.25,0.5,0.75,0.9,0.99]) from fe""").fetchone()[0]
    stats["top_sizes_maker"] = con.execute("""select size, count(*) n from fe where role='MAKER'
                                               group by 1 order by n desc limit 15""").fetchall()
    stats["top_sizes_taker"] = con.execute("""select size, count(*) n from fe where role='TAKER'
                                               group by 1 order by n desc limit 15""").fetchall()
    # price-tick behaviour: share of fills on whole-cent vs sub-cent prices
    stats["price_grid"] = dict(zip(["whole_cent", "tenth_cent", "other"], con.execute("""
        select avg((abs(price*100-round(price*100))<1e-6)::int),
               avg((abs(price*1000-round(price*1000))<1e-6 and abs(price*100-round(price*100))>=1e-6)::int),
               avg((abs(price*1000-round(price*1000))>=1e-6)::int) from fe""").fetchone()))
    # pregame vs live by league
    stats["phase_mix"] = [dict(zip(["league", "phase", "fills", "usdc", "maker_share_usdc", "median_price",
                                    "gross_to_resolution", "fees"], r)) for r in con.execute("""
        select league, phase, count(*), sum(notional), sum(notional) filter (where role='MAKER')/sum(notional),
               median(price), sum(size*(payout-price)), sum(fee)
        from fe where game_key is not null and payout is not null group by 1,2 order by 1,2""").fetchall()]
    # live activity by minutes since game start
    con.execute(f"""copy (
        select league, floor((ts - game_start_ts)/300)*5 min_from_start, count(*) fills, sum(notional) usdc,
               sum(size*(payout-price)) gross_to_res, sum(fee) fee,
               sum(notional) filter (where role='MAKER') maker_usdc
        from fe where game_key is not null and payout is not null and game_start_ts is not null
          and ts - game_start_ts between -86400 and 6*3600
        group by 1,2 order by 1,2) to '{NORM / 'execution_by_game_clock.parquet'}' (format parquet)""")
    (NORM / "execution_stats.json").write_text(json.dumps(stats, indent=1, default=str))
    print(json.dumps({k: stats[k] for k in ("wallet", "intra_market_gap_s", "concurrency_per_active_minute",
                                            "size_quantiles_shares", "price_grid", "last_fill_utc")},
                     indent=1, default=str))
    print(stats["top_sizes_maker"][:8], stats["top_sizes_taker"][:8])


if __name__ == "__main__":
    main()
