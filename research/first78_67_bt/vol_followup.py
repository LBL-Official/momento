"""Follow-up: global consistency permutation test + pooled IC permutation tests + game-flow (lead-change) tercile detail."""
import numpy as np, pandas as pd
rng=np.random.default_rng(7)
d=pd.read_csv("combined_trades_volmeasures_scored.csv"); y=d.net_obs.values; res=(d["sample"]=="RESEARCH").values; oos=~res
meas=[c for c in d.columns if c[:2] in ("P1","P2","P3","P4","P5","P6","P7","P8","P9","G1","G2","G3","G4")]
def terc(c):
    c1,c2=np.nanquantile(d.loc[res,c],[1/3,2/3]); return np.where(d[c]<=c1,1,np.where(d[c]<=c2,2,3))
T={m:terc(m) for m in meas}
R={"skipTop":(1,2),"skipBot":(2,3),"mid":(2,),"low":(1,),"high":(3,)}
masks=[(m,r,np.isin(T[m],lv)) for m in meas for r,lv in R.items()]
masks=[(m,r,k) for m,r,k in masks if (k&res).sum()>=40 and (k&oos).sum()>=40]
def stat(yv):
    br,bo=yv[res].mean(),yv[oos].mean(); best=-9;arg=None
    for m,r,k in masks:
        g=min(yv[k&res].mean()-br, yv[k&oos].mean()-bo)
        if g>best: best,arg=g,(m,r)
    return best,arg
obs,arg=stat(y); print("observed best min(res_gain,oos_gain):",round(obs,2),arg,"over",len(masks),"rules")
perm=np.array([stat(rng.permutation(y))[0] for _ in range(2000)])
print("shuffled mean %.2f 95th %.2f 99th %.2f  p=%.3f"%(perm.mean(),np.quantile(perm,.95),np.quantile(perm,.99),np.mean(perm>=obs)))
for m in meas:
    ra=pd.Series(d[m]).rank().values; rb=pd.Series(y).rank().values; ic=np.corrcoef(ra,rb)[0,1]
    pr=np.array([np.corrcoef(ra,pd.Series(rng.permutation(y)).rank().values)[0,1] for _ in range(1000)])
    print(f"{m:18s} pooled IC {ic:+.3f}  perm p={np.mean(np.abs(pr)>=abs(ic)):.3f}")
t=T["G2_lc_per_min"]; print("G2 cuts",np.nanquantile(d.loc[res,"G2_lc_per_min"],[1/3,2/3]).round(3),"G1 cuts",np.nanquantile(d.loc[res,"G1_lead_changes"],[1/3,2/3]))
for seg,mk in (("ALL",np.ones(len(d),bool)),("NBA",(d.sport=="NBA").values),("NCAAB",(d.sport=="NCAAB").values)):
    for k in (1,2,3):
        row=[]
        for s,sm in (("RES",res),("OOS",oos)):
            g=mk&sm&(t==k); row.append(f"{s} n={g.sum()} obs={y[g].mean():+.2f} win={100*d.win[g].mean():.0f}% asm={d.net_asm[g].mean():+.2f}")
        print(seg,f"T{k}",*row,sep=" | ")
