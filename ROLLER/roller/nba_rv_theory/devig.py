"""Vig removal interfaces. Raw implied probabilities are always preserved alongside; nothing is
collapsed into one method. V2 ships proportional (the Ontologic baseline) and the power method;
others can be added without touching stored raw data."""

from __future__ import annotations

import math
from typing import Optional, Sequence


def implied_from_american(american: int) -> float:
    if american == 0:
        raise ValueError("zero american price")
    if american > 0:
        return 100.0 / (american + 100.0)
    return -american / (-american + 100.0)


def proportional(ps: Sequence[float]) -> list[float]:
    s = sum(ps)
    return [p / s for p in ps]


def power(ps: Sequence[float], tol: float = 1e-10, max_iter: int = 100) -> list[float]:
    """Find k such that sum(p_i ** k) == 1 (k >= 1 when there is overround); return p_i ** k."""
    lo, hi = 0.5, 10.0
    f = lambda k: sum(p ** k for p in ps) - 1.0  # noqa: E731
    if f(lo) < 0:
        return proportional(ps)
    for _ in range(max_iter):
        mid = 0.5 * (lo + hi)
        if f(mid) > 0:
            lo = mid
        else:
            hi = mid
        if hi - lo < tol:
            break
    k = 0.5 * (lo + hi)
    return [p ** k for p in ps]


METHODS = {"proportional": proportional, "power": power}


def devig_pair(american_a: Optional[int], american_b: Optional[int]) -> Optional[dict]:
    """Both raw implied probabilities, the overround and every method's normalized pair."""
    if american_a is None or american_b is None:
        return None
    try:
        pa, pb = implied_from_american(int(american_a)), implied_from_american(int(american_b))
    except ValueError:
        return None
    out = {"implied_a": pa, "implied_b": pb, "overround": pa + pb - 1.0}
    for name, fn in METHODS.items():
        a, b = fn([pa, pb])
        out[f"{name}_a"] = a
        out[f"{name}_b"] = b
    return out
