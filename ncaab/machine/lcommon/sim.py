"""Vectorised renewal simulation of the remaining game on ONE shared possession clock.

Possessions alternate (home / away) and are spaced by Gamma(k_gap, 1 / (2 pi)) gaps (k_gap = the DEV fit of the gap between consecutive closed
possessions); the first possession belongs to the side holding the ball (random when unknown). Each possession's points come from the DEV league
shape tilted to the owning offence's posterior points per possession. A shared clock keeps the total possession count nearly fixed by the clock,
as in real play (independent per-team clocks overstate the margin variance; the first draft of L2 did, see docs). Overtimes: same machinery, 300 s,
repeated while tied, a coin after three. Used by L2, L6-style callers and L7.
"""
from __future__ import annotations
import numpy as np
from .pointsdist import tilt


def _play(rng, R, ppp_h, ppp_a, pi, k_gap, p0, first):
    """(home_points, away_points) over R seconds for S sims. first: array of +1 (home ball), -1 (away), 0 (random)."""
    S = len(ppp_h)
    if R <= 0:
        z = np.zeros(S, int)
        return z, z.copy()
    M = int(np.ceil(R * 2.0 * pi.max() * 1.6)) + 10
    gaps = rng.gamma(k_gap, (1.0 / (2.0 * pi))[:, None] / k_gap, size=(S, M))
    gaps[:, 0] *= rng.random(S)                         # the possession in progress: residual of an interrupted renewal
    t = np.cumsum(gaps, axis=1)
    live = t <= R
    f = np.where(first == 0, np.where(rng.random(S) < 0.5, 1, -1), first)
    home_poss = ((np.arange(M)[None, :] % 2 == 0) == (f[:, None] > 0))
    u = rng.random((S, M))
    cdf_h = np.cumsum(tilt(p0, ppp_h), axis=-1)
    cdf_a = np.cumsum(tilt(p0, ppp_a), axis=-1)
    ph = (u[:, :, None] > cdf_h[:, None, :]).sum(-1)
    pa = (u[:, :, None] > cdf_a[:, None, :]).sum(-1)
    return (ph * (live & home_poss)).sum(1), (pa * (live & ~home_poss)).sum(1)


def simulate_remaining(rng, st_home: int, st_away: int, R: float, ppp_h, ppp_a, pi, k_gap, p0, *, possession: int = 0):
    """Final scores (H, A) and overtime counts over S sims. ppp_h/ppp_a/pi are per-sim arrays (latent draws); R = seconds left in the
    current period (regulation seconds in a half, the overtime clock in an overtime)."""
    S = len(ppp_h)
    h, a = _play(rng, R, ppp_h, ppp_a, pi, k_gap, p0, np.full(S, possession, int))
    H, A = st_home + h, st_away + a
    n_ot = np.zeros(S, int)
    for _rep in range(3):
        tie = H == A
        if not tie.any():
            break
        idx = np.nonzero(tie)[0]
        oh, oa = _play(rng, 300.0, ppp_h[idx], ppp_a[idx], pi[idx], k_gap, p0, np.zeros(len(idx), int))
        H[idx] += oh
        A[idx] += oa
        n_ot[idx] += 1
    tie = H == A
    if tie.any():                                       # coin after three further overtimes
        flip = rng.random(tie.sum()) < 0.5
        H[tie] += flip
        A[tie] += ~flip
    return H, A, n_ot
