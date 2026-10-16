"""Economic ledger and P&L for SwissTony: wallet-wide reconciliation + per-market attribution.

Verified facts this engine relies on (see reports/data_completeness.md):
  * The wallet has 6,060,177 fills and ZERO sells: every fill is a BUY of an
    outcome token (maker or taker). Inventory leaves only through MERGE
    (YES+NO -> $1) or REDEEM at resolution. No SPLIT / CONVERSION rows exist.
  * Taker fee per fill = rate * C * p * (1-p); the wallet's daily charged fees
    equal exactly 0.03 * sum(C p (1-p)) over its taker fills from 2026-05-01 to
    2026-07-09 and 0.05 after; maker fills pay nothing. Feb 20 - Apr 30 the
    effective rate varied and $2.22M of the $2.54M charged was refunded. Fees are
    therefore allocated per fill as  fee = C p (1-p) * eff_rate_net(day), with
    eff_rate_net(day) = (charged - refunded that day, from /v2/user-pnl) / sum of
    C p (1-p) over that day's taker fills, so per-market net P&L sums to the
    wallet's true net fee bill ($5.05M). `fee_charged` keeps the pre-refund amount.

Gross P&L (fee-exclusive) = - buy cost + MERGE cash + REDEEM cash + mark of held tokens.

Per binary market, with no sells, the attribution is an exact identity:
  H_k = shares bought of token k at avg cost c_k,  Q = min(H_0, H_1),  D = |H_0 - H_1| on side j
  pair        = Q (1 - c_0 - c_1)       completed YES+NO sets (pays 1 by merge or at resolution)
  directional = D (payout_j - c_j)      unpaired residual held to resolution
  gross       = pair + directional
Fees follow the shares: pair fees = Q (f_0 + f_1), directional fees = D f_j (f_k = fee per share).
A second pass nets residual YES holdings across the outcomes of one neg-risk
event (World Cup 3-way moneyline home/draw/away) into complete sets paying 1
(`cross_set`), reported separately from `directional`.
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM, RAW, iter_raw  # noqa: E402


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    for t in ("wallet_fills", "activity", "positions", "markets", "all_markets"):
        p = NORM / f"{t}.parquet"
        if p.exists():
            con.execute(f"create or replace view {t} as select * from read_parquet('{p}')")
    return con


def user_pnl_points() -> list[dict]:
    snaps = sorted((RAW / "wallet").glob("snapshot_*.jsonl.gz"))
    for rec in iter_raw(snaps[-1]):
        if rec.get("name") == "user_pnl_max_1d":
            return json.loads(rec["body"])["data"]["points"]
    raise RuntimeError("no user_pnl snapshot")


def fee_daily(con) -> None:
    """Charged fees per UTC day from cumulative /v2/user-pnl points (midnight grid)."""
    pts = user_pnl_points()
    rows = []
    for a, b in zip(pts, pts[1:]):
        day = dt.datetime.fromtimestamp(a["timestamp"], dt.timezone.utc).date().isoformat()
        rows.append({"day": day, "fees_charged": -(b["fees"] or 0) + (a["fees"] or 0),
                     "fees_refunded": (b["fees_refunded"] or 0) - (a["fees_refunded"] or 0),
                     "realized_pnl": (b["realized_pnl"] or 0) - (a["realized_pnl"] or 0),
                     "economic_pnl": (b["economic_pnl"] or 0) - (a["economic_pnl"] or 0)})
    con.execute("create or replace temp table fee_pm as select * from (select unnest(?, recursive := true))",
                [rows])
    con.execute(f"""
    copy (
      select d.day, d.fees_charged, d.fees_refunded, d.realized_pnl pm_realized_pnl, d.economic_pnl pm_economic_pnl,
             t.taker_cpq, d.fees_charged / nullif(t.taker_cpq, 0) eff_rate,
             (d.fees_charged - d.fees_refunded) / nullif(t.taker_cpq, 0) eff_rate_net
      from fee_pm d left join (select day, sum(size*price*(1-price)) taker_cpq from wallet_fills
                               where role='TAKER' group by 1) t using (day)
      order by 1
    ) to '{NORM / 'fee_daily.parquet'}' (format parquet)""")
    con.execute(f"create or replace view fee_daily as select * from read_parquet('{NORM / 'fee_daily.parquet'}')")


def fills_enriched(con) -> None:
    """Every fill + allocated fee; target-league fills also get market context and payout."""
    con.execute(f"""
    copy (
      select f.*,
        case when f.role='TAKER' then f.size*f.price*(1-f.price)*coalesce(fd.eff_rate_net,0) else 0 end fee,
        case when f.role='TAKER' then f.size*f.price*(1-f.price)*coalesce(fd.eff_rate,0) else 0 end fee_charged,
        m.market_type, m.game_key, m.group_item, m.neg_risk, m.neg_risk_market_id,
        epoch(try_cast(m.game_start as timestamptz)) game_start_ts,
        case when m.token0 = f.token_id then 0 when m.token1 = f.token_id then 1 end tok_side,
        case when m.token0 = f.token_id then m.payout0 when m.token1 = f.token_id then m.payout1 end payout,
        case when m.game_start is null then null
             when f.ts < epoch(try_cast(m.game_start as timestamptz)) then 'PREGAME' else 'LIVE' end phase
      from wallet_fills f
      left join fee_daily fd using (day)
      left join markets m on m.condition_id = f.condition_id
    ) to '{NORM / 'fills_enriched.parquet'}' (format parquet, compression zstd)""")
    con.execute(f"create or replace view fills_enriched as select * from read_parquet('{NORM / 'fills_enriched.parquet'}')")


def wallet_reconciliation(con) -> dict:
    f = con.execute("""select count(*), sum(size), sum(notional), count(*) filter (where side='SELL'),
                              sum(fee), sum(fee_charged) from fills_enriched""").fetchone()
    a = dict(con.execute("select type, sum(usdc_size) from activity group by 1").fetchall())
    held = con.execute("select coalesce(sum(current_value),0) from positions where _walk <> 'closed'").fetchone()[0]
    ident = json.loads((NORM / "wallet_identity.json").read_text())
    pnl = ident["all_time_pnl"]
    gross = -f[2] + a.get("MERGE", 0) + a.get("REDEEM", 0) + held
    rebates = a.get("MAKER_REBATE", 0) + a.get("TAKER_REBATE", 0) + a.get("REWARD", 0)
    econ = gross - f[4] + rebates  # f[4] = fees net of the Feb-Apr 2026 refunds
    pos = con.execute("select sum(realized_pnl), sum(unrealized_pnl), sum(entry_fees_usdc) from positions").fetchone()
    return {
        "fills": {"rows": f[0], "shares": f[1], "buy_usdc": f[2], "sell_rows": f[3]},
        "activity_usdc": a,
        "held_mark_usdc": held,
        "gross": {"reconstructed": gross, "polymarket_trade_pnl": pnl["trade_pnl"],
                  "diff": gross - pnl["trade_pnl"], "diff_pct": (gross - pnl["trade_pnl"]) / pnl["trade_pnl"] * 100},
        "fees": {"allocated_net_of_refunds": f[4], "allocated_charged": f[5], "polymarket_charged": -pnl["fees"],
                 "polymarket_refunded": pnl["fees_refunded"], "positions_entry_fees_usdc": pos[2]},
        "income": {"maker_rebate": a.get("MAKER_REBATE", 0), "taker_rebate": a.get("TAKER_REBATE", 0),
                   "reward": a.get("REWARD", 0), "polymarket_wallet_income": pnl["wallet_income"]},
        "economic": {"reconstructed": econ, "polymarket": pnl["economic_pnl"], "diff": econ - pnl["economic_pnl"],
                     "diff_pct": (econ - pnl["economic_pnl"]) / pnl["economic_pnl"] * 100},
        "realized": {"leaderboard": pnl["realized_pnl"], "sum_positions_realized": pos[0],
                     "sum_positions_unrealized": pos[1]},
        "cash": {"deposits": a.get("DEPOSIT", 0), "withdrawals": a.get("WITHDRAWAL", 0),
                 "withdrawals_minus_deposits": a.get("WITHDRAWAL", 0) - a.get("DEPOSIT", 0),
                 "gap_to_economic": pnl["economic_pnl"] - (a.get("WITHDRAWAL", 0) - a.get("DEPOSIT", 0)),
                 "note": "gap = ending pUSD balance + collateral moved by routes the Data API does not label "
                         "DEPOSIT/WITHDRAWAL; not observable here (public Polygon RPCs are blocked from this "
                         "environment)."},
    }


def condition_pnl(con) -> None:
    """Per target-league binary market: cash flows, exact pair/directional attribution, fees."""
    con.execute("""
    create or replace temp table cond as
    with tok as (
      select condition_id, tok_side, sum(size) b, sum(notional) bc, sum(fee) fee,
             sum(size) filter (where role='MAKER') b_maker, sum(notional) filter (where role='MAKER') bc_maker,
             count(*) n, count(*) filter (where role='MAKER') n_maker,
             sum(size) filter (where phase='LIVE') b_live, min(ts) t0, max(ts) t1
      from fills_enriched where game_key is not null group by 1,2),
    merges as (select condition_id, sum(size) merged, sum(usdc_size) merge_usdc, count(*) n_merges,
                      min(ts) first_merge_ts from activity where type='MERGE' group by 1),
    redeems as (select condition_id, sum(usdc_size) redeem_usdc from activity where type='REDEEM' group by 1)
    select m.condition_id, m.league, m.game_key, m.event_slug, m.event_title, m.slug, m.question, m.market_type,
           m.group_item, m.neg_risk, m.neg_risk_market_id, m.outcome0, m.outcome1, m.payout0, m.payout1, m.resolved,
           epoch(try_cast(m.game_start as timestamptz)) game_start_ts, m.volume_shares, m.fee_rate,
           coalesce(a.b,0) h0, coalesce(a.bc,0) bc0, coalesce(a.fee,0) fee0, coalesce(a.b_maker,0) h0_maker,
           coalesce(z.b,0) h1, coalesce(z.bc,0) bc1, coalesce(z.fee,0) fee1, coalesce(z.b_maker,0) h1_maker,
           coalesce(a.bc_maker,0)+coalesce(z.bc_maker,0) cost_maker,
           coalesce(a.n,0)+coalesce(z.n,0) n_fills, coalesce(a.n_maker,0)+coalesce(z.n_maker,0) n_maker,
           coalesce(a.b_live,0)+coalesce(z.b_live,0) shares_live,
           least(coalesce(a.t0, z.t0), coalesce(z.t0, a.t0)) first_ts, greatest(coalesce(a.t1, z.t1), coalesce(z.t1, a.t1)) last_ts,
           coalesce(mg.merged,0) merged, coalesce(mg.merge_usdc,0) merge_usdc, coalesce(mg.n_merges,0) n_merges,
           mg.first_merge_ts, coalesce(rd.redeem_usdc,0) redeem_usdc
    from markets m
    left join tok a on a.condition_id=m.condition_id and a.tok_side=0
    left join tok z on z.condition_id=m.condition_id and z.tok_side=1
    left join merges mg on mg.condition_id=m.condition_id
    left join redeems rd on rd.condition_id=m.condition_id
    where a.b is not null or z.b is not null""")
    con.execute(f"""
    copy (
    with c as (
      select *, bc0/nullif(h0,0) c0, bc1/nullif(h1,0) c1, fee0/nullif(h0,0) f0, fee1/nullif(h1,0) f1,
             least(h0,h1) pair_qty, abs(h0-h1) resid_qty, case when h0>=h1 then 0 else 1 end resid_side
      from cond)
    select *,
      case when pair_qty>0 then c0 + c1 end                                   pair_cost,
      pair_qty * (1 - coalesce(c0,0) - coalesce(c1,0))                          pnl_pair,
      case when resid_side=0 then resid_qty*(payout0 - coalesce(c0,0))
           else resid_qty*(payout1 - coalesce(c1,0)) end                        pnl_directional,
      pair_qty*(coalesce(f0,0)+coalesce(f1,0))                                  fee_pair,
      case when resid_side=0 then resid_qty*coalesce(f0,0) else resid_qty*coalesce(f1,0) end fee_directional,
      fee0 + fee1                                                               fee_total,
      -(bc0+bc1) + pair_qty + case when resid_side=0 then resid_qty*payout0 else resid_qty*payout1 end pnl_gross,
      -(bc0+bc1) + merge_usdc + redeem_usdc                                     pnl_cash_observed,
      bc0 + bc1                                                                 cost_total,
      (h0>0 and h1>0)                                                           bought_both,
      case when resid_side=0 then resid_qty*coalesce(c0,0) else resid_qty*coalesce(c1,0) end resid_cost
    from c
    ) to '{NORM / 'condition_pnl.parquet'}' (format parquet, compression zstd)""")
    con.execute(f"create or replace view condition_pnl as select * from read_parquet('{NORM / 'condition_pnl.parquet'}')")


def cross_set_pass(con) -> None:
    con.execute(f"""
    copy (
    with r as (select * from condition_pnl where neg_risk and neg_risk_market_id is not null and resolved),
    n as (select neg_risk_market_id, count(*) n_outcomes from markets where neg_risk_market_id is not null group by 1),
    g as (
      select r.neg_risk_market_id, any_value(r.game_key) game_key, any_value(r.league) league,
             any_value(n.n_outcomes) n_outcomes, count(*) n_traded,
             count(*) filter (where resid_side=0 and resid_qty>0) n_yes_resid,
             min(resid_qty) filter (where resid_side=0) min_yes_resid,
             sum(c0) filter (where resid_side=0) sum_yes_cost,
             sum(pnl_directional) dir_pnl
      from r join n using (neg_risk_market_id) group by 1)
    select *, case when n_yes_resid = n_outcomes and n_outcomes > 1 then min_yes_resid else 0 end cross_set_qty,
           case when n_yes_resid = n_outcomes and n_outcomes > 1 then min_yes_resid*(1-sum_yes_cost) else 0 end pnl_cross_set
    from g
    ) to '{NORM / 'cross_sets.parquet'}' (format parquet)""")


def main() -> None:
    con = connect()
    fee_daily(con)
    fills_enriched(con)
    rec = wallet_reconciliation(con)
    (NORM / "wallet_reconciliation.json").write_text(json.dumps(rec, indent=2))
    print(json.dumps({k: rec[k] for k in ("gross", "fees", "economic", "realized")}, indent=1))
    condition_pnl(con)
    cross_set_pass(con)
    print(con.sql("""select league, count(*) markets, round(sum(cost_total)) cost_usd, round(sum(pnl_gross)) gross,
                     round(sum(pnl_pair)) pair, round(sum(pnl_directional)) directional, round(sum(fee_total)) fees,
                     round(sum(pnl_gross)-sum(fee_total)) net, round(sum(pnl_cash_observed)) cash_observed
                     from condition_pnl where resolved group by 1"""))


if __name__ == "__main__":
    main()
