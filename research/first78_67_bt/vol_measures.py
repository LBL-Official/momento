"""Game-level volatility measures, strictly causal: game-to-date up to (excluding) the signal bar."""
import glob, json, os
from datetime import datetime
import numpy as np, pandas as pd
import backtest as B, backtest_ncaab as BN
NC = BN.ROOT
cf = {}
for root in (B.NORM, NC):
    for f in glob.glob(f"{root}/candles_1m/*/*.parquet"): cf[os.path.basename(f)[:-8]] = f
a = pd.read_csv("trades.csv").assign(sport="NBA"); b = pd.read_csv("trades_ncaab_all.csv").assign(sport="NCAAB")
tr = pd.concat([a[["ticker","signal_ts","nba_game_id","sport"]], b[["ticker","signal_ts","nba_game_id","sport"]]]).drop_duplicates("ticker")
e = pd.read_csv("combined_trades_lead3plus.csv")
tr = tr.set_index("ticker")
def series(t, ts, tip):
    _, _, q = B.scan_contract(B.prep_bars(cf[t]))
    return q
rows = []
pbp_cache = {}
for t in e.ticker:
    r = tr.loc[t]; ts = r.signal_ts
    gid = str(r.nba_game_id).zfill(10) if r.sport == "NBA" else str(r.nba_game_id)
    if gid not in pbp_cache:
        pbp_cache[gid] = B.load_pbp(gid) if r.sport == "NBA" else BN.load_pbp(gid)
    p = pbp_cache[gid]; tip = p.ts.min()
    q = series(t, ts, tip)
    ing = [x for x in q if tip < x[0] < ts]              # in-game bars strictly before signal bar
    allb = [x for x in q if x[0] < ts]                    # since market open (incl pregame)
    full = [x for x in q if x[0] > tip]                   # HINDSIGHT reference only
    def mad(bs):
        d = [abs(bs[i][1]-bs[i-1][1])/np.sqrt(max((bs[i][0]-bs[i-1][0])/60,1)) for i in range(1,len(bs))]
        return d
    m = dict(ticker=t)
    if len(ing) >= 12:
        d = mad(ing); bid = np.array([x[1] for x in ing], float); mid = np.array([(x[1]+x[2])/2 for x in ing]); el = max((ts-tip)/60, 1)
        dm = np.abs(np.diff(mid))/np.sqrt(np.maximum(np.diff([x[0] for x in ing])/60, 1))
        m.update(P1_mad=np.mean(d), P2_sd=np.std(d), P3_range=bid.max()-bid.min(), P4_range_sqrt=(bid.max()-bid.min())/np.sqrt(el),
                 P5_level_sd=bid.std(), P6_mid_mad=dm.mean(), P7_bigmove=np.mean(np.array(d) >= 3),
                 P9_max5=max([abs(bid[i]-bid[i-5]) for i in range(5, len(bid))] or [0]))
    if len(allb) >= 12: m["P8_mad_incl_pre"] = np.mean(mad(allb))
    if len(full) >= 12: m["H_fullgame_mad_HINDSIGHT"] = np.mean(mad(full))
    pp = p[p.ts <= ts]
    if len(pp) > 10:
        dif = (pp.sh - pp.sa).values; sg = np.sign(dif); nz = sg[sg != 0]
        lc = int(np.sum(nz[1:] != nz[:-1])) if len(nz) > 1 else 0; el = max((ts-tip)/60, 1)
        m.update(G1_lead_changes=lc, G2_lc_per_min=lc/el, G3_diff_sd=dif.std(), G4_pace=(pp.sh.iloc[-1]+pp.sa.iloc[-1])/el)
    rows.append(m)
v = pd.DataFrame(rows); out = e.merge(v, on="ticker"); out.to_csv("combined_trades_volmeasures.csv", index=False)
print(len(out)); print(v.drop(columns="ticker").describe().T[["count","mean","std","min","max"]].round(2))
