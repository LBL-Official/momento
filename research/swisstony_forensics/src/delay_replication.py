"""Phase VII: WiseQuant-style delayed replication, on the target-league markets.

Test 2 (fill-by-fill). For every SwissTony fill (token k, size s, block time t)
and delay d, the copier buys the same s shares of token k at the price of the
first public taker trade that buys token k at or after t + d, excluding
SwissTony's own taker rows (a copier cannot take the liquidity he took).
Variant `outcome_ask` also accepts the economically equivalent route (a taker
SELL of the complement token at q gives token k at 1 - q). Copies are held to
resolution, pay the nominal taker fee rate * C p (1-p), and have no price
impact (the creator's assumption; this makes every copy result an upper bound).
A fill with no qualifying trade before the market's last trade is reported as
UNFILLED and excluded from P&L, never priced.

Delays: 0, 2, 5, 10, 30, 60, 600, 3600 s. Block timestamps are 1 s on a ~2 s
chain, so d = 1 s is not distinguishable from d = 2 s and is not reported.

Test 1 (position copy). A "new position" is SwissTony's first buy of a token.
The copier spends $100 at the first public taker BUY of that token at or after
t + d (d = 60, 600, 3600 s), holds to resolution, pays taker fees. Baseline:
1,000 random wallets drawn from the same markets' taker tapes (first taker buy
per token = their new position), copied identically. 95% CIs by market-level
bootstrap (2,000 resamples).

Outputs data/normalized/delay_fill_copy.parquet, delay_summary.json.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import duckdb
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM, WALLET  # noqa: E402

DELAYS = (0, 2, 5, 10, 30, 60, 600, 3600)
FEE_V2_START, FEE_V3_START = 1771545600, 1783641600  # 2026-02-20, 2026-07-10 UTC


def fee_rate_sql(ts: str) -> str:
    return f"case when {ts} < {FEE_V2_START} then 0 when {ts} < {FEE_V3_START} then 0.03 else 0.05 end"


def fill_copy(con) -> None:
    con.execute(f"""create or replace temp table buys as
        select condition_id, token_id, ts, seq, price from read_parquet('{NORM / 'tape0.parquet'}')
        where side='BUY' and not is_swiss""")
    con.execute(f"""create or replace temp table asks as
        select condition_id, ts, seq, tok_side, px0 from read_parquet('{NORM / 'tape0.parquet'}')
        where not is_swiss""")
    con.execute(f"""create or replace temp table last_trade as
        select condition_id, max(ts) last_ts from read_parquet('{NORM / 'tape0.parquet'}') group by 1""")
    con.execute(f"""create or replace temp table f as
        select e.fill_uid, e.condition_id, e.token_id, e.tok_side, e.ts, e.price, e.size, e.fee, e.role, e.league,
               e.market_type, e.phase, e.payout, m.fees_enabled
        from read_parquet('{NORM / 'fills_enriched.parquet'}') e
        join read_parquet('{NORM / 'markets.parquet'}') m using (condition_id)
        where e.game_key is not null and e.payout is not null and e.tok_side is not null
          and e.condition_id in (select condition_id from last_trade)""")
    parts = []
    for d in DELAYS:
        # strict: next taker BUY of the same token
        parts.append(f"""
        select f.fill_uid, {d} delay_s, 'same_token' variant, b.price copy_price, b.ts copy_ts
        from f asof left join (select token_id, ts, price from buys) b
          on f.token_id = b.token_id and b.ts >= f.ts + {d}""")
        # outcome-space ask: buyer-initiated in token-k space
        parts.append(f"""
        select f.fill_uid, {d}, 'outcome_ask', case when f.tok_side=0 then a.px0 else 1-a.px0 end, a.ts
        from f asof left join (select condition_id, ts, px0, tok_side, seq from asks) a
          on f.condition_id = a.condition_id and a.ts >= f.ts + {d}""")
    # DuckDB ASOF with `right.ts >= left.ts + d` returns the nearest right row at/after the bound
    # (checked on a toy table: left ts 10, d 1 -> right ts 12, not 25).
    con.execute("create or replace temp table cp as " + " union all ".join(parts))
    con.execute(f"""
    copy (
      select f.*, cp.delay_s, cp.variant, cp.copy_price, cp.copy_ts,
             cp.copy_price is null as unfilled,
             f.size*(f.payout - f.price) - f.fee                                   pnl_original,
             f.size*(f.payout - cp.copy_price)                                     pnl_copy_gross,
             case when f.fees_enabled then f.size*({fee_rate_sql('cp.copy_ts')})*cp.copy_price*(1-cp.copy_price)
                  else 0 end                                                      fee_copy
      from f join cp using (fill_uid)
    ) to '{NORM / 'delay_fill_copy.parquet'}' (format parquet, compression zstd)""")


def summarize_fill_copy(con) -> list[dict]:
    rows = con.execute(f"""
      select league, variant, delay_s, count(*) fills, sum(unfilled::int) unfilled,
             sum(pnl_original) filter (where not unfilled) original_on_filled,
             sum(pnl_original) original_all,
             sum(pnl_copy_gross - fee_copy) filter (where not unfilled) copy_net,
             sum(pnl_copy_gross) filter (where not unfilled) copy_gross,
             sum(fee_copy) filter (where not unfilled) copy_fees,
             sum(size*copy_price) filter (where not unfilled) copy_cost
      from read_parquet('{NORM / 'delay_fill_copy.parquet'}')
      where variant is not null group by 1,2,3 order by 1,2,3""").fetchall()
    keys = ["league", "variant", "delay_s", "fills", "unfilled", "original_on_filled", "original_all", "copy_net",
            "copy_gross", "copy_fees", "copy_cost"]
    return [dict(zip(keys, r)) for r in rows]


def position_copy(con, n_random: int = 1000, seed: int = 7) -> dict:
    rng = np.random.default_rng(seed)
    con.execute(f"""create or replace temp table firsts as
        select wallet, token_id, condition_id, min(ts) t0 from read_parquet('{NORM / 'tape0.parquet'}')
        where side='BUY' group by 1,2,3""")
    con.execute(f"""create or replace temp table swiss_first as
        select '{WALLET}' wallet, token_id, condition_id, min(ts) t0
        from read_parquet('{NORM / 'fills_enriched.parquet'}') where game_key is not null group by 2,3""")
    cands = [r[0] for r in con.execute(f"""select wallet from firsts where wallet <> '{WALLET}'
                                            group by 1 having count(*) >= 5""").fetchall()]
    pick = list(rng.choice(cands, size=min(n_random, len(cands)), replace=False))
    con.execute("create or replace temp table pick(wallet varchar)")
    con.executemany("insert into pick values (?)", [[w] for w in pick])
    con.execute("""create or replace temp table entries as
        select * from swiss_first union all select f.* from firsts f join pick using (wallet)""")
    con.execute(f"""create or replace temp table pay as
        select token0 token_id, payout0 payout, fees_enabled from read_parquet('{NORM / 'markets.parquet'}') union all
        select token1, payout1, fees_enabled from read_parquet('{NORM / 'markets.parquet'}')""")
    out = {}
    for d in (60, 600, 3600):
        res = con.execute(f"""
          with c as (
            select e.wallet, e.condition_id, b.price p, b.ts, pay.payout, pay.fees_enabled
            from entries e
            asof left join (select token_id, ts, price from buys) b on e.token_id=b.token_id and b.ts >= e.t0 + {d}
            join pay on pay.token_id = e.token_id
            where pay.payout is not null)
          select wallet = '{WALLET}' is_swiss, wallet, condition_id,
                 (100/p)*(payout - p) - case when fees_enabled then (100/p)*({fee_rate_sql('ts')})*p*(1-p) else 0 end pnl
          from c where p is not null and p > 0""").df()
        sw = res[res.is_swiss]
        rnd = res[~res.is_swiss]

        def boot(df):
            by_m = df.groupby("condition_id")["pnl"].agg(["sum", "count"])
            s, n = by_m["sum"].to_numpy(), by_m["count"].to_numpy()
            idx = rng.integers(0, len(s), size=(2000, len(s)))
            means = s[idx].sum(1) / n[idx].sum(1)
            return {"positions": int(n.sum()), "markets": int(len(s)), "mean_pnl_per_100": float(s.sum() / n.sum()),
                    "ci95": [float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))]}

        per_wallet = rnd.groupby("wallet")["pnl"].mean()
        out[f"delay_{d}s"] = {
            "swisstony": boot(sw), "random_wallets_pooled": boot(rnd),
            "random_wallets": {"n": int(per_wallet.size), "median_mean_pnl_per_100": float(per_wallet.median()),
                               "share_wallets_positive": float((per_wallet > 0).mean()),
                               "swiss_percentile_vs_random": float((per_wallet < boot(sw)["mean_pnl_per_100"]).mean())},
        }
    return out


def main() -> None:
    con = duckdb.connect()
    con.execute("set preserve_insertion_order=false")
    fill_copy(con)
    summ = {"fill_copy": summarize_fill_copy(con), "position_copy": position_copy(con)}
    (NORM / "delay_summary.json").write_text(json.dumps(summ, indent=1, default=float))
    for r in summ["fill_copy"]:
        if r["variant"] == "same_token":
            print({k: (round(v) if isinstance(v, float) else v) for k, v in r.items()})
    print(json.dumps(summ["position_copy"], indent=1))


if __name__ == "__main__":
    main()
