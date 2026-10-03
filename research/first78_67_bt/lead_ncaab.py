import math, numpy as np, pandas as pd
d = pd.read_csv("trades_ncaab.csv"); d["win"] = d.net_assumed_c > 0
def wil(k, n, z=1.96):
    p=k/n; den=1+z*z/n; c=(p+z*z/(2*n))/den; h=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den; return 100*(c-h),100*(c+h)
def cell(g):
    n=len(g)
    if n==0: return dict(n=0,W=0,L=0,win=np.nan,ci="",net=np.nan,tot=np.nan,roi=np.nan,obs=np.nan)
    w=int(g.win.sum()); lo,hi=wil(w,n)
    return dict(n=n,W=w,L=n-w,win=100*w/n,ci=f"{lo:.0f}-{hi:.0f}",net=g.net_assumed_c.mean(),tot=g.net_assumed_c.sum(),roi=100*g.net_assumed_c.sum()/g.cost_assumed_c.sum(),obs=g.net_observed_c.mean())
def side(groups):
    rows=[]
    for lab,m in groups:
        r={"lead":lab}
        for s,df in (("RES",d[d['sample']=="RESEARCH"]),("OOS",d[d['sample']=="OOS"]),("ALL",d)):
            for k,v in cell(df[m(df)]).items(): r[f"{s}_{k}"]=v
        rows.append(r)
    return pd.DataFrame(rows)
x="diff_at_entry"
bands=[("<=3",lambda t:t[x]<=3),("4-6",lambda t:t[x].between(4,6)),("7-9",lambda t:t[x].between(7,9)),("10-12",lambda t:t[x].between(10,12)),(">=13",lambda t:t[x]>=13)]
pts=[("<=2",lambda t:t[x]<=2)]+[(str(i),(lambda i:lambda t:t[x]==i)(i)) for i in range(3,15)]+[(">=15",lambda t:t[x]>=15)]
ge=[(f">={k}",(lambda k:lambda t:t[x]>=k)(k)) for k in (0,4,6,7,8,9,10,11,12)]
def md(t,cols):
    t=t[cols].copy()
    for c in t.columns:
        if t[c].dtype.kind=="f": t[c]=t[c].map(lambda v:"" if pd.isna(v) else f"{v:.1f}")
    return "| "+" | ".join(cols)+" |\n|"+"---|"*len(cols)+"\n"+"\n".join("| "+" | ".join(map(str,r))+" |" for r in t.itertuples(index=False))
c1=["lead"]+[f"{s}_{k}" for s in ("RES","OOS","ALL") for k in ("n","W","L","win","net","tot")]
c2=["lead"]+[f"{s}_{k}" for s in ("RES","OOS","ALL") for k in ("n","win","ci","net","roi","obs")]
out=["# NCAAB 2H first-10 FIRST78_67 by lead size at entry\n"]
ov=side([("ALL TRADES",lambda t:t[x]>-100)]); print(md(ov,c2))
for k,t,g in (("pts","Each point",pts),("bands","Bands",bands),("ge","Cumulative lead >= N",ge)):
    T=side(g); T.to_csv(f"lead_ncaab_{k}.csv",index=False); out+=[f"## {t}\n",md(T,c1),"\n",md(T,c2),"\n"]
    if k!="pts": print(t); print(md(T,c2))
xx=d[x].values.astype(float); y=d.win.values.astype(float); r=np.corrcoef(xx,y)[0,1]; b=np.polyfit(xx,y,1)[0]; n=len(xx); se=math.sqrt((1-r*r)/(n-2))*y.std()/xx.std()
for s,df in (("RES",d[d['sample']=="RESEARCH"]),("OOS",d[d['sample']=="OOS"]),("ALL",d)):
    a=df[x].values.astype(float); w=df.win.values.astype(float); rr=np.corrcoef(a,w)[0,1]; bb=np.polyfit(a,w,1)[0]; nn=len(a); ss=math.sqrt((1-rr*rr)/(nn-2))*w.std()/a.std()
    l=f"- {s}: win%% slope {100*bb:+.2f} per +1 lead pt (se {100*ss:.2f}), r={rr:+.3f}, n={nn}"; print(l); out.append(l)
print(d.groupby('phase').size().to_dict(), d.intrabar_ambiguity.mean().round(3), (67-d.stop_close).mean().round(2))
open("report_lead_ncaab.md","w").write("\n".join(out))
