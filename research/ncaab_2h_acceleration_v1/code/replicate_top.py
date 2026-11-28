"""Do the top DEV grid cells replicate on EVAL? (post-freeze diagnostic, not a selection step)"""
import sys, json
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd, panel
from lib import *
df, P = panel.load_entries(include_rec=True); df = panel.add_history(df)
df["ev"] = df.date > "2026-11-17"; o = panel.policies(df, P); codes = pd.factorize(df.espn_id)[0]
R = pd.read_parquet("out/dev_grid.parquet").sort_values("score", ascending=False)
cand = json.load(open("out/candidate_frozen.json"))
q = cand["secondary_low_scoring"]["surprise_max"]; qq = {"ALL": np.inf, "q25": q, "q10": -13.49}
rows = []
for r in R.head(200).itertuples():
    m = (df.window == r.window).values & (df.spread <= 10).values & (df.surprise <= qq[r.surprise_cut]).values if r.surprise_cut != "ALL" else (df.window == r.window).values & (df.spread <= 10).values
    m = m & (df.accel >= r.acc_lo).values & ((df.accel < r.acc_lo + r.acc_w).values if r.acc_w < 999 else True) & (df.no_bid >= r.bid_lo).values & (df.no_bid < r.bid_hi).values
    if r.money == "ITM": m &= (df.atm_offset >= 1).values
    if r.money == "ATMOTM": m &= (df.atm_offset <= 0).values
    v = polcol(o, (r.policy, r.target)); me = m & df.ev.values
    gm, _, n = game_means(codes, v, me)
    rows.append((r.score, r.mean, n, gm.mean() if n else np.nan, r.policy))
T = pd.DataFrame(rows, columns=["dev_score", "dev_mean", "eval_games", "eval_mean", "policy"])
out = {}
for k in (20, 50, 200):
    t = T.head(k).dropna(); out[f"top{k}"] = dict(cells=len(t), eval_mean_positive_share=float((t.eval_mean > 0).mean()), mean_dev=float(t.dev_mean.mean()), mean_eval=float(t.eval_mean.mean()), median_eval_games=float(t.eval_games.median()))
t = T.dropna(); out["corr_dev_eval_top200"] = float(np.corrcoef(t.dev_mean, t.eval_mean)[0, 1])
for pol in ("settle", "nto", "5m"):
    t = T[T.policy == pol].dropna()
    if len(t): out[f"{pol}_top200"] = dict(cells=len(t), mean_dev=float(t.dev_mean.mean()), mean_eval=float(t.eval_mean.mean()), pos_share=float((t.eval_mean > 0).mean()))
json.dump(out, open("out/replicate_top.json", "w"), indent=1); print(json.dumps(out, indent=1))
