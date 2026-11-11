"""Exact binary payoffs over final-score states.

State = final (H, A), integers, H = home points, A = away points, including overtime (every contract used is a
FULL-game contract and overtime counts). A final score is never tied, so H != A. T = H + A, M = H - A, hence
T and M always have the same parity (T + M = 2H).

YES events (strikes are half-points, 'over' = strictly greater, no pushes):
  TOTAL k            : H + A > k
  SPREAD home k      : H - A > k
  SPREAD away k      : A - H > k
  TEAM_TOTAL home k  : H > k
  TEAM_TOTAL away k  : A > k
  WINNER home / away : H > A / A > H
A NO contract pays 1 - YES.

Two lattice points with identical payoffs on every contract are the same 'atom'. During a game the feasible set is
{H >= current home score, A >= current away score, H != A}: scores never decrease, overtime is unbounded. This is
the LOGICAL feasible set (a superset of what is plausible with little time left), so every lower bound computed on
it is a true settlement guarantee.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass
class Spec:
    ticker: str
    var: str        # 'T' | 'M' | 'H' | 'A'  (M = home - away; away spread is stored as M < -k)
    k: float        # threshold in the variable
    sign: int       # +1: YES = var > k ; -1: YES = var < k
    series: str
    family: str


def contract_specs(contracts: dict) -> list[Spec]:
    out = []
    for t, c in contracts.items():
        if c.family == "TOTAL" and c.strike is not None:
            out.append(Spec(t, "T", c.strike, +1, c.series, c.family))
        elif c.family == "TEAM_TOTAL" and c.strike is not None and c.side in ("home", "away"):
            out.append(Spec(t, "H" if c.side == "home" else "A", c.strike, +1, c.series, c.family))
        elif c.family == "SPREAD" and c.strike is not None and c.side == "home":
            out.append(Spec(t, "M", c.strike, +1, c.series, c.family))
        elif c.family == "SPREAD" and c.strike is not None and c.side == "away":
            out.append(Spec(t, "M", -c.strike, -1, c.series, c.family))
        elif c.family == "WINNER" and c.side == "home":
            out.append(Spec(t, "M", 0.0, +1, c.series, c.family))
        elif c.family == "WINNER" and c.side == "away":
            out.append(Spec(t, "M", 0.0, -1, c.series, c.family))
    return sorted(out, key=lambda s: (s.var, s.k, s.sign, s.ticker))


def yes_payoff(s: Spec, H, A):
    x = {"T": H + A, "M": H - A, "H": H, "A": A}[s.var]
    return (x > s.k) if s.sign > 0 else (x < s.k)


def settle_from_results(specs: list[Spec], results: dict) -> dict | None:
    """Recover the final (H, A) implied by the catalog's settled results; None if not uniquely pinned by the
    ladders (used only for reporting; P&L always uses each contract's own settled result)."""
    lo = {"T": -1e9, "M": -1e9, "H": -1e9, "A": -1e9}
    hi = {"T": 1e9, "M": 1e9, "H": 1e9, "A": 1e9}
    for s in specs:
        r = results.get(s.ticker)
        if r not in ("yes", "no"):
            continue
        above = (r == "yes") == (s.sign > 0)
        if above:
            lo[s.var] = max(lo[s.var], s.k)
        else:
            hi[s.var] = min(hi[s.var], s.k)
    return dict(lo=lo, hi=hi)


class Lattice:
    """All atoms of a game's contract set on the integer lattice [0, U]^2 minus ties."""

    def __init__(self, specs: list[Spec], U: int | None = None):
        self.specs = specs
        if U is None:
            mx = {v: max([abs(s.k) for s in specs if s.var == v] or [0]) for v in "TMHA"}
            U = int(max(mx["T"], mx["H"] + mx["M"], mx["A"] + mx["M"], mx["H"], mx["A"])) + 4
        self.U = U
        H, A = np.meshgrid(np.arange(U + 1), np.arange(U + 1), indexing="ij")
        P = np.stack([yes_payoff(s, H, A).ravel() for s in specs])           # n x cells
        packed = np.packbits(P, axis=0).T                                    # cells x bytes
        uniq, inv = np.unique(packed, axis=0, return_inverse=True)
        inv = inv.reshape(-1)
        self.atom_id = inv.reshape(U + 1, U + 1).copy()
        self.atom_id[H == A] = -1
        first = np.zeros(len(uniq), int)
        first[inv[::-1]] = np.arange(len(inv))[::-1]
        self.P = P[:, first].T.astype(np.int8)                               # atoms x n (YES payoff)
        self.rep = np.stack([H.ravel()[first], A.ravel()[first]], 1)        # a representative (H, A) per atom

    def feasible(self, sh: int, sa: int) -> np.ndarray:
        ids = np.unique(self.atom_id[int(sh):, int(sa):])
        return ids[ids >= 0]
