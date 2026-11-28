"""Evaluate the three frozen candidates (out/candidate_frozen.json) on EVAL1 (archive 11-18..11-23), EVAL2 (recorder 11-26..27) and pooled.
Also writes the tables used by REPORT.md. DEV figures for the same cells are printed beside them."""
import sys, json
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1/code")
import numpy as np, pandas as pd, panel
from lib import *
df, P = panel.load_entries(include_rec=True); df = panel.add_history(df)
df["split"] = np.where(df.date <= "2026-11-17", "DEV", np.where(df.src.eq("recorder") if "src" in df else False, "EVAL2", "EVAL1"))
cand = json.load(open("out/candidate_frozen.json"))
o = panel.policies(df, P); codes = pd.factorize(df.espn_id)[0]
o_mid = panel.policies(df, P, entry="mid"); o_ask = panel.policies(df, P, entry="no_ask")
def mask(c):
    m = (df.window == c["window"]).values & (df.spread <= c.get("spread_max", 10)).values & (df.accel >= c["accel_lo"]).values & (df.accel < c["accel_hi"]).values
    m &= (df.no_bid >= c["bid_lo"]).values & (df.no_bid < c["bid_hi"]).values & (df.atm_offset >= 1).values
    if c.get("surprise_max") is not None: m &= (df.surprise <= c["surprise_max"]).values
    return m
def describe(m, tag):
    out = {"tag": tag, "games": int(len(np.unique(codes[m]))), "entries": int(m.sum())}
    if out["games"] == 0: return out
    out["mean_entry_bid"] = float(df.no_bid[m].mean()); out["mean_spread"] = float(df.spread[m].mean()); out["mean_accel"] = float(df.accel[m].mean())
    out["settle"] = cell_stats(codes, o["settle"], m); out["win_rate"] = float(game_means(codes, df.no_wins.values.astype(float), m)[0].mean())
    out["settle_mid"] = cell_stats(codes, o_mid["settle"], m); out["settle_ask"] = cell_stats(codes, o_ask["settle"], m)
    for t in (5, 10, 15, 20):
        out[f"hit_{t}_ever"] = float(game_means(codes, o[f"reach_{t}"].astype(float), m)[0].mean())
        out[f"unreachable_{t}"] = float(1 - game_means(codes, o[f"reachable_{t}"].astype(float), m)[0].mean())
        for k in ("nto", "5m"):
            out[f"hit_{t}_{k}"] = float(game_means(codes, o[f"hit_{t}_{k}"].astype(float), m)[0].mean())
            out[f"scalp_{t}_{k}"] = cell_stats(codes, o[f"scalp_{t}_{k}"], m)
            out[f"scalp_{t}_{k}_mid"] = cell_stats(codes, o_mid[f"scalp_{t}_{k}"], m)["mean"]; out[f"scalp_{t}_{k}_ask"] = cell_stats(codes, o_ask[f"scalp_{t}_{k}"], m)["mean"]
        tt = o[f"time_{t}"][m]; out[f"median_time_to_{t}_s"] = float(np.nanmedian(tt)) if np.isfinite(tt).any() else None
        out[f"dd_{t}_mean"] = float(np.nanmean(o[f"dd_{t}"][m])); out[f"dd_{t}_p10"] = float(np.nanpercentile(o[f"dd_{t}"][m], 10))
    for sp in ("nto", "5m", "settle"):
        out[f"mfe_{sp}"] = float(np.nanmean(o[f"mfe_{sp}"][m])); out[f"mae_{sp}"] = float(np.nanmean(o[f"mae_{sp}"][m])); out[f"underwater_{sp}"] = float(np.nanmean(o[f"underwater_{sp}"][m]))
    out["fallback_share_10_nto"] = float(game_means(codes, o["fallback_10_nto"].astype(float), m)[0].mean())
    return out
res = {}
for name in ("primary", "secondary_scalp", "secondary_low_scoring"):
    c = cand[name]; base = mask(c)
    for sp in ("DEV", "EVAL1", "EVAL2"):
        res[f"{name}:{sp}"] = describe(base & (df.split == sp).values, f"{name}:{sp}")
    res[f"{name}:EVAL"] = describe(base & df.split.isin(["EVAL1", "EVAL2"]).values, f"{name}:EVAL")
json.dump(res, open("out/eval_results.json", "w"), indent=1, default=float)
for k, v in res.items():
    if v["games"]: print(k, v["games"], "games", v["entries"], "entries | settle", round(v["settle"]["mean"], 2), "CI", round(v["settle"]["lo"], 2), round(v["settle"]["hi"], 2), "| win", round(v["win_rate"], 3), "| bid", round(v["mean_entry_bid"], 1),
                          "| scalp10 nto", round(v["scalp_10_nto"]["mean"], 2), "5m", round(v["scalp_10_5m"]["mean"], 2), "| hit10 ever", round(v["hit_10_ever"], 2), "hit20", round(v["hit_20_ever"], 2))
    else: print(k, "0 games")
df.to_pickle("out/panel_all.pkl")
