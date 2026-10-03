import math, numpy as np, pandas as pd
sb = pd.read_csv("start_bucket_trades_combined.csv")
nb = pd.read_csv("trades.csv")[["ticker","period"]].assign(seg=lambda t: "NBA Q"+t.period.astype(str)).drop(columns="period")
nc = pd.read_csv("trades_ncaab_all.csv")[["ticker","window"]].assign(seg=lambda t: "NCAAB "+t.window).drop(columns="window")
d = sb.merge(pd.concat([nb,nc]), on="ticker", how="left")
d["univ"]="ALL"; d["hedge"]=d.net_hedge_obs
def wil(k,n,z=1.96):
    p=k/n; den=1+z*z/n; c=(p+z*z/(2*n))/den; h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den; return 100*(c-h),100*(c+h)
def md(t): return "| "+" | ".join(map(str,t.columns))+" |\n|"+"---|"*len(t.columns)+"\n"+"\n".join("| "+" | ".join(map(str,r))+" |" for r in t.itertuples(index=False))
def summ(g):
    n=len(g); w=int(g.win.sum()); lo,hi=wil(w,n); sd=g.net_obs.std(ddof=1)
    return dict(n=n,win=round(100*w/n,1),ci=f"{lo:.0f}-{hi:.0f}",net_asm=round(g.net_asm.mean(),2),net_obs=round(g.net_obs.mean(),2),t_obs=round(g.net_obs.mean()/(sd/math.sqrt(n)),2),hedge_obs=round(g.hedge.mean(),2),roi_obs=round(100*g.net_obs.sum()/g.cost_obs.sum(),1))
out=[]
def P(s=""): out.append(s); print(s)
P("# FIRST78_67 combined universe: NBA Q2+Q3, NCAAB H1 last-10 (H1_2), NCAAB H2 first-10 (H2_1)\n")
P(f"trades={len(d)}; RESEARCH<=2026-01-31, OOS>=2026-02-01. net in cents/contract; obs = observed stop fills; hedge = ladder hedge, conservative fill.\n")
P("## Segments x sample")
rows=[]
for seg in ["NBA Q2","NBA Q3","NCAAB H1_2","NCAAB H2_1","NBA ALL","NCAAB ALL","COMBINED"]:
    g0 = d[d.seg.str.startswith("NBA")] if seg=="NBA ALL" else d[d.seg.str.startswith("NCAAB")] if seg=="NCAAB ALL" else d if seg=="COMBINED" else d[d.seg==seg]
    for s in ("RESEARCH","OOS","ALL"):
        g=g0 if s=="ALL" else g0[g0['sample']==s]
        rows.append(dict(segment=seg,sample=s,**summ(g)))
P(md(pd.DataFrame(rows)))
# lead table (leads>=3)
e=d[d.lead>=3].copy(); e["lc"]=e.lead.clip(upper=10).astype(int)
P("\n## By lead (combined, lead>=3)")
rows=[]
for c in range(3,11):
    for s in ("RESEARCH","OOS","ALL"):
        g=e[e.lc==c]; g=g if s=="ALL" else g[g['sample']==s]
        if len(g): rows.append(dict(lead="10+" if c==10 else c,sample=s,**{k:v for k,v in summ(g).items() if k in("n","win","net_asm","net_obs","hedge_obs")}))
P(md(pd.DataFrame(rows)))
P("\n## Cumulative lead >= N (combined)")
rows=[]
for k in (3,4,5,6,7,8,9,10,12,14):
    r={"lead>=":k}
    for s in ("RESEARCH","OOS","ALL"):
        g=e[e.lead>=k]; g=g if s=="ALL" else g[g['sample']==s]; r[f"{s}_n"]=len(g); r[f"{s}_win"]=round(100*g.win.mean(),1); r[f"{s}_obs"]=round(g.net_obs.mean(),2)
    rows.append(r)
P(md(pd.DataFrame(rows)))
# start bucket grid
cols=list(range(3,11))
def grid(val):
    rows=[]
    for b,g in e.groupby("bucket"):
        r={"bucket":f"{int(b)} ({5*(int(b)-1)}-{5*int(b)}%)","n":len(g)}
        for c in cols:
            x=g[g.lc==c]; r["10+" if c==10 else str(c)]="" if not len(x) else (str(len(x)) if val=="n" else f"{100*x.win.mean():.0f}" if val=="win" else f"{x[val].mean():.1f}")
        rows.append(r)
    return pd.DataFrame(rows)
for t,v in (("COUNT","n"),("WIN %","win"),("NET observed fills","net_obs"),("NET assumed 78->67","net_asm")):
    P(f"\n## Start-price bucket x lead: {t}"); P(md(grid(v)))
P("\n## By start bucket")
rows=[]
for b,g in e.groupby("bucket"):
    rr=g[g['sample']=='RESEARCH']; oo=g[g['sample']=='OOS']; s=summ(g)
    rows.append(dict(bucket=int(b),range=f"{5*(int(b)-1)}-{5*int(b)}%",n=s["n"],win=s["win"],ci=s["ci"],net_asm=s["net_asm"],net_obs=s["net_obs"],t_obs=s["t_obs"],hedge_obs=s["hedge_obs"],res_n=len(rr),res_obs=round(rr.net_obs.mean(),1) if len(rr) else "",oos_n=len(oo),oos_obs=round(oo.net_obs.mean(),1) if len(oo) else ""))
P(md(pd.DataFrame(rows)))
e["grp"]=pd.cut(e.start_mid,[0,35,45,55,65,100],labels=["<=35","35-45","45-55","55-65",">65"])
P("\n## Coarse start groups")
rows=[]
for k,g in e.groupby("grp",observed=True):
    rr=g[g['sample']=='RESEARCH']; oo=g[g['sample']=='OOS']; s=summ(g)
    rows.append(dict(start=k,n=s["n"],win=s["win"],net_asm=s["net_asm"],net_obs=s["net_obs"],t_obs=s["t_obs"],res_n=len(rr),res_obs=round(rr.net_obs.mean(),1),oos_n=len(oo),oos_obs=round(oo.net_obs.mean(),1)))
P(md(pd.DataFrame(rows)))
for nm,g in (("ALL",e),("RESEARCH",e[e['sample']=='RESEARCH']),("OOS",e[e['sample']=='OOS'])):
    r=np.corrcoef(g.start_mid.rank(),g.win.astype(float).rank())[0,1]; r2=np.corrcoef(g.lead.rank(),g.win.astype(float).rank())[0,1]
    P(f"- Spearman vs win [{nm}] n={len(g)}: start r={r:+.3f} (z~{r*math.sqrt(len(g)-1):+.2f}); lead r={r2:+.3f} (z~{r2*math.sqrt(len(g)-1):+.2f})")
open("report_combined.md","w").write("\n".join(out)); e.to_csv("combined_trades_lead3plus.csv",index=False)
