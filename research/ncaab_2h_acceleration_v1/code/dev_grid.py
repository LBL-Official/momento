"""DEV-only candidate search per SPEC.md. Writes out/dev_grid.parquet and out/candidate_frozen.json. Reads no evaluation date."""
import sys, json, itertools, hashlib
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd, panel
from lib import *
DEV_DATES = [f"2026-11-{d:02d}" for d in range(3, 18)]
df, P = panel.load_entries(DEV_DATES); df = panel.add_history(df)
o = panel.policies(df, P)
codes = pd.factorize(df.espn_id)[0]
q = {w: (float(df[(df.window == w)].drop_duplicates("espn_id").surprise.quantile(.25)), float(df[(df.window == w)].drop_duplicates("espn_id").surprise.quantile(.10))) for w in ("HALF", "TO1")}
print("DEV surprise quantiles q25,q10:", q)
bands = [(40, 60), (50, 65), (60, 75), (65, 80), (70, 85), (75, 90), (60, 80), (50, 80)]
base = (df.spread <= 10).values & df.surprise.notna().values
res = []
polv = {p: polcol(o, p) for p in POL}
hit_by = {p: o[f"hit_{p[1]}_{p[0]}"] for p in POL if p[0] != "settle"}
for w in ("HALF", "TO1"):
    mw = base & (df.window == w).values
    for scut_name, cut in (("ALL", np.inf), ("q25", q[w][0]), ("q10", q[w][1])):
        ms = mw & (df.surprise.values <= cut)
        for lo_a in range(-10, 70, 10):
            for width in (20, None):
                ma = ms & (df.accel.values >= lo_a) & ((df.accel.values < lo_a + width) if width else True)
                if ma.sum() < 150: continue
                for (b0, b1) in bands:
                    mb = ma & (df.no_bid.values >= b0) & (df.no_bid.values < b1)
                    if mb.sum() < 150: continue
                    for mon, mm in (("any", mb), ("ITM", mb & (df.atm_offset.values >= 1)), ("ATMOTM", mb & (df.atm_offset.values <= 0))):
                        if mm.sum() < 150 or len(np.unique(codes[mm])) < 40: continue
                        for p in POL:
                            gm, u, n = game_means(codes, polv[p], mm)
                            sc = gm.mean() - gm.std(ddof=1) / np.sqrt(n)
                            res.append((w, scut_name, lo_a, width or 999, b0, b1, mon, p[0], p[1], n, int(mm.sum()), gm.mean(), sc))
R = pd.DataFrame(res, columns="window surprise_cut acc_lo acc_w bid_lo bid_hi money policy target games entries mean score".split())
R.to_parquet("out/dev_grid.parquet")
print(len(R), "cells; share score>0:", (R.score > 0).mean(), "; share mean>0:", (R["mean"] > 0).mean())
print(R.sort_values("score", ascending=False).head(15).to_string())
for pol in ("scalp", "settle"):
    sub = R[R.policy == "settle"] if pol == "settle" else R[R.policy != "settle"]
    print(pol, "best", sub.sort_values("score", ascending=False).head(3)[["window", "surprise_cut", "acc_lo", "acc_w", "bid_lo", "bid_hi", "money", "policy", "target", "games", "mean", "score"]].to_string())
best = R.sort_values("score", ascending=False).iloc[0]
cand = {k: (v.item() if hasattr(v, "item") else v) for k, v in best.items()}
cand["surprise_cut_value"] = None if cand["surprise_cut"] == "ALL" else q[cand["window"]][0 if cand["surprise_cut"] == "q25" else 1]
cand["dev_q"] = q; cand["n_cells_scanned"] = int(len(R)); cand["dev_share_score_pos"] = float((R.score > 0).mean())
json.dump(cand, open("out/candidate_frozen.json", "w"), indent=1); print(cand)
