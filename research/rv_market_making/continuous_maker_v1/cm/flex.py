"""Flexible (non-normal) cross-market fair value for team-total ladders.

Each ladder's survival curve is taken as quoted: mids -> monotone (pool-adjacent-violators) -> linear interpolation on
the probit scale, with probit-linear tails. No distributional family is imposed on any ladder.

Reference for a team total from the two tight ladders (total T, margin M = home - away), on the integer margin grid:
    P(H > h) = sum_m  pM(m) * S_T(2h - m - shift(m))        P(A > a) = sum_m  pM(m) * S_T(2a + m - shift(m))
    shift(m) = r * sT * (m - mM) / sM      (dependence of T on M;  r = (sH^2 - sA^2) / (sT sM) from the ladder widths)
so skew and tail shape of the total and margin ladders carry through to the team-total reference.

The team-total ladder is then compared with the reference by a location shift `delta` (points; > 0 = team total
priced HIGHER than the reference) and a scale `s` (the team-total ladders are known to be wider), fitted by weighted
least squares over the quoted strikes. Only `delta` is used as a signal: it is the part that total + margin identify.
For a contract with local slope f (cents per point), full convergence would move its YES mid by  -f * delta  cents.
"""
from __future__ import annotations

import numpy as np
from scipy.special import ndtr, ndtri

M_GRID = np.arange(-75, 76)


def pav(y):
    """Non-increasing least-squares fit."""
    v, c = [], []
    for x in map(float, y):
        v.append(x); c.append(1)
        while len(v) > 1 and v[-2] < v[-1]:
            n = c[-2] + c[-1]; x2 = (v[-2] * c[-2] + v[-1] * c[-1]) / n
            v[-2:] = [x2]; c[-2:] = [n]
    return np.repeat(v, c)


class Curve:
    """Survival curve P(X > k) through quoted points; probit-linear between strikes and in the tails."""

    def __init__(self, k, p):
        o = np.argsort(k)
        k = np.asarray(k, float)[o]; p = np.clip(pav(np.asarray(p, float)[o]), 0.003, 0.997)
        # collapse duplicate strikes (the winner pair sits at the same threshold)
        ku, inv = np.unique(k, return_inverse=True)
        pu = np.bincount(inv, weights=p) / np.bincount(inv)
        self.k = ku; self.z = ndtri(pav(pu))
        n = len(ku)
        self.ok = n >= 3 and (ku[-1] - ku[0]) >= 4
        if self.ok:
            j = min(3, n - 1)
            self.sl_lo = min((self.z[j] - self.z[0]) / (ku[j] - ku[0]), -1 / 40)
            self.sl_hi = min((self.z[-1] - self.z[-1 - j]) / (ku[-1] - ku[-1 - j]), -1 / 40)

    def __call__(self, x):
        x = np.asarray(x, float)
        z = np.interp(x, self.k, self.z)
        z = np.where(x < self.k[0], self.z[0] + self.sl_lo * (x - self.k[0]), z)
        z = np.where(x > self.k[-1], self.z[-1] + self.sl_hi * (x - self.k[-1]), z)
        return ndtr(z)

    def median(self):
        xs = np.linspace(self.k[0] - 30, self.k[-1] + 30, 1201)
        s = self(xs)
        i = int(np.searchsorted(-s, -0.5))
        i = min(max(i, 1), len(xs) - 1)
        x0, x1, s0, s1 = xs[i - 1], xs[i], s[i - 1], s[i]
        return float(x0 + (s0 - 0.5) / (s0 - s1) * (x1 - x0)) if s0 != s1 else float(x0)

    def slope_c(self, x, h=1.0):
        """-dS/dk in cents per point (local density x 100)."""
        return 100.0 * (self(np.asarray(x) - h) - self(np.asarray(x) + h)) / (2 * h)


def reference(cT: Curve, cM: Curve, team: str, r: float, sT: float, sM: float, mM: float, ks):
    """Reference survival of home ('H') or away ('A') points at thresholds ks."""
    pm = cM(M_GRID - 0.5) - cM(M_GRID + 0.5)
    pm = np.clip(pm, 0, None); pm[M_GRID == 0] = 0.0
    tot = pm.sum()
    if tot <= 0:
        return None
    pm = pm / tot
    shift = r * sT * (M_GRID - mM) / max(sM, 1e-6)
    sign = -1.0 if team == "H" else 1.0
    ks = np.asarray(ks, float)
    x = 2 * ks[:, None] + sign * M_GRID[None, :] - shift[None, :]
    return (cT(x) * pm[None, :]).sum(1)


DELTAS = np.linspace(-6, 6, 97)
SCALES = np.array([0.8, 0.85, 0.9, 0.95, 1.0, 1.05, 1.1, 1.15, 1.2, 1.3, 1.4, 1.5])


def fit_shift_scale(k, p, w, ref_x, ref_s):
    """delta, s minimising sum w (p - S_ref(mu + (k - delta - mu)/s))^2 ; ref_x ascending grid, ref_s survival on it."""
    i = int(np.searchsorted(-ref_s, -0.5)); i = min(max(i, 1), len(ref_x) - 1)
    mu = ref_x[i - 1] + (ref_s[i - 1] - 0.5) / max(ref_s[i - 1] - ref_s[i], 1e-9) * (ref_x[i] - ref_x[i - 1])
    arg = mu + (k[None, None, :] - DELTAS[:, None, None] - mu) / SCALES[None, :, None]
    pred = np.interp(arg.ravel(), ref_x, ref_s).reshape(arg.shape)
    sse = ((pred - p[None, None, :]) ** 2 * w[None, None, :]).sum(2)
    a, b = np.unravel_index(int(np.argmin(sse)), sse.shape)
    # parabolic refinement of delta
    d = DELTAS[a]
    if 0 < a < len(DELTAS) - 1:
        y0, y1, y2 = sse[a - 1, b], sse[a, b], sse[a + 1, b]
        den = y0 - 2 * y1 + y2
        if den > 1e-12:
            d += 0.5 * (y0 - y2) / den * (DELTAS[1] - DELTAS[0])
    return float(d), float(SCALES[b]), float(np.sqrt(sse[a, b] / max(w.sum(), 1e-9))), float(mu)
