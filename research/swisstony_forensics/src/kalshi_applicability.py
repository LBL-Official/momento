"""Phase X feasibility arithmetic: SwissTony's observed Polymarket edge under Kalshi's fee schedule.

This is NOT a Kalshi backtest. It re-prices SwissTony's own Polymarket fills
(prices, sizes, roles, markouts, outcomes) under Kalshi's documented
KXNBAGAME fee schedule (research/vital/bots/nba-001/strategy/execution_contract.json,
`quadratic_with_maker_fees`, multiplier 1):

  taker fee = 0.07   * C * P * (1-P)      maker fee = 0.0175 * C * P * (1-P)

(per-order rounding up to the cent is ignored, which flatters small orders),
and compares it with what he actually paid on Polymarket (0.03 / 0.05 taker,
0 maker, plus rebates). It also sizes Kalshi NBA game liquidity against
Polymarket's from the local Kalshi warehouse (2025-26 KXNBAGAME trades).

Output data/normalized/kalshi_applicability.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402
from cross_venue_anchor import KALSHI  # noqa: E402


def main() -> None:
    con = duckdb.connect()
    out = {"by_league_role": [dict(zip(
        ["league", "role", "fills", "usdc", "gross_to_res", "gross_mk60", "gross_mk1800", "pm_fee_paid", "kalshi_fee",
         "net_to_res_pm", "net_to_res_kalshi", "net_mk1800_pm", "net_mk1800_kalshi"], r)) for r in con.execute(f"""
        select league, role, count(*), sum(notional), sum(size*to_res), sum(size*mk_60), sum(size*mk_1800), sum(fee),
               sum(size*price*(1-price)*case when role='TAKER' then 0.07 else 0.0175 end),
               sum(size*to_res) - sum(fee),
               sum(size*to_res) - sum(size*price*(1-price)*case when role='TAKER' then 0.07 else 0.0175 end),
               sum(size*mk_1800) - sum(fee),
               sum(size*mk_1800) - sum(size*price*(1-price)*case when role='TAKER' then 0.07 else 0.0175 end)
        from read_parquet('{NORM / 'fill_markouts.parquet'}')
        where league is not null and mid_pre is not null and staleness_s <= 300 and mk_1800 is not null
        group by 1,2 order by 1,2""").fetchall()]}
    out["kalshi_nba_game_liquidity_2025_26"] = dict(zip(["trades", "contracts", "usd_notional", "tickers", "events"], con.execute(f"""
        select count(*), sum(quantity_hundredths)/100.0, sum(quantity_hundredths/100.0 * yes_price_e4/10000.0),
               count(distinct ticker), count(distinct event_id)
        from read_parquet('{KALSHI}/**/*.parquet', hive_partitioning=true)
        where ticker like 'KXNBAGAME-%' and not is_duplicate""").fetchone()))
    out["polymarket_nba_moneyline_2025_26"] = dict(zip(["markets", "volume_shares"], con.execute(f"""
        select count(*), sum(volume_shares) from read_parquet('{NORM / 'markets.parquet'}')
        where league='NBA' and market_type='moneyline'""").fetchone()))
    (NORM / "kalshi_applicability.json").write_text(json.dumps(out, indent=1, default=float))
    for r in out["by_league_role"]:
        print({k: (round(v) if isinstance(v, float) else v) for k, v in r.items()})
    print(out["kalshi_nba_game_liquidity_2025_26"], out["polymarket_nba_moneyline_2025_26"])


if __name__ == "__main__":
    main()
