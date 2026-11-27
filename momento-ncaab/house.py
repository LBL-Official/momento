"""HOUSE v0: independent remaining-scoring distribution for NCAAB totals. Uses only information received by decision time:
score, regulation clock, margin and (when known) the pregame closing total. Empirical conditional resampling on 2024-26 P5 history:
R_reg = fitted mean (regression of remaining points on score-to-date [+ closing total]) + resampled residual, kernel-weighted on
margin (for endgame / overtime). Overtime is each neighbor game's own overtime points. NOT used (unavailable): team tempo/efficiency priors,
shot mix, lineups, bonus by side, intentional-foul model. Exploratory until calibrated against market prices."""
from __future__ import annotations
import json, math
from pathlib import Path
import numpy as np

import os
HIST_PATH = Path(os.environ.get("MOMENTO_HIST") or Path(__file__).parent / "hist" / "games.json")      # one league per process: NBA desk points this at momento-nba/hist/games.json
H = json.loads(HIST_PATH.read_text())
L = len(H[0]["tp"]) - 1                                  # regulation length in minutes, from the data (NCAAB 40, NBA 48)
TP = np.array([r["tp"] for r in H], float); MG = np.array([r["mg"] for r in H], float); OT = np.array([r["ot"] for r in H], float)
PT = np.array([r["pt"] if r["pt"] else np.nan for r in H], float); HAS_PT = ~np.isnan(PT)
SEASON = np.array([r["season"] for r in H]); GID = np.array([r["gid"] for r in H])
FIT = {}

def _fit(j, use_pt, rows=None):
    key = (j, use_pt, None if rows is None else rows.tobytes())
    if key in FIT: return FIT[key]
    idx = np.arange(len(H)) if rows is None else rows
    if use_pt: idx = idx[HAS_PT[idx]]
    X = np.column_stack([np.ones(len(idx)), TP[idx, j]] + ([PT[idx]] if use_pt else []))
    y = TP[idx, L] - TP[idx, j]
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    res = y - X @ beta; FIT[key] = (beta, idx, res); return FIT[key]

def forecast(S, m, margin, pt=None, strikes=(), seed=7, boots=120):
    """m = regulation minutes left (0<m<L)."""
    if m <= 0 or m >= L: return {"ok": False, "reason": f"regulation clock outside (0,{L:g})"}
    e = L - m
    if e < 2: return {"ok": False, "reason": "fewer than 2 minutes played; forecast withheld"}
    j = int(min(L - 1, max(2, round(e)))); mj = L - j
    use_pt = pt is not None
    beta, idx, res = _fit(j, use_pt)
    mu_j = beta[0] + beta[1] * S + (beta[2] * pt if use_pt else 0.0)
    scale = m / mj
    mu = max(0.0, mu_j * scale)
    sd_m = 3 + 0.6 * math.sqrt(mj)
    w = np.exp(-0.5 * ((MG[idx, j] - margin) / sd_m) ** 2); w = w / w.sum()
    Rreg = np.maximum(0, np.round(mu + res * math.sqrt(scale)))
    ot = OT[idx]
    fin = S + Rreg + ot                         # final total incl. OT
    order = np.argsort(fin); cw = np.cumsum(w[order]); fs = fin[order]
    def q(p): return float(fs[min(len(fs) - 1, np.searchsorted(cw, p))])
    mean = float((w * fin).sum()); sd = float(math.sqrt((w * (fin - mean) ** 2).sum()))
    reg_fin = S + Rreg
    rng = np.random.default_rng(seed); out_s = {}
    ess = float(1 / (w ** 2).sum())
    B = rng.choice(len(idx), size=(boots, len(idx)), p=w)
    for K in strikes:
        fl = math.floor(K); p = float(w[fin <= fl].sum())
        bs = (fin[B] <= fl).mean(axis=1)
        out_s[K] = {"p_under": p, "se": float(bs.std()), "lo": float(np.percentile(bs, 5)), "hi": float(np.percentile(bs, 95)),
                    "normal_p": float(0.5 * (1 + math.erf((fl + 0.5 - mean) / (sd * math.sqrt(2))))) if sd > 0 else None,
                    "z_score": (K - mean) / sd if sd > 0 else None}
    # benchmarks (final-total point forecasts)
    bench = {"straight_line": S / e * L, "pregame_anchored": (S + (pt * m / L if pt else None)) if pt else None,
             "uplift_775": (S * 2 + 7.75 if abs(e - L / 2) < .6 and L == 40 else None)}
    return {"ok": True, "model": "house-v0 (empirical, pregame-anchored regression; exploratory)", "S": S, "m": m, "margin": margin, "pt": pt,
            "r_house": mu / m, "E_R_reg": mu, "mean": mean, "median": q(.5), "sd": sd, "p16": q(.16), "p84": q(.84), "p_ot": float(w[ot > 0].sum()),
            "reg_mean": float((w * reg_fin).sum()), "ess": ess, "n": len(idx), "strikes": out_s, "bench": bench,
            "resid_sd": float(res.std()), "unavailable": ["team tempo/efficiency priors", "shot mix / FT trips / TO / OREB conversion", "lineups", "bonus by side", "intentional-foul model"]}

