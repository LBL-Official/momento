"""Chronological validation of final-total distribution forecasts (OT-inclusive) at game minutes 10/20/30.
Every test game is scored with models fitted ONLY on strictly earlier games (expanding window); one row per game per minute.
Writes hist/validation.json. No market prices exist in this history, so market-width questions are NOT answered here."""
import json, math, sys
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).parent))
import dists, house as H
TP, MG, OT, PT, HAS_PT, SEASON, GID = H.TP, H.MG, H.OT, H.PT, H.HAS_PT, H.SEASON, H.GID
order = np.lexsort((GID.astype(float), SEASON))          # chronological (season, gid)
rank = np.empty(len(order), int); rank[order] = np.arange(len(order))
pts_idx = order[HAS_PT[order]]; cut = int(len(pts_idx) * .4)
test = pts_idx[cut:]; folds = np.array_split(test, 5)

def house_curve(j, S, margin, pt, train):
    use_pt = pt is not None
    beta, idx, res = H._fit(j, use_pt, train); m = H.L - j
    mu = beta[0] + beta[1] * S + (beta[2] * pt if use_pt else 0.0)
    sd_m = 3 + 0.6 * math.sqrt(m); w = np.exp(-0.5 * ((MG[idx, j] - margin) / sd_m) ** 2); w /= w.sum()
    fin = S + np.maximum(0, np.round(mu + res)) + OT[idx]; o = np.argsort(fin); return fin[o], np.cumsum(w[o])

VARS = {"A margin only (all games)": (["margin"], False), "B margin+pretotal (baseline)": (["margin", "pt"], False),
        "C +score vs pregame pace": (["margin", "pt", "score_dev"], False), "D +last-5-min scoring": (["margin", "pt", "rec5"], False),
        "E +margin volatility": (["margin", "pt", "vol"], False), "F +lead changes": (["margin", "pt", "lc"], False),
        "G all features": (["margin", "pt", "score_dev", "rec5", "vol", "lc"], False), "H house-v0 regression": (None, True)}
res = {}
for j in (H.L // 4, H.L // 2, 3 * H.L // 4):
    f = dists.feat(j); rows = {v: [] for v in VARS}; meta = []
    for fold in folds:
        train_all = order[rank[order] < rank[fold].min()]; train_pt = train_all[HAS_PT[train_all]]
        for g in fold:
            S = int(TP[g, j]); y = TP[g, H.L] + OT[g]
            cur = {"margin": MG[g, j], "pt": PT[g], "score_dev": f["score_dev"][g], "rec5": f["rec5"][g], "vol": f["vol"][g], "lc": f["lc"][g]}
            meta.append((abs(MG[g, j]), y))
            for v, (use, hz) in VARS.items():
                if hz: fs, cw = house_curve(j, S, MG[g, j], PT[g], train_pt)
                else:
                    tr = train_all if v.startswith("A ") else train_pt
                    o, p, (fs, cw) = dists.curve(j, S, cur, use, tr)
                q = lambda p_: fs[min(len(fs) - 1, np.searchsorted(cw, p_))]
                rows[v].append((dists.crps(fs, cw, y), q(.16) <= y <= q(.84), q(.05) <= y <= q(.95), (q(.84) - q(.16)) / 2, y <= q(.5)))
    base = np.array([r[0] for r in rows["B margin+pretotal (baseline)"]]); rng = np.random.default_rng(1); n = len(base); out = {}
    for v, r in rows.items():
        c = np.array([x[0] for x in r]); d = c - base
        bs = [d[rng.integers(0, n, n)].mean() for _ in range(500)]
        out[v] = {"crps": float(c.mean()), "cov68": float(np.mean([x[1] for x in r])), "cov90": float(np.mean([x[2] for x in r])), "w68": float(np.mean([x[3] for x in r])),
                  "below_median": float(np.mean([x[4] for x in r])), "d_crps_vs_baseline": float(d.mean()), "d_ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]}
    # baseline coverage by halftime-margin bucket
    mg = np.array([m[0] for m in meta]); cv = np.array([x[1] for x in rows["B margin+pretotal (baseline)"]]); wd = np.array([x[3] for x in rows["B margin+pretotal (baseline)"]])
    bk = {}
    for lab, lo, hi in (("0-3", 0, 4), ("4-9", 4, 10), ("10+", 10, 999)):
        s = (mg >= lo) & (mg < hi); bk[lab] = {"n": int(s.sum()), "cov68": float(cv[s].mean()) if s.any() else None, "w68": float(wd[s].mean()) if s.any() else None}
    res[f"minute_{j}"] = {"n_test_games": n, "variants": out, "baseline_by_margin": bk}
res["design"] = {"train": "strictly earlier games only (expanding window, 5 chronological folds over the last 60% of games with a closing total)", "test_games": int(len(test)),
                 "scoring": "CRPS of the weighted empirical final-total distribution (lower is better); 68%/90% interval coverage; paired game-bootstrap CI for CRPS difference vs baseline B",
                 "scope": "P5-vs-P5 2024-26 history; closing total available only 2025-26; no market prices -> market-width calibration NOT assessed",
                 "unavailable_features": dists.NOT_AVAILABLE}
H.HIST_PATH.with_name("validation.json").write_text(json.dumps(res, indent=1))
for k, v in res.items():
    if not k.startswith("minute"): continue
    print(k, v["n_test_games"])
    for n_, x in v["variants"].items(): print(f"  {n_:32} crps {x['crps']:.3f}  d {x['d_crps_vs_baseline']:+.3f} [{x['d_ci95'][0]:+.3f},{x['d_ci95'][1]:+.3f}]  cov68 {x['cov68']:.2f} cov90 {x['cov90']:.2f} w68 {x['w68']:.1f}")
