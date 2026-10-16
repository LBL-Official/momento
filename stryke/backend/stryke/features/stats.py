"""Shared estimators for the feature engine (numpy only): gamma–Poisson and beta-binomial shrinkage, Dirichlet
smoothing, Jensen–Shannon divergence, game-clustered bootstrap, exponential-decay exposure integrals, effective
sample size, penalized B-spline regression, Bayesian online change-point detection, Benjamini–Hochberg."""
from __future__ import annotations

import math

import numpy as np

LN2 = math.log(2.0)


# ------------------------------------------------------------------ shrinkage
def gamma_poisson(events: float, exposure: float, prior_rate: float, prior_exposure: float, level: float = 0.90) -> dict:
    """Posterior for a rate with a Gamma(prior_rate·k, k) prior (k = prior_exposure in exposure units)."""
    a = events + prior_rate * prior_exposure
    b = exposure + prior_exposure
    post = a / b if b > 0 else prior_rate
    sd = math.sqrt(a) / b if b > 0 else float("nan")
    raw = events / exposure if exposure > 0 else None
    lo, hi = _gamma_interval(a, b, level)
    return {"raw": raw, "events": float(events), "exposure": float(exposure), "prior": prior_rate, "prior_exposure": prior_exposure,
            "weight": exposure / b if b > 0 else 0.0, "posterior": post, "sd": sd, "lo": lo, "hi": hi}


def _gamma_interval(a: float, b: float, level: float) -> tuple[float, float]:
    if a <= 0 or b <= 0:
        return (float("nan"), float("nan"))
    # Wilson–Hilferty normal approximation to the gamma quantiles
    z = _z(level)
    m = a / b
    cv = 1 / math.sqrt(a)
    lo = m * max(0.0, 1 - cv * cv / 9 - z * cv / 3) ** 3
    hi = m * (1 - cv * cv / 9 + z * cv / 3) ** 3
    return (lo, hi)


def _z(level: float) -> float:
    return {0.80: 1.2816, 0.90: 1.6449, 0.95: 1.96, 0.99: 2.5758}.get(round(level, 2), 1.6449)


def prior_exposure_from_population(events: np.ndarray, exposure: np.ndarray, min_exposure: float = 1.0) -> float:
    """Method-of-moments gamma prior strength (in exposure units) from a population of (events, exposure) pairs:
    between-subject variance of rates in excess of Poisson noise. Returns a large k when rates are homogeneous."""
    m = exposure >= min_exposure
    if m.sum() < 5:
        return 50.0
    r = events[m] / exposure[m]
    mean = float(np.average(r, weights=exposure[m]))
    var = float(np.average((r - mean) ** 2, weights=exposure[m]))
    noise = float(np.average(mean / exposure[m], weights=exposure[m]))
    excess = max(var - noise, 1e-9)
    return float(min(max(mean / excess, 1.0), 5000.0))


def beta_binomial(k: float, n: float, m: float, kappa: float, level: float = 0.90) -> dict:
    from ..metrics.shrink import shrink
    out = shrink(k, n, m, kappa, level)
    out["sd"] = math.sqrt(out["posterior"] * (1 - out["posterior"]) / (n + kappa)) if out.get("posterior") is not None and (n + kappa) > 0 else None
    return out


def dirichlet(counts: dict[str, float], alpha: float = 0.5, categories: list[str] | None = None) -> dict[str, float]:
    cats = categories or sorted(counts)
    n = sum(counts.get(c, 0.0) for c in cats)
    k = len(cats)
    return {c: (counts.get(c, 0.0) + alpha) / (n + alpha * k) for c in cats} if k else {}


# ------------------------------------------------------------------ divergences / entropy
def jsd(p: dict[str, float], q: dict[str, float]) -> float:
    cats = sorted(set(p) | set(q))
    P = np.array([max(p.get(c, 0.0), 1e-12) for c in cats]); Q = np.array([max(q.get(c, 0.0), 1e-12) for c in cats])
    P, Q = P / P.sum(), Q / Q.sum()
    M = 0.5 * (P + Q)
    return float(0.5 * np.sum(P * np.log(P / M)) + 0.5 * np.sum(Q * np.log(Q / M)))


def entropy_norm(shares: list[float]) -> float | None:
    p = np.array([s for s in shares if s > 0], float)
    if p.size == 0:
        return None
    p = p / p.sum()
    k = len(shares)
    return float(-(p * np.log(p)).sum() / math.log(k)) if k > 1 else 0.0


