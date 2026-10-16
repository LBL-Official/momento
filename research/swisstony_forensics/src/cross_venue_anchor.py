"""Strategy F (external anchor) with the one synchronized external venue available: Kalshi.

Kalshi KXNBAGAME 2025-26 tick trades (ms timestamps, local research
warehouse, read-only) give an independent price for "team X wins" in the same
NBA games as Polymarket's moneylines. Historical sportsbook odds (Pinnacle,
Betfair, OpticOdds) are not available here, so this is the only external
anchor that can be tested without substituting current odds for past ones.

  Kalshi mid  trade-implied, same construction as Polymarket (last buy_yes /
              sell_yes prints <= 300 s old), per second
  lead-lag    corr(dK_t, dP_{t+k}) of 10 s changes in live games, k = -60..60 s;
              a peak at k > 0 means Kalshi moves first
  anchor gap  for each buy of token k at p: K_k(t-1) - p, where K_k is Kalshi's
              value of the same outcome strictly before the fill; separation of
              SwissTony taker buys from crowd taker buys by AUC, compared with
              the Polymarket-only anchors in anchor_results.json

Output data/normalized/cross_venue.json
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import sys
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import NORM  # noqa: E402
from game_state import NBA_RAW  # noqa: E402
from price_anchor_inference import auc  # noqa: E402

KALSHI = Path.home() / "Desktop" / "Momento" / "Backtesting Suite" / "Data" / "NBA" / "2025-2026" / "warehouse" / "normalized" / "nba" / "trades"
ALIAS = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "PHO": "PHX", "UTAH": "UTA", "WSH": "WAS"}


def main() -> None:
    con = duckdb.connect()
    con.execute("SET TimeZone='UTC'")
    nick = {}
    for f in NBA_RAW.glob("*_box.json.gz"):
        b = json.load(gzip.open(f))
        for side in ("homeTeam", "awayTeam"):
            nick[b[side]["teamName"].lower()] = b[side]["teamTricode"]
    # Kalshi per-second trade-implied mid for each "team wins" ticker
    con.execute(f"""create temp table kt as
        select ticker, event_id, epoch(timestamp) t, yes_price_e4/10000.0 px,
               case when side_classification='buy_yes' then 1 else -1 end aggr
        from read_parquet('{KALSHI}/**/*.parquet', hive_partitioning=true)
        where ticker like 'KXNBAGAME-%' and not is_duplicate""")
    con.execute("""create temp table ks as
        with w as (select ticker, floor(t)::bigint ts, t,
                     last_value(case when aggr=1 then px end ignore nulls) over win ask, last_value(case when aggr=1 then t end ignore nulls) over win ask_t,
                     last_value(case when aggr=-1 then px end ignore nulls) over win bid, last_value(case when aggr=-1 then t end ignore nulls) over win bid_t,
                     px last_px, row_number() over (partition by ticker, floor(t)::bigint order by t desc) rn
                   from kt window win as (partition by ticker order by t rows between unbounded preceding and current row))
        select ticker, ts, case when ask is not null and bid is not null and t-ask_t<=300 and t-bid_t<=300 then (ask+bid)/2 else last_px end kmid
        from w where rn=1""")
    # map Polymarket NBA moneyline outcome0 team -> Kalshi ticker (same game date window, team tricode suffix)
    pm = con.execute(f"""select condition_id, game_key, outcome0, epoch(try_cast(game_start as timestamptz)) gs
                         from read_parquet('{NORM / 'markets.parquet'}') where league='NBA' and market_type='moneyline'""").df()
    tick = con.execute("select ticker, any_value(event_id) event_id from kt group by 1").df()
    tick["team"] = tick.ticker.str.split("-").str[-1].map(lambda s: ALIAS.get(s, s))
    rows = []
    for r in pm.itertuples():
        tri = nick.get((r.outcome0 or "").lower())
        if tri is None or pd.isna(r.gs):
            continue
        d = dt.datetime.fromtimestamp(r.gs - 5 * 3600, dt.timezone.utc).strftime("%y%b%d").upper()  # ET game date
        hit = tick[(tick.team == tri) & tick.event_id.str.contains(d)]
        if len(hit):
            rows.append((r.condition_id, hit.ticker.iloc[0]))
    mp = pd.DataFrame(rows, columns=["condition_id", "ticker"])
    con.register("mp", mp)
    out = {"mapped_markets": int(len(mp)), "nba_moneylines": int(len(pm))}
    # lead-lag on 10 s grid in live windows
    con.execute(f"""create temp table grid as
        with p as (select s.condition_id, (s.ts//10)*10 b, last(s.mid0 order by s.ts) pm
                   from read_parquet('{NORM / 'state0.parquet'}') s join mp using (condition_id) group by 1,2),
             k as (select mp.condition_id, (ks.ts//10)*10 b, last(ks.kmid order by ks.ts) km
                   from ks join mp using (ticker) group by 1,2)
        select p.condition_id, p.b, p.pm, k.km from p join k using (condition_id, b)
        join (select condition_id, epoch(try_cast(game_start as timestamptz)) gs from read_parquet('{NORM / 'markets.parquet'}')) g using (condition_id)
        where p.b between g.gs and g.gs + 3*3600 order by 1,2""")
    g = con.execute("select * from grid").df()
    g["dp"] = g.groupby("condition_id").pm.diff()
    g["dk"] = g.groupby("condition_id").km.diff()
    cc = {}
    for lag in range(-6, 7):
        sh = g.groupby("condition_id").dp.shift(-lag)  # Polymarket change k seconds after Kalshi's
        m = g.dk.notna() & sh.notna()
        x, y = g.dk[m], sh[m]
        cc[lag * 10] = float(np.corrcoef(x, y)[0, 1]) if len(x) > 100 else None
    out["leadlag_corr_dK_t_vs_dP_t_plus_k"] = cc
    out["grid_points"] = int(len(g))
    out["mean_abs_gap_cents"] = float(100 * (g.pm - g.km).abs().mean())
    # anchor gap at each fill: Kalshi value strictly before the fill's second
    for name, p in (("swiss", NORM / "fill_markouts.parquet"), ("crowd", NORM / "crowd_markouts.parquet")):
        con.execute(f"""create or replace temp table fx as
            select f.*, mp.ticker from read_parquet('{p}') f join mp using (condition_id)
            where f.league='NBA' and f.market_type='moneyline'""")
        con.execute("""create or replace temp table fk as
            select fx.*, k.kmid, k.ts k_ts, k2.kmid kmid_60 from fx
            asof left join ks k on fx.ticker = k.ticker and fx.ts - 1 >= k.ts
            asof left join ks k2 on fx.ticker = k2.ticker and fx.ts + 60 >= k2.ts""")
        d = con.execute("""select role, notional, phase, ts - k_ts k_stale,
                                  case when tok_side=0 then kmid else 1-kmid end - price kgap,
                                  case when tok_side=0 then kmid_60 - kmid else kmid - kmid_60 end k_info60,
                                  eff, info_60 from fk where kmid is not null""").df()
        d = d[d.k_stale <= 120]
        out[name] = {}
        for role, x in d.groupby("role"):
            out[name][role] = {"n": int(len(x)), "wmean_kgap_cents": float(100 * np.average(x.kgap, weights=x.notional)),
                               "share_kgap_positive": float((x.kgap > 0).mean()),
                               "wmean_k_info60_cents": float(100 * np.average(x.k_info60.fillna(0), weights=x.notional)),
                               "wmean_pm_eff_cents": float(100 * np.average(x.eff.dropna(), weights=x.notional[x.eff.notna()]))
                               if x.eff.notna().any() else None}
        out[name + "_kgap"] = d[d.role == "TAKER"].kgap.to_numpy()
    s, c = out.pop("swiss_kgap"), out.pop("crowd_kgap")
    if len(s) and len(c):
        rng = np.random.default_rng(0)
        out["auc_kgap_swiss_taker_vs_crowd"] = auc(rng.choice(s, min(len(s), 200000), replace=False),
                                                  rng.choice(c, min(len(c), 200000), replace=False))
    (NORM / "cross_venue.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
