"""Strategy C: does SwissTony buy temporary dips that later revert?

All quantities in the bought token's space, from the trade-implied mid
(fill_markouts / crowd_markouts, strictly pre-fill):

  ret_W   = mid(t-1) - mid(t-W)   pre-trade move of the token he bought (W = 60/300/900 s)
            ret < 0: he bought after the token fell (dip buying / mean reversion);
            ret > 0: he bought after it rose (momentum / chasing)
  info_H  = mid(t+H) - mid(t-1)   what happened after (H = 60/300/1800 s)

A mean-reversion buyer shows ret < 0 AND positive info after dips. A
momentum/informed buyer shows ret > 0 with info > 0. The crowd (1.5M random
other-wallet taker buys in the same markets) is the baseline, because
bid-ask bounce alone makes trade-implied returns mean-revert.

Also: first-order autocorrelation of 60 s mid changes per market (does the
market itself revert at this horizon?).

Output data/normalized/mean_reversion.json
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
    out = {}
    for name, p in (("swiss", NORM / "fill_markouts.parquet"), ("crowd", NORM / "crowd_markouts.parquet")):
        con.execute(f"create or replace view x as select * from read_parquet('{p}') where mid_pre is not null and staleness_s <= 300 and mid_m900 is not null")
        out[name] = [dict(zip(["league", "role", "n", "wmean_ret60_c", "wmean_ret300_c", "wmean_ret900_c", "share_bought_after_drop300",
                               "wmean_info60_c", "wmean_info300_c", "wmean_info1800_c"], r)) for r in con.execute("""
            select league, role, count(*),
                   100*sum(notional*ret_60)/sum(notional), 100*sum(notional*ret_300)/sum(notional), 100*sum(notional*ret_900)/sum(notional),
                   avg((ret_300 < 0)::int),
                   100*sum(notional*info_60)/sum(notional), 100*sum(notional*info_300)/sum(notional), 100*sum(notional*info_1800)/sum(notional)
            from x where league is not null group by 1,2 order by 1,2""").fetchall()]
        out[name + "_by_ret300_bucket"] = [dict(zip(["league", "role", "bucket", "n", "usdc", "wmean_ret300_c", "wmean_info300_c",
                                                     "wmean_info1800_c"], r)) for r in con.execute("""
            select league, role, case when ret_300 <= -0.03 then '1 fell >=3c' when ret_300 < -0.005 then '2 fell 0.5-3c'
                                      when ret_300 <= 0.005 then '3 flat' when ret_300 < 0.03 then '4 rose 0.5-3c' else '5 rose >=3c' end b,
                   count(*), sum(notional), 100*sum(notional*ret_300)/sum(notional), 100*sum(notional*info_300)/sum(notional),
                   100*sum(notional*info_1800)/sum(notional)
            from x where league is not null group by 1,2,3 order by 1,2,3""").fetchall()]
    out["market_autocorr_60s"] = [dict(zip(["league", "markets", "median_ac1"], r)) for r in con.execute(f"""
        with g as (select condition_id, ts//60 b, last(mid0 order by ts) m from read_parquet('{NORM / 'state0.parquet'}') group by 1,2),
        d as (select condition_id, b, m - lag(m) over (partition by condition_id order by b) dm from g),
        a as (select condition_id, corr(dm, l) ac from (select *, lag(dm) over (partition by condition_id order by b) l from d) group by 1 having count(*) > 50)
        select mk.league, count(*), median(ac) from a join read_parquet('{NORM / 'markets.parquet'}') mk using (condition_id) group by 1""").fetchall()]
    (NORM / "mean_reversion.json").write_text(json.dumps(out, indent=1, default=float))
    for k in ("swiss", "crowd"):
        for r in out[k]:
            print(k, {a: (round(b, 3) if isinstance(b, float) else b) for a, b in r.items()})
    for r in out["swiss_by_ret300_bucket"]:
        print("swiss bucket", {a: (round(b, 3) if isinstance(b, float) else b) for a, b in r.items()})
    print(out["market_autocorr_60s"])


if __name__ == "__main__":
    main()