# ------------------------------------------------------------------ bootstrap
def cluster_bootstrap(rows: list[dict], key: str, stat, n_boot: int = 300, seed: int = 0, level: float = 0.90) -> dict:
    """Resample clusters (games) with replacement; stat(rows) -> float. Returns point, lo, hi, se, n_clusters."""
    rng = np.random.default_rng(seed)
    clusters: dict = {}
    for r in rows:
        clusters.setdefault(r[key], []).append(r)
    keys = list(clusters)
    point = stat(rows)
    if len(keys) < 3 or point is None:
        return {"point": point, "lo": None, "hi": None, "se": None, "n_clusters": len(keys)}
    vals = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(keys), len(keys))
        sample = [r for i in pick for r in clusters[keys[i]]]
        v = stat(sample)
        if v is not None and not (isinstance(v, float) and math.isnan(v)):
            vals.append(v)
    if len(vals) < 10:
        return {"point": point, "lo": None, "hi": None, "se": None, "n_clusters": len(keys)}
    a = (1 - level) / 2
    return {"point": point, "lo": float(np.quantile(vals, a)), "hi": float(np.quantile(vals, 1 - a)), "se": float(np.std(vals)), "n_clusters": len(keys)}


# ------------------------------------------------------------------ exponential decay
def decay_weight(dt_s: float, half_life_s: float) -> float:
    return 2.0 ** (-max(dt_s, 0.0) / half_life_s) if half_life_s > 0 else 1.0


def decayed_exposure(intervals: list[tuple[float, float]], t: float, half_life_s: float) -> float:
    """∫ 2^{-(t-u)/h} du over eligible intervals [a, b) with b <= t (seconds)."""
    if half_life_s <= 0:
        return sum(max(0.0, min(b, t) - a) for a, b in intervals if a < t)
    lam = LN2 / half_life_s
    tot = 0.0
    for a, b in intervals:
        b = min(b, t)
        if b <= a:
            continue
        tot += (math.exp(-lam * (t - b)) - math.exp(-lam * (t - a))) / lam
    return tot


def ess(weights: np.ndarray) -> float:
    w = np.asarray(weights, float)
    s = w.sum()
    return float(s * s / (w * w).sum()) if w.size and (w * w).sum() > 0 else 0.0


# ------------------------------------------------------------------ penalized B-spline (P-spline) regression
def bspline_basis(x: np.ndarray, knots: np.ndarray, degree: int = 3) -> np.ndarray:
    n = len(knots) - degree - 1
    B = np.zeros((len(x), n))
    for i in range(n):
        B[:, i] = _bspl(x, knots, i, degree)
    return B


def _bspl(x, t, i, k):
    if k == 0:
        return ((x >= t[i]) & (x < t[i + 1])).astype(float) if i < len(t) - 2 else ((x >= t[i]) & (x <= t[i + 1])).astype(float)
    d1 = t[i + k] - t[i]; d2 = t[i + k + 1] - t[i + 1]
    a = (x - t[i]) / d1 * _bspl(x, t, i, k - 1) if d1 > 0 else 0.0
    b = (t[i + k + 1] - x) / d2 * _bspl(x, t, i + 1, k - 1) if d2 > 0 else 0.0
    return a + b


def pspline_fit(x: np.ndarray, y: np.ndarray, w: np.ndarray | None = None, n_knots: int = 8, lam: float = 5.0, xmin: float | None = None, xmax: float | None = None, prior_coef: np.ndarray | None = None, prior_lam: float = 0.0):
    """Weighted P-spline with a second-difference penalty; optional ridge toward prior coefficients (hierarchical
    shrinkage toward a league curve). Returns (coef, knots)."""
    xmin = float(np.min(x)) if xmin is None else xmin
    xmax = float(np.max(x)) if xmax is None else xmax
    if xmax <= xmin:
        xmax = xmin + 1e-3
    inner = np.linspace(xmin, xmax, n_knots)
    step = inner[1] - inner[0]
    knots = np.concatenate([inner[0] - step * np.arange(3, 0, -1), inner, inner[-1] + step * np.arange(1, 4)])
    B = bspline_basis(np.clip(x, xmin, xmax), knots)
    k = B.shape[1]
    D = np.diff(np.eye(k), n=2, axis=0)
    W = np.ones_like(y) if w is None else w
    A = B.T @ (B * W[:, None]) + lam * D.T @ D + prior_lam * np.eye(k)
    rhs = B.T @ (W * y) + (prior_lam * prior_coef if prior_coef is not None else 0.0)
    coef = np.linalg.solve(A + 1e-8 * np.eye(k), rhs)
    return coef, knots


def pspline_eval(coef: np.ndarray, knots: np.ndarray, xg: np.ndarray, deriv: bool = False) -> np.ndarray:
    xmin, xmax = knots[3], knots[-4]
    xc = np.clip(xg, xmin, xmax)
    B = bspline_basis(xc, knots)
    if not deriv:
        return B @ coef
    h = 1e-3 * (xmax - xmin)
    return (bspline_basis(np.clip(xc + h, xmin, xmax), knots) @ coef - bspline_basis(np.clip(xc - h, xmin, xmax), knots) @ coef) / (2 * h)


