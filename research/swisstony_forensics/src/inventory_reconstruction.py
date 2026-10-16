"""Phase III: one reconstructed record per game (World Cup, NFL, NBA).

Per game, from fills_enriched + activity (MERGE) + condition_pnl:
  markets traded, fills by outcome side and role, gross notional,
  outcome-0 / outcome-1 shares bought and weighted cost, sells (always 0 for
  this wallet), paired inventory (qty, cost), unpaired residual, peak capital
  (cumulative buy cost minus merge cash returned, before resolution), peak
  unpaired cost across all of the game's markets, gross / fee / net P&L, the
  exact pair vs directional split, pregame vs live split, and a mechanism label.

Mechanism label (descriptive, from the accounting, not a claim about intent):
  ROUND_TRIP   pair P&L >= 60% of |gross| (two-way trading via complement buys)
  RESOLUTION   directional P&L >= 60% of |gross| (net position carried to resolution)
  MIXED        otherwise

Outputs data/games/game_summary.parquet, reports/game_by_game.csv.
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, NORM, REPORTS  # noqa: E402


def main() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    con.execute(f"create view fe as select * from read_parquet('{NORM / 'fills_enriched.parquet'}') where game_key is not null")
    con.execute(f"create view cp as select * from read_parquet('{NORM / 'condition_pnl.parquet'}')")
    con.execute(f"create view mk as select * from read_parquet('{NORM / 'markets.parquet'}')")
    base = con.execute("""
      select cp.game_key, any_value(cp.league) league, any_value(cp.event_title) title,
             min(to_timestamp(cp.game_start_ts))::varchar game_start,
             count(*) markets_traded, sum(cp.n_fills) fills, sum(cp.n_maker) maker_fills,
             sum(cp.cost_total) gross_notional, sum(cp.cost_maker) maker_notional,
             sum(cp.h0) shares_outcome0, sum(cp.bc0) cost_outcome0, sum(cp.h1) shares_outcome1, sum(cp.bc1) cost_outcome1,
             sum(cp.pair_qty) paired_qty, sum(cp.pair_qty*cp.pair_cost) paired_cost,
             sum(cp.resid_qty) unpaired_qty, sum(cp.resid_cost) unpaired_cost,
             sum(cp.merged) merged_shares, sum(cp.pnl_pair) pnl_pair, sum(cp.pnl_directional) pnl_directional,
             sum(cp.pnl_gross) pnl_gross, sum(cp.fee_total) fees, sum(cp.pnl_gross - cp.fee_total) pnl_net,
             sum(cp.pnl_cash_observed) pnl_cash_observed, bool_and(cp.resolved) all_resolved,
             sum(cp.shares_live) shares_live
      from cp group by 1""").df()
    split = con.execute("""select game_key, sum(size*(payout-price)-fee) filter (where phase='PREGAME') net_pregame,
                                  sum(size*(payout-price)-fee) filter (where phase='LIVE') net_live,
                                  sum(notional) filter (where phase='LIVE') notional_live,
                                  min(ts) first_ts, max(ts) last_ts
                           from fe where payout is not null group by 1""").df()
    # peak capital and peak unpaired cost through time
    ev = con.execute(f"""
      select fe.game_key, fe.ts, fe.notional cash_out, 0.0 cash_in from fe
      union all
      select mk.game_key, a.ts, 0.0, a.usdc_size from read_parquet('{NORM / 'activity.parquet'}') a
      join mk on mk.condition_id = a.condition_id where a.type='MERGE'
      order by 1, 2""").df()
    ev["net"] = ev.cash_out - ev.cash_in
    ev["cum"] = ev.groupby("game_key").net.cumsum()
    peak_cap = ev.groupby("game_key").cum.max().rename("peak_capital")
    inv = con.execute(f"""
      select i.condition_id, mk.game_key, i.ts, i.unpaired_cost
      from read_parquet('{NORM / 'inventory_path.parquet'}') i join mk using (condition_id) order by mk.game_key, i.ts""").df()
    peaks = {}
    for gk, g in inv.groupby("game_key"):
        last = {}
        best = 0.0
        tot = 0.0
        for cid, uc in zip(g.condition_id.to_numpy(), g.unpaired_cost.to_numpy()):
            tot += uc - last.get(cid, 0.0)
            last[cid] = uc
            best = max(best, tot)
        peaks[gk] = best
    df = base.merge(split, on="game_key", how="left").merge(peak_cap, on="game_key", how="left")
    df["peak_unpaired_cost"] = df.game_key.map(peaks)
    g = df.pnl_gross.abs().replace(0, np.nan)
    df["mechanism"] = np.where(df.pnl_pair / g >= 0.6, "ROUND_TRIP",
                               np.where(df.pnl_directional / g >= 0.6, "RESOLUTION", "MIXED"))
    df["maker_share_notional"] = df.maker_notional / df.gross_notional
    df["avg_cost_outcome0"] = df.cost_outcome0 / df.shares_outcome0.replace(0, np.nan)
    df["avg_cost_outcome1"] = df.cost_outcome1 / df.shares_outcome1.replace(0, np.nan)
    df["avg_pair_cost"] = df.paired_cost / df.paired_qty.replace(0, np.nan)
    df["net_return_on_peak_capital"] = df.pnl_net / df.peak_capital.replace(0, np.nan)
    df["sells"] = 0
    df = df.sort_values(["league", "game_start"])
    (DATA / "games").mkdir(exist_ok=True)
    df.to_parquet(DATA / "games" / "game_summary.parquet", index=False)
    cols = ["league", "game_key", "title", "game_start", "markets_traded", "fills", "maker_fills", "gross_notional",
            "shares_outcome0", "avg_cost_outcome0", "shares_outcome1", "avg_cost_outcome1", "sells", "paired_qty",
            "avg_pair_cost", "unpaired_qty", "unpaired_cost", "merged_shares", "peak_capital", "peak_unpaired_cost",
            "pnl_pair", "pnl_directional", "pnl_gross", "fees", "pnl_net", "net_pregame", "net_live",
            "maker_share_notional", "net_return_on_peak_capital", "mechanism", "all_resolved"]
    df[cols].to_csv(REPORTS / "game_by_game.csv", index=False, float_format="%.4f")
    print(df.groupby("league").agg(games=("game_key", "count"), net=("pnl_net", "sum"), winners=("pnl_net", lambda s: (s > 0).sum()),
                                   median_net=("pnl_net", "median"), peak_cap_median=("peak_capital", "median")))
    print(df.groupby(["league", "mechanism"]).agg(games=("game_key", "count"), net=("pnl_net", "sum")))


if __name__ == "__main__":
    main()
