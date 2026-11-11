"""Exact settlement-arbitrage scanner (linear programming over atoms).

Instruments: for every contract with a usable book, BUY YES at `cy` and BUY NO at `cn` (dollars per contract,
fees included). Kalshi has no short selling: selling = buying the complement.

  unit LP  :  min  cy.x + cn.y   s.t.  P x + (1 - P) y >= 1 on every feasible atom,  x, y >= 0
     value v* = cheapest way to guarantee $1 at settlement. v* < 1  <=>  exact arbitrage.
     By LP duality v* >= 1 for all baskets  <=>  there is a probability measure q on the atoms with
     E_q[yes_i] <= cy_i and 1 - E_q[yes_i] <= cn_i for all i, i.e. ONE joint score distribution prices every
     contract inside its (fee-inclusive) bid/ask. The scanner and the joint-distribution fit are the same problem.
  size LP  :  max  z - cy.x - cn.y  s.t.  P x + (1 - P) y >= z, 0 <= x <= size_yes, 0 <= y <= size_no
     value = guaranteed dollars available at the displayed top-of-book size.
"""
from __future__ import annotations

import numpy as np
from scipy.optimize import linprog

from .common import fee


def taker_costs(specs, bid, ask, round_cent=False):
    """bid/ask in YES cents (arrays, NaN = unusable). Returns cost of buying YES / NO as a taker, $ incl. fee."""
    n = len(specs)
    cy = np.full(n, np.nan); cn = np.full(n, np.nan)
    for i, s in enumerate(specs):
        if np.isfinite(ask[i]) and 0 < ask[i] < 100:
            cy[i] = ask[i] / 100 + fee(s.series, 1, ask[i], maker=False, round_cent=round_cent)
        if np.isfinite(bid[i]) and 0 < bid[i] < 100:
            p = 100 - bid[i]
            cn[i] = p / 100 + fee(s.series, 1, p, maker=False, round_cent=round_cent)
    return cy, cn


def maker_costs(specs, bid, ask, improve=0.0):
    """Cost if a resting order joins the best bid of the side bought (YES: bid; NO: 100 - ask), maker fee incl."""
    n = len(specs)
    cy = np.full(n, np.nan); cn = np.full(n, np.nan)
    for i, s in enumerate(specs):
        if np.isfinite(bid[i]) and np.isfinite(ask[i]) and 0 < bid[i] < ask[i] < 100:
            cy[i] = bid[i] / 100 + fee(s.series, 1, bid[i], maker=True)
            cn[i] = (100 - ask[i]) / 100 + fee(s.series, 1, 100 - ask[i], maker=True)
    return cy, cn


def _dedupe_rows(Y):
    """Unique rows of a 0/1 matrix (bit-packed for speed)."""
    B = np.ascontiguousarray(Y).astype(np.uint8)
    pk = np.ascontiguousarray(np.packbits(B, axis=1))
    _, ix = np.unique(pk.view(np.dtype((np.void, pk.shape[1]))).ravel(), return_index=True)
    return B[np.sort(ix)]


def unit_lp(Pf, cy, cn, seed=None, return_rows=False):
    """Pf: feasible-atoms x n YES payoffs. Returns (v*, x, y) with NaN-cost instruments excluded.
    Solved exactly by row generation: a restricted set of atoms is solved, every atom is then checked, violated
    atoms are added and the programme re-solved until no atom is violated (so the result equals the full LP)."""
    n = Pf.shape[1]
    iy = np.flatnonzero(np.isfinite(cy)); in_ = np.flatnonzero(np.isfinite(cn))
    if len(iy) + len(in_) == 0:
        return (np.nan, None, None, None) if return_rows else (np.nan, None, None)
    Amat = np.hstack([Pf[:, iy], 1 - Pf[:, in_]])
    Amat = _dedupe_rows(Amat).astype(float)
    c = np.r_[cy[iy], cn[in_]]
    m = len(Amat)
    rows = np.zeros(m, bool)
    if seed is not None and len(seed) == m:
        rows |= seed
    if rows.sum() < 40:
        rows[np.linspace(0, m - 1, min(m, 60)).astype(int)] = True
    for _ in range(60):
        A = Amat[rows]
        r = linprog(c, A_ub=-A, b_ub=-np.ones(len(A)), bounds=(0, None), method="highs")
        if r.status != 0:
            return (np.nan, None, None, None) if return_rows else (np.nan, None, None)
        pay = Amat @ r.x
        bad = np.flatnonzero(pay < 1 - 1e-9)
        if len(bad) == 0:
            break
        rows[bad[np.argsort(pay[bad])[:40]]] = True
    else:
        r = linprog(c, A_ub=-Amat, b_ub=-np.ones(m), bounds=(0, None), method="highs")
    x = np.zeros(n); y = np.zeros(n)
    x[iy] = r.x[:len(iy)]; y[in_] = r.x[len(iy):]
    if return_rows:
        tight = rows & (Amat @ r.x < 1 + 1e-7)
        return float(r.fun), x, y, tight
    return float(r.fun), x, y


def size_lp(Pf, cy, cn, sy, sn):
    """Max guaranteed dollars at displayed size. Returns (profit, x, y, z)."""
    n = Pf.shape[1]
    iy = np.flatnonzero(np.isfinite(cy) & (sy > 0)); in_ = np.flatnonzero(np.isfinite(cn) & (sn > 0))
    if len(iy) + len(in_) == 0:
        return 0.0, None, None, 0.0
    Amat = np.hstack([Pf[:, iy], 1 - Pf[:, in_]]).astype(float)
    Amat = np.unique(Amat, axis=0)
    m = Amat.shape[1]
    c = np.r_[cy[iy], cn[in_], -1.0]
    A_ub = np.hstack([-Amat, np.ones((len(Amat), 1))])
    bounds = [(0, float(u)) for u in np.r_[sy[iy], sn[in_]]] + [(0, None)]
    r = linprog(c, A_ub=A_ub, b_ub=np.zeros(len(Amat)), bounds=bounds, method="highs")
    if r.status != 0:
        return 0.0, None, None, 0.0
    x = np.zeros(n); y = np.zeros(n)
    x[iy] = r.x[:len(iy)]; y[in_] = r.x[len(iy):m]
    return float(-r.fun), x, y, float(r.x[-1])


def describe(specs, x, y, tol=1e-6):
    legs = []
    for i, s in enumerate(specs):
        if x is not None and x[i] > tol:
            legs.append((s.ticker, "YES", round(float(x[i]), 4)))
        if y is not None and y[i] > tol:
            legs.append((s.ticker, "NO", round(float(y[i]), 4)))
    return legs


def classify(specs, x, y, tol=1e-6):
    """Coarse structural class of a basket."""
    idx = [i for i in range(len(specs)) if (x[i] > tol or y[i] > tol)]
    vars_ = sorted({specs[i].var for i in idx})
    fams = sorted({specs[i].family for i in idx})
    if len(idx) == 1:
        return "ONE_LEG_DETERMINED"
    if len(vars_) == 1:
        return "SAME_VARIABLE_" + vars_[0] + ("_WINNER_SPREAD" if "WINNER" in fams and len(fams) > 1 else "")
    return "CROSS_" + "".join(vars_)
