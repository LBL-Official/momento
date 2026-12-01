"""Fit the normal model on DEV, score every entry, attach realised results. Writes data/deep_scored.parquet, data/deep_models_summary.json."""
import glob, json, pickle, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np, pandas as pd
import deep_model as M
NB = Path(__file__).resolve().parents[1]
df = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(str(NB / "data/deep/*.parquet")))], ignore_index=True)
df["split"] = np.where(df.date <= "2026-11-17", "DEV", np.where(df.src == "recorder", "EVAL2", "EVAL"))
gw = M.gw_frame(df); gw["split"] = np.where(gw.date <= "2026-11-17", "DEV", np.where(gw.date >= "2026-11-26", "EVAL2", "EVAL"))
models = M.fit(gw[gw.split == "DEV"]); P = M.predict(models, gw)
df = df.merge(P[["espn_id", "window", "mu", "sigma", "T_model", "D_pts", "D_sig"]], on=["espn_id", "window"], how="left")
df["p_norm"] = M.p_under(df.strike, df.S, df.mu, df.sigma)
df["p_emp"] = np.nan
for w in df.window.unique():
    if w in models:
        m = df.window == w; df.loc[m, "p_emp"] = M.p_under(df.strike[m], df.S[m], df.mu[m], df.sigma[m], models, w, empirical=True)
df["edge_c"] = 100 * df.p_norm - df.bid
df.to_parquet(NB / "data/deep_scored.parquet"); N = M.normality(models); N.to_csv(NB / "data/deep_normality.csv", index=False)
pickle.dump({k: (v if k == "pre_mean" else {kk: vv for kk, vv in v.items()}) for k, v in models.items()}, open(NB / "data/deep_models.pkl", "wb"))
print(len(df), "entries;", df.groupby("split").espn_id.nunique().to_dict(), "games"); print(N.round(3).to_string())
