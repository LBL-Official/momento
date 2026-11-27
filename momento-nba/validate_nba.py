"""NBA chronological validation of final-total distribution forecasts (OT-inclusive) at game minutes 12/24/36, reusing momento-ncaab's house.py / dists.py
(game length from the data). Writes hist/validation.json.
DEV (variant comparison): 2025-26 games with a closing total, chronological, first 40% = initial training, last 60% in 5 expanding-window folds (train = strictly earlier games).
HOLDOUT (sealed, scored ONCE after the variants were fixed, never used to choose anything): 2026-27 regular season to 2026-11-11 (no closing totals exist for these games ->
only no-total variants), trained on all 2024-25 + 2025-26 games.
Market-anchored baseline: P = normal around S + pregame_total * m/L with a chronological-training residual sd (what a pregame line alone implies).
No live market prices exist in the history, so 'beats the in-play market' is NOT testable here; only 'beats the pregame-line anchor'."""
import json, math, os, sys
from pathlib import Path
HERE = Path(__file__).parent
os.environ["MOMENTO_HIST"] = str(HERE / "hist" / "games.json")
sys.path.insert(0, str(HERE.parent / "momento-ncaab"))
import numpy as np
import dists, house as H
TP, MG, OT, PT, HAS_PT, SEASON, GID = H.TP, H.MG, H.OT, H.PT, H.HAS_PT, H.SEASON, H.GID
L = H.L; MINS = (L // 4, L // 2, 3 * L // 4)
order = np.lexsort((GID.astype(float), SEASON)); rank = np.empty(len(order), int); rank[order] = np.arange(len(order))
pts_idx = order[HAS_PT[order] & (SEASON[order] == "2025-26")]; cut = int(len(pts_idx) * .4); test = pts_idx[cut:]; folds = np.array_split(test, 5)
hold = order[SEASON[order] == "2026-27"]; train_hold = order[SEASON[order] != "2026-27"]

def house_curve(j, S, margin, pt, train):
    use_pt = pt is not None; beta, idx, res = H._fit(j, use_pt, train); m = L - j
    mu = beta[0] + beta[1] * S + (beta[2] * pt if use_pt else 0.0)
    sd_m = 3 + 0.6 * math.sqrt(m); w = np.exp(-0.5 * ((MG[idx, j] - margin) / sd_m) ** 2); w /= w.sum()
    fin = S + np.maximum(0, np.round(mu + res)) + OT[idx]; o = np.argsort(fin); return fin[o], np.cumsum(w[o])

def normal_curve(mu, sd):
    xs = np.arange(int(mu - 6 * sd), int(mu + 6 * sd) + 1); cdf = np.array([0.5 * (1 + math.erf((x + .5 - mu) / (sd * math.sqrt(2)))) for x in xs]); cdf /= cdf[-1]
    return xs.astype(float), cdf

def pregame_normal(j, S, pt, train_pt):
    """pregame-line anchor: mean S + pt*(L-j)/L (+ mean OT of training games), sd from the training residuals of the same forecast."""
    r = TP[train_pt, L] + OT[train_pt] - (TP[train_pt, j] + PT[train_pt] * (L - j) / L)
    mu = S + pt * (L - j) / L + float(r.mean()); return normal_curve(mu, float(r.std()))

def straight_normal(j, S, train):
    r = TP[train, L] + OT[train] - TP[train, j] / j * L; return normal_curve(S / j * L + float(r.mean()), float(r.std()))

def score(fs, cw, y):
    q = lambda p_: fs[min(len(fs) - 1, np.searchsorted(cw, p_))]
    return (dists.crps(fs, cw, y), q(.16) <= y <= q(.84), q(.05) <= y <= q(.95), (q(.84) - q(.16)) / 2, y <= q(.5))

def summarize(rows, base_key, rng):
    base = np.array([r[0] for r in rows[base_key]]); n = len(base); out = {}
    for v, r in rows.items():
        c = np.array([x[0] for x in r]); d = c - base; bs = [d[rng.integers(0, n, n)].mean() for _ in range(500)]
        out[v] = {"crps": float(c.mean()), "cov68": float(np.mean([x[1] for x in r])), "cov90": float(np.mean([x[2] for x in r])), "w68": float(np.mean([x[3] for x in r])),
                  "below_median": float(np.mean([x[4] for x in r])), "d_crps_vs_baseline": float(d.mean()), "d_ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]}
    return n, out

VARS = {"A margin only (all games)": (["margin"], False), "B margin+pretotal": (["margin", "pt"], False), "C +score vs pregame pace": (["margin", "pt", "score_dev"], False),
        "D +last-5-min scoring": (["margin", "pt", "rec5"], False), "E +margin volatility": (["margin", "pt", "vol"], False), "F +lead changes": (["margin", "pt", "lc"], False),
        "G all features": (["margin", "pt", "score_dev", "rec5", "vol", "lc"], False), "H house-v0 regression (with total)": (None, True),
        "P pregame-line normal (market anchor)": ("P", None)}
HVARS = {"A margin only (all games)": (["margin"], False), "H0 house-v0 regression (no total)": (None, "nopt"), "S straight-line pace normal (baseline)": ("S", None)}
res = {}; rng = np.random.default_rng(1)
for j in MINS:
    f = dists.feat(j); rows = {v: [] for v in VARS}; meta = []
    for fold in folds:
        train_all = order[rank[order] < rank[fold].min()]; train_pt = train_all[HAS_PT[train_all]]
        for g in fold:
            S = int(TP[g, j]); y = TP[g, L] + OT[g]
            cur = {"margin": MG[g, j], "pt": PT[g], "score_dev": f["score_dev"][g], "rec5": f["rec5"][g], "vol": f["vol"][g], "lc": f["lc"][g]}; meta.append((abs(MG[g, j]), y))
            for v, (use, hz) in VARS.items():
                if use == "P": fs, cw = pregame_normal(j, S, PT[g], train_pt)
                elif hz: fs, cw = house_curve(j, S, MG[g, j], PT[g], train_pt)
                else:
                    o, p, (fs, cw) = dists.curve(j, S, cur, use, train_all if v.startswith("A ") else train_pt)
                rows[v].append(score(fs, cw, y))
    n, out = summarize(rows, "B margin+pretotal", rng)
    mg = np.array([m[0] for m in meta]); cv = np.array([x[1] for x in rows["B margin+pretotal"]]); wd = np.array([x[3] for x in rows["B margin+pretotal"]]); bk = {}
    for lab, lo, hi in (("0-4", 0, 5), ("5-11", 5, 12), ("12+", 12, 999)):
        s = (mg >= lo) & (mg < hi); bk[lab] = {"n": int(s.sum()), "cov68": float(cv[s].mean()) if s.any() else None, "w68": float(wd[s].mean()) if s.any() else None}
    # holdout, scored once
    hrows = {v: [] for v in HVARS}; f = dists.feat(j)
    for g in hold:
        S = int(TP[g, j]); y = TP[g, L] + OT[g]; cur = {"margin": MG[g, j]}
        for v, (use, hz) in HVARS.items():
            if use == "S": fs, cw = straight_normal(j, S, train_hold)
            elif hz: fs, cw = house_curve(j, S, MG[g, j], None, train_hold)
            else: o, p, (fs, cw) = dists.curve(j, S, cur, use, train_hold)
            hrows[v].append(score(fs, cw, y))
    hn, hout = summarize(hrows, "S straight-line pace normal (baseline)", rng)
    res[f"minute_{j}"] = {"n_test_games": n, "variants": out, "baseline_by_margin": bk, "holdout": {"n_games": hn, "variants": hout}}
res["design"] = {"length_min": L, "train": "DEV: strictly earlier games only (expanding window, 5 chronological folds over the last 60% of 2025-26 games that have a closing total)", "dev_games": int(len(test)),
                 "holdout": "2026-27 regular season through 2026-11-11, sealed: scored once, only no-total variants (no closing totals exist for those games), baseline = straight-line pace normal",
                 "scoring": "CRPS of the weighted empirical final-total distribution (lower is better); 68%/90% interval coverage; paired game-bootstrap CI for CRPS difference vs baseline",
                 "scope": "NBA regular season 2024-25 .. 2026-27, built from liveData play-by-play; closing total (ESPN pickcenter) for 2025-26 only",
                 "market": "no historical in-play market prices: only the pregame-line anchor (variant P) is a market baseline; in-play market-implied calibration is NOT assessed",
                 "unavailable_features": ["team tempo / efficiency priors per historical game", "lineups, injuries and rest", "possession-level state, foul / bonus state and free-throw trips (history keeps score paths only)"]}
(HERE / "hist" / "validation.json").write_text(json.dumps(res, indent=1))
for k, v in res.items():
    if not k.startswith("minute"): continue
    print(k, v["n_test_games"])
    for n_, x in v["variants"].items(): print(f"  {n_:40} crps {x['crps']:.3f}  d {x['d_crps_vs_baseline']:+.3f} [{x['d_ci95'][0]:+.3f},{x['d_ci95'][1]:+.3f}]  cov68 {x['cov68']:.2f} cov90 {x['cov90']:.2f} w68 {x['w68']:.1f}")
    print("  holdout", v["holdout"]["n_games"])
    for n_, x in v["holdout"]["variants"].items(): print(f"  {n_:40} crps {x['crps']:.3f}  d {x['d_crps_vs_baseline']:+.3f} [{x['d_ci95'][0]:+.3f},{x['d_ci95'][1]:+.3f}]  cov68 {x['cov68']:.2f} cov90 {x['cov90']:.2f}")