# ------------------------------------------------------------------ Bayesian online change-point detection (gamma–Poisson)
def bocpd_poisson(counts: np.ndarray, exposures: np.ndarray, hazard: float = 1 / 12.0, a0: float = 1.0, b0: float = 1.0, short: int = 3) -> dict:
    """Adams & MacKay BOCPD with a Gamma(a0, b0) rate prior and Poisson(rate·exposure) likelihood per bin.
    P(r_t = 0) equals the hazard by construction, so the reported change signal is the posterior mass on short run
    lengths (r_t <= `short`) a few bins after a break, plus the MAP run length and the posterior-mean rate."""
    T = len(counts)
    R = np.zeros((T + 1, T + 1)); R[0, 0] = 1.0
    a = np.array([a0]); b = np.array([b0])
    p_short = np.zeros(T); map_run = np.zeros(T, int); expected_rate = np.zeros(T)
    for t in range(T):
        x, e = float(counts[t]), float(exposures[t])
        if e > 0:
            pred = np.exp(_lgamma(x + a) - _lgamma(a) - _lgamma(x + 1) + a * np.log(b / (b + e)) + x * np.log(e / (b + e)))
        else:
            pred = np.ones_like(a)
        growth = R[t, :t + 1] * pred * (1 - hazard)
        change = (R[t, :t + 1] * pred * hazard).sum()
        R[t + 1, 1:t + 2] = growth; R[t + 1, 0] = change
        s = R[t + 1].sum()
        if s > 0:
            R[t + 1] /= s
        a = np.concatenate([[a0], a + x]); b = np.concatenate([[b0], b + e])
        post = R[t + 1, :t + 2]
        p_short[t] = post[1:short + 1].sum()        # run lengths 1..short: a break within the last `short` bins
        map_run[t] = int(np.argmax(post))
        expected_rate[t] = float(np.sum(post * (a / b)))
    return {"p_recent_change": p_short.tolist(), "map_run_length": map_run.tolist(), "expected_rate": expected_rate.tolist(), "hazard": hazard, "short": short}


def _lgamma(v):
    return np.vectorize(math.lgamma)(np.asarray(v, float))


def binary_segmentation_binomial(k: np.ndarray, n: np.ndarray, min_seg: int = 3, bic_penalty: float | None = None) -> list[dict]:
    """Single/multi change-point search on per-game binomial shares (k successes of n) by maximizing the
    log-likelihood gain with a BIC penalty (ln N per extra parameter). Returns the accepted change points."""
    N = len(k)
    if N < 2 * min_seg:
        return []
    # default penalty 2·ln N (stricter than BIC): validation on 2025-26 showed plain BIC flagged changes that did not
    # predict the next five games and fired on 46% of shuffled (change-free) series
    pen = bic_penalty if bic_penalty is not None else 2.0 * math.log(max(N, 2))

    def ll(ks, ns):
        K, Nn = ks.sum(), ns.sum()
        if Nn == 0:
            return 0.0
        p = min(max(K / Nn, 1e-9), 1 - 1e-9)
        return float(K * math.log(p) + (Nn - K) * math.log(1 - p))

    out = []

    def rec(lo, hi, depth):
        if hi - lo < 2 * min_seg or depth > 3:
            return
        base = ll(k[lo:hi], n[lo:hi])
        best, bi = -1e18, None
        for i in range(lo + min_seg, hi - min_seg + 1):
            g = ll(k[lo:i], n[lo:i]) + ll(k[i:hi], n[i:hi]) - base
            if g > best:
                best, bi = g, i
        if bi is not None and 2 * best > pen:
            p1 = k[lo:bi].sum() / max(n[lo:bi].sum(), 1); p2 = k[bi:hi].sum() / max(n[bi:hi].sum(), 1)
            out.append({"index": int(bi), "gain_ll": float(best), "before": float(p1), "after": float(p2), "n_before": int(n[lo:bi].sum()), "n_after": int(n[bi:hi].sum())})
            rec(lo, bi, depth + 1); rec(bi, hi, depth + 1)

    rec(0, N, 0)
    return sorted(out, key=lambda c: c["index"])


# ------------------------------------------------------------------ multiple testing
def benjamini_hochberg(pvals: list[float], q: float = 0.10) -> list[bool]:
    m = len(pvals)
    if m == 0:
        return []
    order = sorted(range(m), key=lambda i: pvals[i])
    thresh = [q * (r + 1) / m for r in range(m)]
    passed = [False] * m
    kmax = -1
    for r, i in enumerate(order):
        if pvals[i] <= thresh[r]:
            kmax = r
    for r, i in enumerate(order):
        passed[i] = r <= kmax
    return passed


def normal_two_sided_p(z: float) -> float:
    return float(math.erfc(abs(z) / math.sqrt(2)))


def shrink_mean(x_sum: float | None, n: float | None, m: float | None, kappa: float) -> dict:
    from ..metrics.shrink import shrink_mean as _sm
    return _sm(x_sum, n, m, kappa)
