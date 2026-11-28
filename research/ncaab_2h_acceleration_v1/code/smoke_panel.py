import sys; sys.path.insert(0,'/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code')
import panel, numpy as np, pandas as pd
pd.set_option('display.width',250,'display.max_columns',80)
df,P=panel.load_entries(); print(df.shape, P.shape, P.nbytes/1e6)
df=panel.add_history(df)
print(df[['surprise','H1_pct','usual_rate','accel','gap_usual']].describe().T)
o=panel.policies(df,P)
for k in ['reach_10','reach_20','scalp_10_nto','scalp_10_5m','settle','reachable_20']: print(k, np.nanmean(o[k]))
