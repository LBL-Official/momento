import numpy as np, pandas as pd, sys, json
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import panel

POL = [("nto", 10), ("nto", 15), ("nto", 20), ("5m", 10), ("5m", 15), ("5m", 20), ("settle", 0)]
def polcol(o, pol):
    k, t = pol
    return o["settle"] if k == "settle" else o[f"scalp_{t}_{k}"]

def game_means(codes, vals, mask):
    """per-game mean of vals over rows in mask -> (means, n_games)"""
    c = codes[mask]; v = vals[mask]
    if len(c) == 0: return np.array([]), np.array([]), 0
    u, inv = np.unique(c, return_inverse=True)
    s = np.bincount(inv, weights=v); n = np.bincount(inv)
    return s / n, u, len(u)

def boot_ci(gm, B=2000, seed=0):
    if len(gm) < 3: return (np.nan, np.nan)
    r = np.random.default_rng(seed); idx = r.integers(0, len(gm), (B, len(gm)))
    m = gm[idx].mean(axis=1); return float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))

def cell_stats(codes, vals, mask):
    gm, u, n = game_means(codes, vals, mask)
    if n == 0: return dict(games=0, entries=0, mean=np.nan, se=np.nan, lo=np.nan, hi=np.nan, best_share=np.nan)
    lo, hi = boot_ci(gm)
    pos = gm[gm > 0]; tot = gm.sum()
    return dict(games=n, entries=int(mask.sum()), mean=float(gm.mean()), se=float(gm.std(ddof=1) / np.sqrt(n)) if n > 1 else np.nan, lo=lo, hi=hi,
                best_share=float(gm.max() / tot) if tot > 0 else np.nan)
