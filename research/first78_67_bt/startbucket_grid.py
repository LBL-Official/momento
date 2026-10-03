import math, numpy as np, pandas as pd
d = pd.read_csv("start_bucket_trades.csv")
d = d[d.lead >= 3].copy()
d["leadc"] = d.lead.clip(upper=10).astype(int)
cols = list(range(3, 11)); lab = {10: "10+"}
def wil(k,n,z=1.96):
    p=k/n; den=1+z*z/n; c=(p+z*z/(2*n))/den; h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den; return 100*(c-h),100*(c+h)
def grid(df, val, fmt="{:.1f}", minn=1):
    rows=[]
    for b,g in df.groupby("bucket"):
        r={"bucket":f"{int(b)} ({5*(int(b)-1)}-{5*int(b)}%)", "n":len(g)}
        for c in cols:
            x=g[g.leadc==c]
            r[lab.get(c,str(c))]= "" if len(x)<minn else (str(len(x)) if val=="n" else (fmt.format(100*x.win.mean()) if val=="win" else fmt.format(x[val].mean())))
        rows.append(r)
    return pd.DataFrame(rows)
def md(t):
    return "| "+" | ".join(t.columns)+" |\n|"+"---|"*len(t.columns)+"\n"+"\n".join("| "+" | ".join(map(str,r))+" |" for r in t.itertuples(index=False))
print("leads<3 dropped:", (pd.read_csv("start_bucket_trades.csv").lead<3).sum(), " kept:", len(d))
for title,val in (("COUNT","n"),("WIN %","win"),("NET cents/contract, observed fills","net_obs"),("NET cents/contract, assumed 78->67","net_asm")):
    t=grid(d,val); print("\n##",title); print(md(t))
# bucket-level summary with research/oos
rows=[]
for b,g in d.groupby("bucket"):
    n=len(g); w=g.win.sum(); lo,hi=wil(w,n)
    rr=g[g['sample']=='RESEARCH']; oo=g[g['sample']=='OOS']
    rows.append(dict(bucket=int(b),range=f"{5*(int(b)-1)}-{5*int(b)}%",n=n,win=round(100*w/n,1),ci=f"{lo:.0f}-{hi:.0f}",net_asm=round(g.net_asm.mean(),1),net_obs=round(g.net_obs.mean(),1),
      hedge_obs=round(g.net_hedge_obs.mean(),1),res_n=len(rr),res_obs=round(rr.net_obs.mean(),1) if len(rr) else "",oos_n=len(oo),oos_obs=round(oo.net_obs.mean(),1) if len(oo) else "",avg_lead=round(g.lead.mean(),1)))
print("\n## BY BUCKET"); print(md(pd.DataFrame(rows)))
# 10-pt groups
d["grp"]=pd.cut(d.start_mid,[0,35,45,55,65,100],labels=["<=35","35-45","45-55","55-65",">65"])
rows=[]
for k,g in d.groupby("grp",observed=True):
    r={"start":k,"n":len(g),"win":round(100*g.win.mean(),1),"net_obs":round(g.net_obs.mean(),1),"net_asm":round(g.net_asm.mean(),1),"res_obs":round(g[g['sample']=='RESEARCH'].net_obs.mean(),1),"oos_obs":round(g[g['sample']=='OOS'].net_obs.mean(),1),"oos_n":int((g['sample']=='OOS').sum())}
    for c in (3,4,5,6,7,8,9,10): x=g[g.leadc==c]; r[f"L{c}"]=f"{len(x)}/{x.net_obs.mean():.1f}" if len(x) else ""
    rows.append(r)
print("\n## COARSE start groups (cells n/net_obs)"); print(md(pd.DataFrame(rows)))
# association
x=d.start_mid.values; y=d.win.values.astype(float); r=np.corrcoef(pd.Series(x).rank(),pd.Series(y).rank())[0,1]; n=len(x)
print("\nspearman start vs win r=%.3f n=%d z~%.2f"%(r,n,r*math.sqrt(n-1)))
for s in ("RESEARCH","OOS"):
    g=d[d['sample']==s]; r=np.corrcoef(g.start_mid.rank(),g.win.astype(float).rank())[0,1]; print(s,"r=%.3f n=%d z~%.2f"%(r,len(g),r*math.sqrt(len(g)-1)))
d.to_csv("start_bucket_trades_lead3plus.csv",index=False)
