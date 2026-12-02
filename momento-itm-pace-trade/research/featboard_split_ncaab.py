"""Chronological split: thresholds (terciles) fixed on the EARLY half of games, evaluated on the LATER half. One feature (luck) + the composite hot-half flag."""
import json,numpy as np,pandas as pd,sys
G='/Users/user/MomentoArchive/gap/'
games=json.load(open(sys.argv[1]));games=games['games'] if 'games' in games else games
mk=json.load(open(G+'private/pack_private_ncaab.json'))['market']
rows=[]
for g in games:
    k=mk.get(g['id'])
    if not k: continue
    for K,nb,na,win,pnl,fee,*_ in k['lad']:
        m=(nb+na)/2
        if 60<=m<=80: rows.append(dict(gid=g['id'],d=g['d'],pnl=pnl,lk=g['lk'],ppa=g['ppa'],xpa=g['xpa'],tp=g['tpm']/g['tpa'] if g['tpa'] else np.nan))
x=pd.DataFrame(rows).sort_values('d');ds=sorted(x.d.unique());cut=ds[len(ds)//2];dev=x[x.d<=cut];ev=x[x.d>cut]
print('dev',dev.gid.nunique(),'games to',cut,'| eval',ev.gid.nunique(),'games')
rng=np.random.default_rng(2)
def ci(df):
    g=df.groupby('gid').pnl.agg(['sum','count']);s,c=g['sum'].values,g['count'].values;n=len(g)
    b=[s[i].sum()/c[i].sum() for i in (rng.integers(0,n,n) for _ in range(2000))]
    return round(s.sum()/c.sum(),2),round(np.percentile(b,2.5),2),round(np.percentile(b,97.5),2),n
for f in ['lk','ppa','xpa','tp']:
    hi=dev[f].quantile(2/3);lo=dev[f].quantile(1/3)
    print(f,'thr hi>=%.3f'%hi,'| DEV hi',ci(dev[dev[f]>=hi]),'lo',ci(dev[dev[f]<=lo]),'| EVAL hi',ci(ev[ev[f]>=hi]),'lo',ci(ev[ev[f]<=lo]),'all',ci(ev))
