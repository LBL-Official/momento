"""DEV-only search per SPEC.md. Writes out/dev_grid.parquet and out/candidate_frozen.json. Reads no evaluation row (they are masked out before any statistic)."""
import sys, json, time
sys.path.insert(0, "/Users/user/Desktop/Momento/research/ncaab_pace_gap_ladder_v2/code")
from lib2 import *
df, P = load_all(); dev = (df.split == "DEV").values
df, P = df[dev].reset_index(drop=True), P[dev]
ex = exit_grid(); out, _ = simulate(df, P, ex); names = list(out); X = np.stack([out[k] for k in names], axis=1)
codes = pd.factorize(df.espn_id + "|" + df.window)[0]
Q25 = -7.5238627103298015; H63 = 63
pops = {"low_abs": (df.H1 <= H63).values, "low_sur": (df.surprise <= Q25).values, "either": ((df.H1 <= H63) | (df.surprise <= Q25)).values, "all": np.ones(len(df), bool)}
off = df.atm_offset.values
baskets = {"ATM": off == 0, "OTM1": off == -1, "OTM2+": off <= -2, "ITM1+": off >= 1, "ATM+OTM1": (off == 0) | (off == -1), "L3": (off >= -1) & (off <= 1), "BAND": np.ones(len(df), bool)}
bands = [(25, 35), (30, 40), (35, 45), (40, 50), (30, 50), (45, 60)]
gaps = [0.0, 0.15, 0.30, 0.45]
rows = []; t0 = time.time()
for w in ("HALF", "TO1"):
    mw = (df.window == w).values
    for pn, pm in pops.items():
        for gf in gaps:
            mg = mw & pm & (df.gap.values >= gf)
            if mg.sum() < 100: continue
            for b0, b1 in bands:
                mb = mg & (df.no_bid.values >= b0) & (df.no_bid.values < b1)
                if mb.sum() < 100: continue
                for bn, bm in baskets.items():
                    m = mb & bm
                    if m.sum() < 100: continue
                    c = codes[m]; u, inv = np.unique(c, return_inverse=True); ng = len(u)
                    if ng < 30: continue
                    cnt = np.bincount(inv).astype(float); Xm = X[m]
                    G = np.stack([np.bincount(inv, weights=Xm[:, j]) for j in range(Xm.shape[1])], axis=1) / cnt[:, None]
                    mean = G.mean(axis=0); se = G.std(axis=0, ddof=1) / np.sqrt(ng)
                    for j, nme in enumerate(names):
                        rows.append((w, pn, gf, b0, b1, bn, nme, ng, int(m.sum()), mean[j], mean[j] - se[j]))
R = pd.DataFrame(rows, columns="window pop gap_floor bid_lo bid_hi basket exit games entries mean score".split())
R["has_stop"] = R.exit.str.contains(r"SL\d"); R["has_rev"] = R.exit.str.contains("REV")
R.to_parquet("../out/dev_grid.parquet"); print(len(R), "cells in", round(time.time() - t0), "s; share score>0", (R.score > 0).mean(), "share mean>0", (R["mean"] > 0).mean())
c = ["window", "pop", "gap_floor", "bid_lo", "bid_hi", "basket", "exit", "games", "entries", "mean", "score"]
pd.set_option("display.width", 250)
print(R.sort_values("score", ascending=False).head(12)[c].to_string())
print("STOP"); print(R[R.has_stop].sort_values("score", ascending=False).head(4)[c].to_string())
print("REV"); print(R[R.has_rev].sort_values("score", ascending=False).head(4)[c].to_string())
print("LADDER"); print(R[R.basket.isin(["L3", "BAND"])].sort_values("score", ascending=False).head(4)[c].to_string())
print("hold-to-settlement benchmark top"); print(R[R.exit == "TP-|SL-|settle"].sort_values("score", ascending=False).head(4)[c].to_string())
def pick(sub):
    r = sub.sort_values("score", ascending=False).iloc[0]; return {k: (v.item() if hasattr(v, "item") else v) for k, v in r.items()}
cand = dict(frozen_at="after DEV grid, before any evaluation row was read", n_cells=int(len(R)), dev_share_score_pos=float((R.score > 0).mean()), Q25=Q25, H63=H63,
            primary=pick(R), stop=pick(R[R.has_stop]), rev=pick(R[R.has_rev]), ladder=pick(R[R.basket.isin(["L3", "BAND"])]))
json.dump(cand, open("../out/candidate_frozen.json", "w"), indent=1)
