"""Strategy B (market making) vs informed taking: markouts of every target-league fill.

Market state comes only from the public taker tape (tape0.parquet, outcome-0
space). No historical order book exists publicly, so "bid"/"ask" are the last
seller-/buyer-initiated trade prices and "mid" is their average when both are
<= 300 s old (else the last trade). This is a trade-implied proxy, never an
observed quote, and is labelled as such everywhere downstream.

For a fill buying token k at price p (all SwissTony fills are buys), with
v_k(t) the token-k value implied by the outcome-0 state (v_0 = mid0, v_1 = 1 - mid0):

  effective  = v_k(pre) - p          > 0: bought below the prevailing mid (liquidity-provider-like)
  info_D     = v_k(t+D) - v_k(pre)   > 0: price moved toward the trade after it (informed)
  markout_D  = v_k(t+D) - p          = effective + info_D
  to_res     = payout_k - p

`pre` is the state strictly before the fill's block second (ts - 1), so the
fill's own block cannot leak into it. Horizons: 10 s, 60 s, 300 s, 1800 s.
Block timestamps are 1 s; sub-second horizons are not identifiable.

Outputs data/normalized/state0.parquet (per market-second state) and
data/normalized/fill_markouts.parquet.
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402

HORIZONS = (10, 60, 300, 1800)
LOOKBACKS = (60, 300, 900)


def build_state(con) -> None:
    con.execute(f"""
    copy (
    with t as (select * from read_parquet('{NORM / 'tape0.parquet'}')),
    w as (
      select condition_id, ts, seq,
        last_value(case when aggr0=1 then px0 end ignore nulls) over win ask0,
        last_value(case when aggr0=1 then ts end ignore nulls) over win ask_ts,
        last_value(case when aggr0=-1 then px0 end ignore nulls) over win bid0,
        last_value(case when aggr0=-1 then ts end ignore nulls) over win bid_ts,
        px0 last0,
        row_number() over (partition by condition_id, ts order by seq) rn
      from t
      window win as (partition by condition_id order by ts, seq desc rows between unbounded preceding and current row)),
    s as (select * exclude (rn, seq) from w where rn = 1),
    v as (select condition_id, ts, sum(px0*size) pv, sum(size) vol, count(*) n,
                 sum(aggr0*size) signed_vol from t group by 1,2)
    select s.*, v.vol, v.n, v.signed_vol,
      case when ask0 is not null and bid0 is not null and ts-ask_ts<=300 and ts-bid_ts<=300
           then (ask0+bid0)/2 else last0 end mid0,
      sum(v.pv) over r60 / sum(v.vol) over r60   vwap60,
      sum(v.pv) over r300 / sum(v.vol) over r300 vwap300,
      sum(v.pv) over r900 / sum(v.vol) over r900 vwap900,
      sum(v.signed_vol) over r60  ofi60,
      sum(v.signed_vol) over r300 ofi300,
      sum(v.vol) over r300 vol300
    from s join v using (condition_id, ts)
    window r60 as (partition by s.condition_id order by s.ts range between 60 preceding and current row),
           r300 as (partition by s.condition_id order by s.ts range between 300 preceding and current row),
           r900 as (partition by s.condition_id order by s.ts range between 900 preceding and current row)
    order by condition_id, ts
    ) to '{NORM / 'state0.parquet'}' (format parquet, compression zstd)""")


def add_ewma(con, halflives=(30, 120, 600)) -> None:
    """Irregular-time EWMA of mid0 per market: e_t = e_prev + (1 - 2^(-dt/h)) (x_t - e_prev)."""
    import numpy as np
    df = con.execute(f"select * from read_parquet('{NORM / 'state0.parquet'}') order by condition_id, ts").df()
    cid = df["condition_id"].to_numpy()
    ts = df["ts"].to_numpy().astype(float)
    x = df["mid0"].to_numpy()
    new_market = np.r_[True, cid[1:] != cid[:-1]]
    for h in halflives:
        out = np.empty_like(x)
        e = x[0]
        for i in range(len(x)):
            if new_market[i] or np.isnan(e):
                e = x[i]
            else:
                a = 1.0 - 2.0 ** (-(ts[i] - ts[i - 1]) / h)
                e = e + a * (x[i] - e)
            out[i] = e
        df[f"ewma{h}"] = out
    df.to_parquet(NORM / "state0.parquet", index=False)


def build_markouts(con) -> None:
    con.execute(f"create or replace view st as select * from read_parquet('{NORM / 'state0.parquet'}')")
    con.execute(f"""create or replace temp table f as
        select fill_uid, condition_id, tok_side, ts, price, size, notional, fee, role, league, game_key, market_type,
               phase, payout, game_start_ts
        from read_parquet('{NORM / 'fills_enriched.parquet'}')
        where game_key is not null and tok_side is not null
          and condition_id in (select distinct condition_id from st)""")
    _markouts_from_f(con, NORM / "fill_markouts.parquet")


def _markouts_from_f(con, out: Path) -> None:
    """ASOF joins run one at a time against a slim (condition_id, ts, mid0) table: eight
    simultaneous joins on the full state exceeded 12.7 GB (OOM on the full tape)."""
    con.execute(f"create or replace view st as select * from read_parquet('{NORM / 'state0.parquet'}')")
    con.execute("""create or replace temp table st_slim as
                   select condition_id, ts, mid0 from st where condition_id in (select distinct condition_id from f)""")
    con.execute("""create or replace temp table j as
        select f.*, pre.mid0 mid_pre, pre.ask0 ask_pre, pre.bid0 bid_pre, pre.last0 last_pre, pre.ts state_pre_ts,
               pre.vwap60 vwap60_pre, pre.vwap300 vwap300_pre, pre.vwap900 vwap900_pre, pre.ofi60 ofi60_pre,
               pre.ofi300 ofi300_pre, pre.vol300 vol300_pre, pre.ewma30 ewma30_pre, pre.ewma120 ewma120_pre,
               pre.ewma600 ewma600_pre
        from f asof left join st pre on f.condition_id = pre.condition_id and f.ts - 1 >= pre.ts""")
    shifts = [(f"mid_m{b}", -b) for b in LOOKBACKS] + [(f"mid_{h}", h) for h in HORIZONS]
    for col, d in shifts:  # past (strictly before) and future state, one join each
        con.execute(f"""create or replace temp table k as
            select f.fill_uid, s.mid0 {col} from f
            asof left join st_slim s on f.condition_id = s.condition_id and f.ts + ({d}) >= s.ts""")
        con.execute(f"create or replace temp table j as select j.*, k.{col} from j left join k using (fill_uid)")
    v = lambda x: f"case when tok_side=0 then {x} else 1-{x} end"  # noqa: E731
    cols = [f"{v('mid_pre')} - price eff", f"payout - price to_res"]
    for h in HORIZONS:
        cols += [f"{v(f'mid_{h}')} - price mk_{h}", f"{v(f'mid_{h}')} - {v('mid_pre')} info_{h}"]
    for b in LOOKBACKS:
        cols.append(f"{v('mid_pre')} - {v(f'mid_m{b}')} ret_{b}")
    con.execute(f"""copy (select *, {', '.join(cols)}, {v('last_pre')} - price eff_last,
                        {v('vwap60_pre')} - price dev_vwap60, {v('vwap300_pre')} - price dev_vwap300,
                        {v('vwap900_pre')} - price dev_vwap900,
                        {v('ewma30_pre')} - price dev_ewma30, {v('ewma120_pre')} - price dev_ewma120,
                        {v('ewma600_pre')} - price dev_ewma600,
                        case when tok_side=0 then ofi60_pre else -ofi60_pre end ofi60_own,
                        case when tok_side=0 then ofi300_pre else -ofi300_pre end ofi300_own,
                        ts - state_pre_ts staleness_s
                 from j) to '{out}' (format parquet, compression zstd)""")


def build_crowd(con, n: int = 1_500_000, seed: int = 42) -> None:
    """Same features for a random sample of OTHER wallets' taker buys in the same markets (baseline)."""
    con.execute(f"""create or replace temp table f as select * from (
        select t.tx_hash || ':' || t.seq fill_uid, t.condition_id, t.tok_side, t.ts, t.price, t.size,
               t.size*t.price as notional, 0.0 as fee, 'TAKER' as role, m.league, m.game_key, m.market_type,
               case when epoch(try_cast(m.game_start as timestamptz)) is null then null
                    when t.ts < epoch(try_cast(m.game_start as timestamptz)) then 'PREGAME' else 'LIVE' end phase,
               case when t.tok_side=0 then m.payout0 else m.payout1 end payout,
               epoch(try_cast(m.game_start as timestamptz)) game_start_ts
        from read_parquet('{NORM / 'tape0.parquet'}') t join read_parquet('{NORM / 'markets.parquet'}') m using (condition_id)
        where t.side='BUY' and not t.is_swiss)
        using sample reservoir({n} rows) repeatable ({seed})""")  # sample AFTER the filter (subquery)
    _markouts_from_f(con, NORM / "crowd_markouts.parquet")


def summarize(con) -> None:
    con.execute(f"create or replace view mk as select * from read_parquet('{NORM / 'fill_markouts.parquet'}')")
    q = """select league, role, count(*) fills, round(sum(notional)/1e6,2) usdM,
             round(sum(size*eff)) eff, round(sum(size*info_10)) info10, round(sum(size*info_60)) info60,
             round(sum(size*info_300)) info300, round(sum(size*info_1800)) info1800,
             round(sum(size*mk_60)) mk60, round(sum(size*to_res)) to_res, round(sum(fee)) fee,
             round(10000*sum(size*eff)/sum(notional),1) eff_bps, round(10000*sum(size*info_60)/sum(notional),1) info60_bps,
             round(10000*sum(size*to_res)/sum(notional),1) to_res_bps
           from mk where mid_pre is not null and staleness_s <= 300 group by 1,2 order by 1,2"""
    print(con.sql(q).df().to_string())


def main() -> None:
    con = duckdb.connect()
    con.execute("set preserve_insertion_order=false")
    con.execute(f"set temp_directory='{NORM / '_duckdb_tmp'}'")
    build_state(con)
    add_ewma(con)
    build_markouts(con)
    build_crowd(con)
    summarize(con)


if __name__ == "__main__":
    main()
