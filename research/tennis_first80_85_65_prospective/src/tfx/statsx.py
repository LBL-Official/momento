"""Exact binomial statistics, pure stdlib (the ROLLER venv ships no scipy)."""
from __future__ import annotations

import math
import random
from typing import Sequence


def _log_pmf(n: int, k: int, p: float) -> float:
    if p <= 0.0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1.0:
        return 0.0 if k == n else -math.inf
    return (math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
            + k * math.log(p) + (n - k) * math.log1p(-p))


def binom_sf(k: int, n: int, p: float) -> float:
    """P(X >= k), X ~ Bin(n, p)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    terms = [_log_pmf(n, i, p) for i in range(k, n + 1)]
    m = max(terms)
    if m == -math.inf:
        return 0.0
    return min(1.0, math.exp(m) * sum(math.exp(t - m) for t in terms))


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    terms = [_log_pmf(n, i, p) for i in range(0, k + 1)]
    m = max(terms)
    if m == -math.inf:
        return 0.0
    return min(1.0, math.exp(m) * sum(math.exp(t - m) for t in terms))


def binom_test_greater(k: int, n: int, p0: float) -> float:
    """Exact one-sided p-value for H0: p <= p0 vs H1: p > p0, i.e. P(X >= k | n, p0)."""
    if n <= 0:
        return float("nan")
    return binom_sf(k, n, p0)


def clopper_pearson(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    """Exact two-sided Clopper-Pearson interval."""
    if n <= 0:
        return (float("nan"), float("nan"))
    a = 1.0 - level
    lo, hi = 0.0, 1.0
    if k > 0:
        l, h = 0.0, 1.0
        for _ in range(80):
            mid = (l + h) / 2
            if binom_sf(k, n, mid) < a / 2:
                l = mid
            else:
                h = mid
        lo = (l + h) / 2
    if k < n:
        l, h = 0.0, 1.0
        for _ in range(80):
            mid = (l + h) / 2
            if binom_cdf(k, n, mid) < a / 2:
                h = mid
            else:
                l = mid
        hi = (l + h) / 2
    return lo, hi


def wilson(k: int, n: int, level: float = 0.95) -> tuple[float, float]:
    if n <= 0:
        return (float("nan"), float("nan"))
    z = {0.90: 1.6448536269514722, 0.95: 1.959963984540054}.get(level, 1.959963984540054)
    ph = k / n
    d = 1 + z * z / n
    c = ph + z * z / (2 * n)
    r = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n))
    return ((c - r) / d, (c + r) / d)


def ev_cents(p: float, win_c: float, loss_c: float) -> float:
    return p * win_c - (1.0 - p) * loss_c


def breakeven_p(win_c: float, loss_c: float) -> float:
    return loss_c / (loss_c + win_c)


def quantiles(values: Sequence[float], qs=(0.10, 0.25, 0.50, 0.75, 0.90)) -> dict:
    """Linear-interpolated quantiles; empty input -> {}."""
    xs = sorted(v for v in values if v is not None and not (isinstance(v, float) and math.isnan(v)))
    if not xs:
        return {}
    out = {}
    for q in qs:
        if len(xs) == 1:
            out[f"p{int(round(q * 100))}"] = xs[0]
            continue
        pos = q * (len(xs) - 1)
        lo, hi = int(math.floor(pos)), int(math.ceil(pos))
        out[f"p{int(round(q * 100))}"] = xs[lo] + (xs[hi] - xs[lo]) * (pos - lo)
    out["mean"] = sum(xs) / len(xs)
    out["n"] = len(xs)
    return out


def bootstrap_mean(values: Sequence[float], draws: int, seed: int, level: float = 0.95,
                   clusters: Sequence | None = None) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean. With ``clusters`` (e.g. a player id per value) whole clusters are
    resampled (cluster-robust); otherwise values (one per match) are resampled."""
    n = len(values)
    if n == 0:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    vals = list(values)
    means = []
    if clusters is None:
        for _ in range(draws):
            s = 0.0
            for _j in range(n):
                s += vals[rng.randrange(n)]
            means.append(s / n)
    else:
        groups: dict = {}
        for v, c in zip(vals, clusters):
            groups.setdefault(c, []).append(v)
        keys = list(groups)
        for _ in range(draws):
            tot, cnt = 0.0, 0
            for _j in range(len(keys)):
                g = groups[keys[rng.randrange(len(keys))]]
                tot += sum(g)
                cnt += len(g)
            means.append(tot / cnt)
    means.sort()
    a = (1 - level) / 2
    return (means[int(a * draws)], means[min(draws - 1, int((1 - a) * draws))])
