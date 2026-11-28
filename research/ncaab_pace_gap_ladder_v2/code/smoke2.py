import sys; sys.path.insert(0,'/Users/user/Desktop/Momento/research/ncaab_pace_gap_ladder_v2/code')
from lib2 import *
df,P=load_all(); print(df.shape, df.split.value_counts().to_dict())
print(df.drop_duplicates(['espn_id','window']).groupby('window').gap.describe())
ex=exit_grid(); print(len(ex)); o,c=simulate(df,P,ex)
for k in list(o)[:3]+['TP-|SL-|settle','TP16|SL-|15m','TP-|SL12|settle','TP16|SL-|REV25|settle']: print(k, round(float(np.nanmean(o[k])),2))
