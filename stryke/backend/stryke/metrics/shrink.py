"""Empirical-Bayes shrinkage for binomial rates (beta-binomial partial pooling).

For a rate observed as k successes in n trials with a league (or position) baseline m:
    posterior mean = (k + kappa * m) / (n + kappa)
    weight on data = n / (n + kappa)
kappa (prior strength, in trials) is estimated from the population by the method of moments: the between-player
variance of observed rates beyond binomial noise. kappa -> infinity means no real between-player spread.
The 90% credible interval is from the Beta(k + kappa m, n - k + kappa (1 - m)) posterior.

Every call returns the observed value, the prior, the weight and the posterior, so the UI can show all four.
"""
from __future__ import annotations

import math

import numpy as np


def estimate_kappa(k: np.ndarray, n: np.ndarray, min_n: int = 5) -> float:
    """Method-of-moments prior strength from many (k, n) pairs. Returns a value in [20, 5000]."""
    k, n = np.asarray(k, float), np.asarray(n, float)
    m = n >= min_n
    if m.sum() < 5:
        return 500.0
    k, n = k[m], n[m]
    p = k / n
    w = n / n.sum()
    mu = float((w * p).sum())
    var_obs = float((w * (p - mu) ** 2).sum())
    noise = float((w * mu * (1 - mu) / n).sum())
    tau2 = var_obs - noise
    if tau2 <= 1e-9 or mu <= 0 or mu >= 1:
        return 5000.0
    kappa = mu * (1 - mu) / tau2 - 1
    return float(min(5000.0, max(20.0, kappa)))


def _betacf(a: float, b: float, x: float) -> float:
    MAXIT, EPS, FPMIN = 300, 3e-12, 1e-300
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1.0 - qab * x / qap
    d = 1.0 / (d if abs(d) > FPMIN else FPMIN)
    h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > FPMIN else FPMIN)
        c = 1.0 + aa / (c if abs(c) > FPMIN else FPMIN)
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        d = 1.0 / (d if abs(d) > FPMIN else FPMIN)
        c = 1.0 + aa / (c if abs(c) > FPMIN else FPMIN)
        de = d * c
        h *= de
        if abs(de - 1.0) < EPS:
            break
    return h


def beta_cdf(x: float, a: float, b: float) -> float:
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbeta = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
    bt = math.exp(lbeta + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1 - x) / b


def beta_ppf(q: float, a: float, b: float) -> float:
    lo, hi = 0.0, 1.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if beta_cdf(mid, a, b) < q:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def shrink(k, n, m: float | None, kappa: float, level: float = 0.90) -> dict:
    """Observed, prior, weight and posterior for a binomial rate. k/n None -> everything None except prior."""
    out = {"observed": None, "n": int(n or 0), "prior": m, "kappa": round(kappa, 1), "weight": None, "posterior": None,
           "lo": None, "hi": None}
    if m is None:
        return out
    if n is None or n <= 0:
        a, b = kappa * m, kappa * (1 - m)
        out.update(weight=0.0, posterior=m, lo=beta_ppf((1 - level) / 2, a, b), hi=beta_ppf(1 - (1 - level) / 2, a, b))
        return out
    k, n = float(k), float(n)
    a, b = k + kappa * m, (n - k) + kappa * (1 - m)
    out.update(observed=k / n, weight=n / (n + kappa), posterior=a / (a + b),
               lo=beta_ppf((1 - level) / 2, a, b), hi=beta_ppf(1 - (1 - level) / 2, a, b))
    return out


def shrink_mean(x_sum: float | None, n: float | None, m: float | None, kappa: float) -> dict:
    """Normal-normal shrinkage for a mean (e.g. points per possession): same shape as shrink()."""
    out = {"observed": None, "n": float(n or 0), "prior": m, "kappa": round(kappa, 1), "weight": None, "posterior": None}
    if m is None:
        return out
    if not n:
        out.update(weight=0.0, posterior=m)
        return out
    obs = x_sum / n
    w = n / (n + kappa)
    out.update(observed=obs, weight=w, posterior=w * obs + (1 - w) * m)
    return out
