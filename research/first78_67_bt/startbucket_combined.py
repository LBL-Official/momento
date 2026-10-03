"""Starting-price (tip-off) bucket x lead-size grid for FIRST78_67 trades, NBA + NCAAB.
start price = mid of the last quality candle (bid/ask present, spread<=10) of the bought contract at or before tip-off
(first play-by-play action timestamp). bucket = ceil(start/5): (0,5]=1 ... (20,25]=5 ... (95,100]=20."""
import glob, json, math, os
from datetime import datetime
import numpy as np, pandas as pd
import backtest as B

OUT = os.path.dirname(os.path.abspath(__file__))
NCAAB = "/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab"

def tip_nba(gid):
    p = B.load_pbp(gid); return None if p is None else p.ts.min()
def tip_ncaab(gid):
    d = json.load(open(f"{NCAAB}/pbp/plays/{gid}.json")); ts = []
    for p in d["plays"]:
        if p.get("wallclock"):
            ts.append(datetime.fromisoformat(p["wallclock"].replace("Z", "+00:00")).timestamp())
    return min(ts) if ts else None

cf_nba = {os.path.basename(f)[:-8]: f for f in glob.glob(f"{B.NORM}/candles_1m/*/*.parquet")}
cf_nc = {os.path.basename(f)[:-8]: f for f in glob.glob(f"{NCAAB}/candles_1m/*/*.parquet")}
rows = []
for sport, tf, cf, tipf in (("NBA", "trades.csv", cf_nba, tip_nba), ("NCAAB", "trades_ncaab_all.csv", cf_nc, tip_ncaab)):
    t = pd.read_csv(f"{OUT}/{tf}")
    h = pd.read_csv(f"{OUT}/hedge_trades_combined.csv"); h = h[h.sport == sport].set_index("ticker")
    for r in t.itertuples():
        tip = tipf(str(r.nba_game_id).zfill(10) if sport == "NBA" else str(r.nba_game_id))
        _, _, q = B.scan_contract(B.prep_bars(cf[r.ticker]))
        pre = [b for b in q if tip is not None and b[0] <= tip]
        start = (pre[-1][1] + pre[-1][2]) / 2 if pre else np.nan
        rows.append(dict(sport=sport, ticker=r.ticker, sample=r.sample, lead=r.diff_at_entry, start_mid=start,
                         bucket=math.ceil(start / 5) if start == start else np.nan,
                         net_asm=r.net_assumed_c, net_obs=r.net_observed_c, win=r.net_assumed_c > 0,
                         net_hedge_obs=h.loc[r.ticker, "hedge_net_observed_cons"], cost_asm=r.cost_assumed_c, cost_obs=r.cost_observed_c))
d = pd.DataFrame(rows); d.to_csv(f"{OUT}/start_bucket_trades_combined.csv", index=False)
print(len(d), "no start price:", d.start_mid.isna().sum())
print(d.groupby("bucket").size().to_dict())
