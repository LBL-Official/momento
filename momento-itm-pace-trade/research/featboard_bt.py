import json,numpy as np,pandas as pd
G='/Users/user/MomentoArchive/gap/'
st=pd.read_parquet(G+'nba_states.parquet').set_index('id')
tl=json.load(open(G+'private/nba_tl.json'))
rows=[]
for gid,v in tl.items():
    if gid not in st.index: continue
    s=st.loc[gid]; I=v['I']
    for K,nb,na,win,pnl,fee,*_ in v['lad']:
        mid=(nb+na)/2
        rows.append(dict(gid=gid,K=K,nb=nb,na=na,mid=mid,win=win,pnl=pnl,I=I,spr=v['spr'],H1=s.H1,poss=s.poss,fga=s.fga,tpa=s.tpa,tpm=s.tpm,fta=s.fta,tov=s.tov,oreb=s.oreb,final=s.final_total,ot=s.ot))
d=pd.DataFrame(rows)
d['ppa']=d.H1/d.poss; d['tpr']=d.tpa/d.fga; d['tp']=d.tpm/d.tpa.replace(0,np.nan); d['tovr']=d.tov/d.poss; d['pace']=d.poss
d['gap']=d.H1-(d.I/2)           # first-half points vs market half
d['itm']=d.mid.between(60,80)
print('rungs',len(d),'ITM NO 60-80:',d.itm.sum(),'games',d[d.itm].gid.nunique())
x=d[d.itm].copy()
print('ITM NO baseline: mean pnl %.2fc  win %.3f  mean mid %.1f'%(x.pnl.mean(),x.win.mean(),x.mid.mean()))
x['res']=x.win*100-x.mid   # calibration residual
# bootstrap by game
rng=np.random.default_rng(1)
def ci(df,col):
    g=df.groupby('gid')[col].agg(['sum','count']);n=len(g)
    b=[(lambda i:g['sum'].values[i].sum()/g['count'].values[i].sum())(rng.integers(0,n,n)) for _ in range(2000)]
    return g['sum'].sum()/g['count'].sum(),np.percentile(b,2.5),np.percentile(b,97.5),n
print('baseline res',ci(x,'res'),' pnl',ci(x,'pnl'))
out=[]
for f in ['ppa','tpr','tp','tovr','pace','gap']:
    q=x[f].rank(pct=True)
    for name,m in [('low third',q<=1/3),('high third',q>=2/3)]:
        s=x[m]
        if s.gid.nunique()<10: continue
        r=ci(s,'res');p=ci(s,'pnl');out.append((f,name,len(s),r[3],round(r[0],2),round(r[1],2),round(r[2],2),round(p[0],2),round(p[1],2),round(p[2],2)))
print(pd.DataFrame(out,columns=['feature','bucket','rungs','games','res_c','lo','hi','pnl_c','plo','phi']).to_string(index=False))
# correlation per game of features with final-minus-implied (revert info)
g=d.groupby('gid').first();g['miss']=g.final-g.I
print('corr with final-I (n=%d):'%len(g));print(g[['ppa','tpr','tp','tovr','pace','gap','spr']].corrwith(g.miss).round(3).to_dict())
import statsmodels.api as sm
