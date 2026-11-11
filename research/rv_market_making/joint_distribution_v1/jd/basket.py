"""Basket construction: signals, sensitivities and the optimised relative-value basket.

A leg is (contract index j, side 'YES' | 'NO', quantity, role). Buying NO is the only way to be short a YES event.
s = +1 for YES, -1 for NO. Fair value and sensitivities come from the joint fit C (one distribution for every
ladder), so a basket's exposure to the home mean, the away mean, the common width and the correlation is a sum of
the same derivatives. First-order neutrality is NOT taken as market-neutral: every basket is also evaluated on the
exact terminal payoff of every feasible final score.

Builders (all for the same episode: team X's team-total ladder is rich (dir = -1: short X) or cheap (+1: long X)
versus the joint fit):
  SINGLE   : the most mispriced team-total contract only (single-leg convergence baseline)
  NAIVE    : that contract + half its count in the at-the-money total and margin contracts (1, -0.5, -0.5 COUNTS)
  SENSBAL  : that contract + total and margin contracts sized so the home-mean and away-mean deltas cancel
  JDOPT    : linear programme over every liquid contract of the game: maximise model edge at mid subject to
             |delta_H|, |delta_A|, |vega|, capital, per-leg caps, and a floor on the worst terminal payoff
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linprog

from .dist import fair_yes, sens


@dataclass
class Leg:
    j: int
    side: str          # 'YES' | 'NO'
    qty: float
    role: str          # 'P' primary (mispriced) | 'H' hedge


@dataclass
class Basket:
    legs: list
    builder: str
    info: dict = field(default_factory=dict)


def sgn(side):
    return 1.0 if side == "YES" else -1.0


def eligible(specs, bid, ask, lo=12, hi=88, max_spread=8):
    mid = (bid + ask) / 2
    return np.isfinite(mid) & (mid >= lo) & (mid <= hi) & ((ask - bid) <= max_spread)


def exposures(legs, D):
    """(delta_H, delta_A, vega, rho) in $ per unit for a list of legs."""
    e = np.zeros(D.shape[1])
    for l in legs:
        e += sgn(l.side) * l.qty * D[l.j]
    return e


def terminal(legs, Pf, cost=None):
    """Settlement payoff ($) of the legs on every feasible atom (Pf: atoms x n YES payoffs)."""
    pay = np.zeros(Pf.shape[0])
    for l in legs:
        pay += l.qty * (Pf[:, l.j] if l.side == "YES" else 1 - Pf[:, l.j])
    return pay


def side_mid(l, mid):
    return mid[l.j] / 100 if l.side == "YES" else 1 - mid[l.j] / 100


def model_edge(legs, fair, mid):
    """$ edge at mid: sum q * s * (fair - mid)."""
    return float(sum(l.qty * sgn(l.side) * (fair[l.j] - mid[l.j] / 100) for l in legs))


def pick_primary(specs, team_var, direction, fair, bid, ask, elig):
    """Most mispriced (at mid, in the trade direction) eligible team-total contract of ladder `team_var`."""
    mid = (bid + ask) / 2 / 100
    best, bj = 0.0, None
    for j, s in enumerate(specs):
        if s.var != team_var or s.family != "TEAM_TOTAL" or not elig[j]:
            continue
        e = direction * (fair[j] - mid[j])        # long X: want fair > mid on YES
        if e > best:
            best, bj = e, j
    return bj, best


def atm(specs, var, mid, elig, family=None):
    c = [j for j, s in enumerate(specs) if s.var == var and elig[j] and s.sign > 0 and (family is None or s.family == family)]
    return min(c, key=lambda j: abs(mid[j] - 50)) if c else None


def build_simple(kind, specs, team_var, direction, theta, bid, ask, qty=10.0):
    """SINGLE / NAIVE / SENSBAL. direction +1 = long team X (buy YES X>k), -1 = short (buy NO)."""
    fair = fair_yes(theta, specs)
    elig = eligible(specs, bid, ask)
    mid = (bid + ask) / 2
    jp, e = pick_primary(specs, team_var, direction, fair, bid, ask, elig)
    if jp is None:
        return None
    legs = [Leg(jp, "YES" if direction > 0 else "NO", qty, "P")]
    if kind == "SINGLE":
        return Basket(legs, kind, dict(primary_edge_c=100 * e))
    jt = atm(specs, "T", mid, elig, "TOTAL"); jm = atm(specs, "M", mid, elig, "SPREAD")
    if jt is None or jm is None:
        return None
    # hedge direction: long X is long total; long home is long margin, long away is short margin
    t_side = "NO" if direction > 0 else "YES"
    m_long = direction * (1 if team_var == "H" else -1)      # exposure of the PRIMARY to M
    m_side = "NO" if m_long > 0 else "YES"
    if kind == "NAIVE":
        qt = qm = qty / 2
    else:
        D = sens(theta, specs)
        dp = direction * qty * D[jp, 0 if team_var == "H" else 1]            # $/pt on the team's own mean
        # total contract: delta_H = delta_A = dT ; margin contract: delta_H = dM, delta_A = -dM
        dT = abs(D[jt, 0]); dM = abs(D[jm, 0])
        if dT < 1e-4 or dM < 1e-4:
            return None
        qt = abs(dp) / (2 * dT); qm = abs(dp) / (2 * dM)
    legs += [Leg(jt, t_side, round(qt), "H"), Leg(jm, m_side, round(qm), "H")]
    legs = [l for l in legs if l.qty >= 1]
    return Basket(legs, kind, dict(primary_edge_c=100 * e))


def build_jdopt(specs, theta, bid, ask, Pf, team_var=None, direction=0, inventory=None, max_legs=4, cap=40.0,
                leg_cap=20.0, delta_lim=0.04, vega_lim=0.6, loss_frac=0.6, min_edge=0.0):
    """LP basket. Objective: model edge at mid (prices converge to the joint fit). `inventory` (list of Leg) is
    held fixed and the programme chooses ADDITIONAL legs (inventory-aware re-solve). Returns Basket or None."""
    fair = fair_yes(theta, specs)
    elig = eligible(specs, bid, ask)
    idx = np.flatnonzero(elig)
    m0 = (bid + ask) / 2
    keep = []
    for v in "TMHA":                       # the six strikes nearest the money in each ladder (liquidity + LP size)
        c = [j for j in idx if specs[j].var == v]
        keep += sorted(c, key=lambda j: abs(m0[j] - 50))[:6]
    idx = np.array(sorted(keep), int)
    if len(idx) < 3:
        return None
    D = sens(theta, specs)
    mid = (bid + ask) / 2 / 100
    inv = inventory or []
    e0 = exposures(inv, D) if inv else np.zeros(4)
    pay0 = terminal(inv, Pf) if inv else np.zeros(Pf.shape[0])
    m_inv = np.where(np.isfinite(bid + ask), (bid + ask) / 2, 50.0)      # a held contract with no usable quote is carried at 50
    cost0 = sum(l.qty * side_mid(l, m_inv) for l in inv)

    def solve(cols):
        # variables: for each (j, side) in cols a quantity >= 0
        js = np.array([c[0] for c in cols]); ss = np.array([1.0 if c[1] == "YES" else -1.0 for c in cols])
        price = np.where(ss > 0, mid[js], 1 - mid[js])
        edge = ss * (fair[js] - mid[js])
        Dm = ss[:, None] * D[js]                                     # k x 4
        Pay = np.where(ss[None, :] > 0, Pf[:, js], 1 - Pf[:, js]).astype(float)
        M = np.unique(np.c_[Pay, pay0], axis=0)
        Pay_u, p0u = M[:, :-1], M[:, -1]
        A, b = [], []
        for m, lim in ((0, delta_lim), (1, delta_lim), (2, vega_lim)):
            A.append(Dm[:, m]); b.append(lim - e0[m]); A.append(-Dm[:, m]); b.append(lim + e0[m])
        A.append(price); b.append(max(0.0, cap - cost0))
        # worst terminal P&L of the whole position >= -loss_frac * its cost:
        #   pay(a) - cost >= -loss_frac*cost  <=>  (1-loss_frac)*price.x - Pay.x <= p0 - (1-loss_frac)*cost0
        A_t = (1 - loss_frac) * price[None, :] - Pay_u
        b_t = p0u - (1 - loss_frac) * cost0
        A_ub = np.vstack([np.array(A), A_t]); b_ub = np.r_[b, b_t]
        if not (np.all(np.isfinite(b_ub)) and np.all(np.isfinite(A_ub)) and np.all(np.isfinite(edge))):
            return None, None
        r = linprog(-edge, A_ub=A_ub, b_ub=b_ub, bounds=[(0, leg_cap)] * len(cols), method="highs")
        if r.status != 0:
            return None, None
        return r.x, float(-r.fun)

    cols = [(int(j), sd) for j in idx for sd in ("YES", "NO")]
    x, obj = solve(cols)
    if x is None or obj <= 1e-6:
        return None
    full_obj = obj
    keep = np.argsort(-x * 1.0)[:max_legs]
    keep = [k for k in keep if x[k] >= 0.5]
    if not keep:
        return None
    cols2 = [cols[k] for k in keep]
    x2, obj2 = solve(cols2)
    if x2 is None:
        return None
    legs = []
    for (j, sd), q in zip(cols2, x2):
        q = float(np.round(q))
        if q >= 1:
            e = sgn(sd) * (fair[j] - mid[j])
            legs.append(Leg(j, sd, q, "P" if e > 0.004 else "H"))
    if not legs:
        return None
    edge = model_edge(legs, fair, (bid + ask) / 2)
    if edge < min_edge:
        return None
    return Basket(legs, "JDOPT", dict(lp_edge_full=full_obj, lp_edge_restricted=obj2, edge_rounded=edge))


def basket_report(b: Basket, specs, theta, bid, ask, Pf, atom_w=None):
    """Economics of a basket at the decision time (the TK Ultra style relationship sheet)."""
    fair = fair_yes(theta, specs); D = sens(theta, specs); mid = (bid + ask) / 2
    ex = exposures(b.legs, D)
    pay = terminal(b.legs, Pf)
    cost_mid = sum(l.qty * side_mid(l, mid) for l in b.legs)
    cost_join = sum(l.qty * ((bid[l.j] / 100) if l.side == "YES" else (1 - ask[l.j] / 100)) for l in b.legs)
    cost_take = sum(l.qty * ((ask[l.j] / 100) if l.side == "YES" else (1 - bid[l.j] / 100)) for l in b.legs)
    fair_val = sum(l.qty * (fair[l.j] if l.side == "YES" else 1 - fair[l.j]) for l in b.legs)
    out = dict(n_legs=len(b.legs), cost_mid=cost_mid, cost_join=cost_join, cost_take=cost_take, fair_value=fair_val,
               edge_mid=fair_val - cost_mid, delta_H=ex[0], delta_A=ex[1], vega=ex[2], rho_exp=ex[3],
               worst_terminal=float(pay.min() - cost_mid), best_terminal=float(pay.max() - cost_mid))
    if atom_w is not None and atom_w.sum() > 0:
        w = atom_w / atom_w.sum()
        m = float(w @ pay)
        out.update(terminal_mean=m - cost_mid, terminal_sd=float(np.sqrt(w @ (pay - m) ** 2)),
                   terminal_p_loss=float(w[(pay - cost_mid) < 0].sum()))
    prim = [l for l in b.legs if l.role == "P"]
    exp = exposures(prim, D)
    out.update(unhedged_delta_H=exp[0], unhedged_delta_A=exp[1])
    return out
