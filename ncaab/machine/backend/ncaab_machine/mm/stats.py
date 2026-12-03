"""Scoring and paired comparison: proper scores, paired game bootstrap, Holm multiplicity (the NBA V1 comparison rule, transposed)."""
from __future__ import annotations

import math

import numpy as np

EPS = 1e-6
SPLIT = {"dev_last": "2026-11-17", "eval_first": "2026-11-18", "eval_last": "2026-11-30",
         "rule": "DEV (<= 2026-11-17) chooses every hyper-parameter and constant; EVAL is only ever scored walk-forward (same split as the M1 model half)"}
BOOT_REPS = 2000
BOOT_SEED = 20261203


def clip(p):
    return np.clip(np.asarray(p, float), EPS, 1 - EPS)


def logloss_each(p, y):
    p = clip(p); y = np.asarray(y, float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def brier_each(p, y):
    return (np.asarray(p, float) - np.asarray(y, float)) ** 2


def logit(p):
    p = clip(p); return np.log(p / (1 - p))


def sigmoid(z):
    z = np.asarray(z, float); return 1 / (1 + np.exp(-z))


def ndtr(x):
    from scipy.special import ndtr as f
    return f(x)


def crps_norm(mu, sd, y):
    from scipy.stats import norm
    z = (np.asarray(y, float) - mu) / sd
    return sd * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / math.sqrt(math.pi))


def platt_fit(p, y, c=1e6):
    from sklearn.linear_model import LogisticRegression
    z = logit(p).reshape(-1, 1)
    lr = LogisticRegression(C=c, max_iter=2000).fit(z, np.asarray(y).astype(int))
    return float(lr.coef_[0, 0]), float(lr.intercept_[0])


def calibration_slope(p, y):
    try:
        a, b = platt_fit(p, y)
        return {"slope": a, "intercept": b}
    except Exception:  # noqa: BLE001
        return {"slope": None, "intercept": None}


def ece(p, y, bins=10):
    p = np.asarray(p, float); y = np.asarray(y, float)
    b = np.minimum((p * bins).astype(int), bins - 1); e = 0.0
    for k in range(bins):
        m = b == k
        if m.any():
            e += m.mean() * abs(p[m].mean() - y[m].mean())
    return float(e)


def summarize(p, y):
    p = np.asarray(p, float); y = np.asarray(y, float)
    return {"n": int(len(y)), "log_loss": float(logloss_each(p, y).mean()), "brier": float(brier_each(p, y).mean()),
            "accuracy": float(np.mean((p > 0.5) == (y > 0.5))), "ece10": ece(p, y), "mean_p": float(p.mean()), "obs_rate": float(y.mean()),
            **calibration_slope(p, y)}


def paired_boot(loss_a, loss_b, reps=BOOT_REPS, seed=BOOT_SEED):
    """mean(loss_a - loss_b) with a percentile 95% interval; games resampled with replacement. NEGATIVE = A better."""
    d = np.asarray(loss_a, float) - np.asarray(loss_b, float)
    n = len(d)
    rng = np.random.RandomState(seed)
    idx = rng.randint(0, n, (reps, n))
    means = d[idx].mean(1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    # two-sided bootstrap p (share of resampled means on the other side of zero, doubled)
    p = 2 * min((means >= 0).mean(), (means <= 0).mean())
    return {"mean_diff": float(d.mean()), "ci95": [float(lo), float(hi)], "p_boot": float(min(1.0, max(p, 1.0 / reps))), "n": int(n)}


def holm(pvals: dict[str, float], alpha=0.05) -> dict[str, dict]:
    """Holm-Bonferroni step-down over a named family. Returns adjusted p and a reject flag."""
    items = sorted(pvals.items(), key=lambda kv: kv[1])
    m = len(items); out = {}; running = 0.0; alive = True
    for i, (k, p) in enumerate(items):
        adj = min(1.0, (m - i) * p)
        running = max(running, adj)
        alive = alive and (p <= alpha / (m - i))
        out[k] = {"p_raw": p, "p_holm": running, "reject": bool(alive)}
    return out


def superiority_verdict(boot: dict, holm_reject: bool) -> str:
    """The V1 rule: a model beats a benchmark only if the paired 95% CI excludes 0 on the favourable side AND survives multiplicity control."""
    lo, hi = boot["ci95"]
    if hi < 0 and holm_reject:
        return "BETTER (CI < 0, survives Holm)"
    if lo > 0:
        return "WORSE (CI > 0)"
    if hi < 0:
        return "NOMINALLY_BETTER (CI < 0 but does not survive Holm)"
    return "NO_DIFFERENCE_DETECTED"