def backtest():
    """Chronological check of final-total point forecasts at e=20 and e=30: house-v0 vs straight-line, pregame-anchored, +7.75 uplift.
    No-line model: train 2024-25, test 2025-26. Line models: train first 60% of dated 2025-26 games, test last 40%."""
    out = {}
    s24 = np.where(SEASON == "2024-25")[0]; s25 = np.where(SEASON == "2025-26")[0]
    order25 = s25[np.argsort(GID[s25].astype(float))]; cut = int(len(order25) * .6); tr25, te25 = order25[:cut], order25[cut:]
    te25pt = te25[HAS_PT[te25]]; tr25pt = tr25[HAS_PT[tr25]]
    for j in (L // 2, 3 * L // 4):
        def pred(tr, te, use_pt):
            beta, *_ = _fit(j, use_pt, tr)
            X = np.column_stack([np.ones(len(te)), TP[te, j]] + ([PT[te]] if use_pt else []))
            return TP[te, j] + X @ beta
        y = lambda te: TP[te, L]
        r = {}
        p1 = pred(s24, s25, False); r["house_nopt"] = [float(np.abs(p1 - y(s25)).mean()), float(np.sqrt(((p1 - y(s25)) ** 2).mean()))]
        p2 = pred(tr25pt, te25pt, True); r["house_pt"] = [float(np.abs(p2 - y(te25pt)).mean()), float(np.sqrt(((p2 - y(te25pt)) ** 2).mean()))]
        sl = TP[te25pt, j] / j * L; r["straight_line"] = [float(np.abs(sl - y(te25pt)).mean()), float(np.sqrt(((sl - y(te25pt)) ** 2).mean()))]
        pa = TP[te25pt, j] + PT[te25pt] * (L - j) / L; r["pregame_anchored"] = [float(np.abs(pa - y(te25pt)).mean()), float(np.sqrt(((pa - y(te25pt)) ** 2).mean()))]
        if j == 20 and L == 40:
            up = TP[te25pt, 20] * 2 + 7.75; r["uplift_775"] = [float(np.abs(up - y(te25pt)).mean()), float(np.sqrt(((up - y(te25pt)) ** 2).mean()))]
        r["n_test_pt"] = int(len(te25pt)); r["n_test_nopt"] = int(len(s25)); out[f"e{j}"] = r
    out["note"] = "values are [MAE, RMSE] in final-total points (regulation only, so OT games add error to all); no market prices in history, so log loss / calibration vs the market cannot be computed here"
    return out

class Dist:
    """Weighted empirical distribution of the FINAL total (including OT). p_le(x)=P(T<=x) is exact on integers, interpolated between them."""
    def __init__(self, fin, w, S, m):
        o = np.argsort(fin); self.fs = fin[o]; self.cw = np.cumsum(w[o]); self.S, self.m = S, m; self.fin, self.w = fin, w
        self.mean = float((w * fin).sum()); self.sd = float(math.sqrt((w * (fin - self.mean) ** 2).sum()))
    def p_le(self, x):
        if x < self.fs[0]: return 0.0
        i = np.searchsorted(self.fs, math.floor(x), side="right") - 1
        return float(self.cw[i]) if i >= 0 else 0.0
    def q(self, p): return float(self.fs[min(len(self.fs) - 1, np.searchsorted(self.cw, p))])

def distribution(S, m, margin, pt=None):
    if m <= 0 or m >= L or L - m < 2: return None
    e = L - m; j = int(min(L - 1, max(2, round(e)))); mj = L - j; use_pt = pt is not None
    beta, idx, res = _fit(j, use_pt)
    mu = max(0.0, (beta[0] + beta[1] * S + (beta[2] * pt if use_pt else 0.0)) * (m / mj))
    sd_m = 3 + 0.6 * math.sqrt(mj); w = np.exp(-0.5 * ((MG[idx, j] - margin) / sd_m) ** 2); w /= w.sum()
    fin = S + np.maximum(0, np.round(mu + res * math.sqrt(m / mj))) + OT[idx]
    d = Dist(fin, w, S, m); d.E_R_reg = mu; d.p_ot = float(w[OT[idx] > 0].sum()); d.n = len(idx); d.ess = float(1 / (w ** 2).sum()); return d
