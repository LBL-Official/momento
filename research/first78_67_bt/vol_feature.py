"""Add causal price-volatility regime to the combined trades.
vol = mean over the last up to 15 quality bars strictly BEFORE the signal bar of |d bid_close| / sqrt(gap_minutes)  (cents per sqrt-minute); needs >=8 diffs.
Regime cut points (terciles) come from RESEARCH trades only."""
import glob, os, numpy as np, pandas as pd
import backtest as B
NCAAB="/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab"
cf={}
for root in (B.NORM, NCAAB):
    for f in glob.glob(f"{root}/candles_1m/*/*.parquet"): cf[os.path.basename(f)[:-8]]=f
sig=pd.concat([pd.read_csv("trades.csv")[["ticker","signal_ts"]], pd.read_csv("trades_ncaab_all.csv")[["ticker","signal_ts"]]]).drop_duplicates("ticker").set_index("ticker").signal_ts
e=pd.read_csv("combined_trades_lead3plus.csv")
def vol(t):
    _,_,q=B.scan_contract(B.prep_bars(cf[t])); ts=sig[t]
    q=[b for b in q if b[0]<ts][-15:]
    if len(q)<9: return np.nan
    d=[abs(q[i][1]-q[i-1][1])/np.sqrt(max((q[i][0]-q[i-1][0])/60,1)) for i in range(1,len(q))]
    return float(np.mean(d))
e["vol"]=[vol(t) for t in e.ticker]
print("no vol:",e.vol.isna().sum(),"of",len(e)); print(e.vol.describe().round(2).to_dict())
res=e[(e['sample']=='RESEARCH')&e.vol.notna()].vol
c1,c2=res.quantile([1/3,2/3]); print("research tercile cuts",round(c1,2),round(c2,2))
e["vreg"]=pd.cut(e.vol,[-1,c1,c2,1e9],labels=["V1_low","V2_mid","V3_high"]).astype(object)
e.to_csv("combined_trades_vol.csv",index=False)
print(e.groupby("vreg").agg(n=("win","size"),win=("win","mean"),net=("net_obs","mean")).round(3))
