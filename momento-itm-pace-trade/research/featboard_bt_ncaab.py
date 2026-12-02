import json,numpy as np,pandas as pd,sys
G='/Users/user/MomentoArchive/gap/'
pub=json.load(open(sys.argv[1]))
games=pub['games'] if 'games' in pub else pub
mk=json.load(open(G+'private/pack_private_ncaab.json'))['market']
rows=[]
for g in games:
    k=mk.get(g['id'])
    if not k: continue
    for K,nb,na,win,pnl,fee,*_ in k['lad']:
        rows.append(dict(gid=g['id'],sp=g.get('sp'),mid=(nb+na)/2,win=win,pnl=pnl,I=k['I'],S=g['S'],F=g['F'],poss=g['poss'],ppa=g['ppa'],xpa=g['xpa'],lk=g['lk'],tpr=g['tpa']/max(g['fga'],1),tp=g['tpm']/g['tpa'] if g['tpa'] else np.nan,ftr=g['fta']/max(g['fga'],1)))
d=pd.DataFrame(rows);d['pace']=d.poss;d['gap']=d.S-d.I/2
x=d[d.mid.between(60,80)].copy();x['res']=x.win*100-x.mid
print('rungs',len(d),'ITM',len(x),'games',x.gid.nunique())
rng=np.random.default_rng(1)
def ci(df,col):
    g=df.groupby('gid')[col].agg(['sum','count']);n=len(g);s,c=g['sum'].values,g['count'].values
    b=[(lambda i:s[i].sum()/c[i].sum())(rng.integers(0,n,n)) for _ in range(2000)]
    return s.sum()/c.sum(),np.percentile(b,2.5),np.percentile(b,97.5),n
print('baseline pnl',[round(float(v),2) for v in ci(x,'pnl')])
out=[]
for f in ['ppa','xpa','lk','tpr','tp','ftr','pace','gap']:
    q=x[f].rank(pct=True)
    for nm,m in [('low',q<=1/3),('high',q>=2/3)]:
        s=x[m];p=ci(s,'pnl');out.append((f,nm,len(s),p[3],round(p[0],2),round(p[1],2),round(p[2],2)))
print(pd.DataFrame(out,columns=['feature','third','rungs','games','pnl_c','lo','hi']).to_string(index=False))
g=d.groupby('gid').first();g['miss']=g.F-g.I
print({c:round(g[c].corr(g.miss),3) for c in ['ppa','xpa','lk','tpr','tp','ftr','pace','gap']})
