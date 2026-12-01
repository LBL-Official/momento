"""Third distribution: HOW GAMES LIKE THIS FINISHED. Kernel-weighted comparable earlier games at the same game minute j; each game contributes ONE
weighted outcome: today's score + that game's realized remaining points. OT-inclusive for contract pricing, regulation-only for the rate diagnostic.
Features are used only if available as-of decision time. Pure numpy; research only."""
from __future__ import annotations
import math
import numpy as np
import house as H

TP, MG, OT, PT, HAS_PT = H.TP, H.MG, H.OT, H.PT, H.HAS_PT
L = H.L
N = len(TP)
_D = np.diff(MG, axis=1)
def _lc_upto(j):
    out = np.zeros(N)
    for k in range(N):
        s = np.sign(MG[k, :j + 1]); s = s[s != 0]
        out[k] = int((np.diff(s) != 0).sum()) if len(s) > 1 else 0
    return out
_cache = {}
def feat(j):
    """Per-game features at game minute j, all computable at that clock."""
    if j in _cache: return _cache[j]
    f = {"margin": np.abs(MG[:, j]) if False else MG[:, j],
         "score_dev": TP[:, j] - PT * j / L,                       # score vs pregame-total expectation (pace relative to the line)
         "rec5": TP[:, j] - TP[:, max(0, j - 5)],                     # points in the last 5 minutes
         "vol": _D[:, :j].std(axis=1) if j > 1 else np.zeros(N),      # 1-min margin-change volatility so far
         "lc": _lc_upto(j)}
    _cache[j] = f; return f

def bandwidths(j):
    mj = L - j
    return {"margin": 3 + 0.6 * math.sqrt(mj), "pt": 6.0, "score_dev": 5.0 + 0.3 * j ** .5, "rec5": 4.5, "vol": 0.45, "lc": 1.6}

AVAILABLE_NOW = ["clock", "margin", "pregame total", "score vs pregame pace (score_dev)", "points in last 5 min", "1-min margin volatility so far", "lead changes so far"]
NOT_AVAILABLE = ["team tempo deviation (needs team priors per historical game)", "observed possessions / PPP (play-level, stored only as halftime aggregates)",
                 "3PA rate / FT trips / bonus status (halftime aggregates only)"]

def weights(j, cur, use, train, bw_mult=1.0):
    """cur: dict of current feature values (margin, pt, score_dev, rec5, vol, lc). use: iterable of feature names. train: index array."""
    f = feat(j); bw = bandwidths(j); logw = np.zeros(len(train))
    for k in use:
        if k == "pt": x = PT[train]
        else: x = f[k][train]
        z = (x - cur[k]) / (bw[k] * bw_mult)
        if np.isnan(z).any(): raise ValueError(f"feature {k} missing in training rows")
        logw += -0.5 * z * z
    w = np.exp(logw - logw.max()); return w / w.sum()

def curve(j, S, cur, use, train=None, bw_mult=1.0):
    train = np.arange(N) if train is None else train
    if "pt" in use or "score_dev" in use: train = train[HAS_PT[train]]
    w = weights(j, cur, use, train, bw_mult)
    rem_reg = TP[train, L] - TP[train, j]; fin = S + rem_reg + OT[train]; fin_reg = S + rem_reg
    o = np.argsort(fin); cw = np.cumsum(w[o]); fs = fin[o]
    q = lambda p: float(fs[min(len(fs) - 1, np.searchsorted(cw, p))])
    o2 = np.argsort(fin_reg); cw2 = np.cumsum(w[o2]); fs2 = fin_reg[o2]
    q2 = lambda p: float(fs2[min(len(fs2) - 1, np.searchsorted(cw2, p))])
    def p_le(x):
        i = np.searchsorted(fs, math.floor(x), side="right") - 1; return float(cw[i]) if i >= 0 else 0.0
    ess = float(1 / (w ** 2).sum())
    out = {"n": len(train), "ess": ess, "q05": q(.05), "q16": q(.16), "q50": q(.5), "q84": q(.84), "q95": q(.95), "mean": float((w * fin).sum()),
           "reg_q16": q2(.16), "reg_q50": q2(.5), "reg_q84": q2(.84), "p_ot": float(w[OT[train] > 0].sum())}
    out["asym"] = (out["q84"] - out["q50"]) / max(1e-9, out["q50"] - out["q16"])      # >1: longer upper tail
    out["tail_asym"] = (out["q95"] - out["q50"]) / max(1e-9, out["q50"] - out["q05"])
    return out, p_le, (fs, cw)

def crps(fs, cw, y):
    """CRPS of the weighted empirical distribution (fs sorted, cw cumulative weights) at outcome y."""
    w = np.diff(np.concatenate([[0.0], cw]))
    a = float((w * np.abs(fs - y)).sum())
    # 0.5 * sum_i sum_k w_i w_k |f_i - f_k| via sorted cumulative trick
    cs = np.cumsum(w * fs); b = float((w * (fs * cw - cs + 0 * fs)).sum()) * 1.0  # sum_i w_i * sum_{k<=i} w_k (f_i - f_k)
    return a - b

def grid_density(fs, cw, lo=60, hi=240, step=2):
    xs = np.arange(lo, hi + step, step); cdf = np.array([cw[np.searchsorted(fs, x, side="right") - 1] if x >= fs[0] else 0.0 for x in xs])
    return xs.tolist(), np.diff(np.concatenate([[0.0], cdf])).tolist(), cdf.tolist()
