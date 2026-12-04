"""Chronological calibration checks on FINISHED games (PIT: the forecast was made before the game; only the outcome is joined afterwards).
Reusable on the walk-forward predictions (tools/v1/mm_calibration.py) and on the supervisor's stored forecasts (mode db)."""
from __future__ import annotations

import numpy as np

from . import stats as S


def wilson_upper(k: int, n: int, z: float = 1.96) -> float:
    if n == 0:
        return 1.0
    p = k / n
    return float((p + z * z / (2 * n) + z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n))


def citl(p, y):
    """Calibration-in-the-large: intercept with the slope fixed at 1 (0 = calibrated, + = under-confident toward home)."""
    from scipy.optimize import minimize_scalar
    z = S.logit(p); y = np.asarray(y, float)
    return float(minimize_scalar(lambda a: float(np.mean(np.logaddexp(0, -(2 * y - 1) * (a + z)))), bounds=(-5, 5), method="bounded").x)


def reliability(p, y, edges=(0, .05, .2, .4, .6, .8, .95, .99, 1.0001)):
    p = np.asarray(p, float); y = np.asarray(y, float); rows = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (p >= lo) & (p < hi)
        if m.sum():
            rows.append({"bin": f"[{lo:.2f},{min(hi, 1):.2f})", "n": int(m.sum()), "mean_p": float(p[m].mean()), "obs": float(y[m].mean())})
    return rows


def block_report(p, y, boot=1000, seed=7):
    p = np.asarray(p, float); y = np.asarray(y, float); n = len(y)
    rng = np.random.RandomState(seed)
    sl = []
    for _ in range(boot):
        i = rng.randint(0, n, n)
        if len(set(y[i])) < 2:
            continue
        try:
            sl.append(S.platt_fit(p[i], y[i])[0])
        except Exception:  # noqa: BLE001
            pass
    cs = S.calibration_slope(p, y)
    top = p >= 0.95
    return {"n": n, "log_loss": float(S.logloss_each(p, y).mean()), "brier": float(S.brier_each(p, y).mean()), "ece10": S.ece(p, y), "mean_p": float(p.mean()), "obs": float(y.mean()),
            "slope": cs["slope"], "slope_ci95": [float(np.percentile(sl, 2.5)), float(np.percentile(sl, 97.5))] if sl else None, "citl": citl(p, y),
            "reliability": reliability(p, y),
            "top_bin": {"n_p_ge_0.95": int(top.sum()), "wins": int(y[top].sum()), "upset_rate_upper95": wilson_upper(int(top.sum() - y[top].sum()), int(top.sum())),
                        "min_resolvable_prob_note": "an observed 0 upsets in n games only bounds the upset rate by ~3/n; probabilities above 1-3/n are not supported by the sample"},
            "share_p_gt_0.99": float(np.mean((p > 0.99) | (p < 0.01)))}


def chronological(p, y, dates, n_blocks=2):
    """Report on the whole set and on n chronological blocks (equal numbers of ET dates)."""
    p = np.asarray(p, float); y = np.asarray(y, float); dates = np.asarray(dates)
    ud = sorted(set(dates)); chunks = np.array_split(np.array(ud), n_blocks)
    out = {"all": block_report(p, y)}
    for i, c in enumerate(chunks):
        m = np.isin(dates, c)
        if m.sum() >= 30:
            out[f"block{i+1}_{c[0]}..{c[-1]}"] = block_report(p[m], y[m])
    return out


def margin_pit(actual, mean, sd):
    z = (np.asarray(actual, float) - np.asarray(mean, float)) / np.asarray(sd, float)
    u = S.ndtr(z)
    hist = np.histogram(u, bins=10, range=(0, 1))[0]
    return {"pit_decile_counts": hist.tolist(), "expected_per_bin": len(u) / 10, "cov50": float(np.mean(abs(u - .5) <= .25)), "cov90": float(np.mean(abs(u - .5) <= .45)),
            "z_mean": float(z.mean()), "z_sd": float(z.std())}
