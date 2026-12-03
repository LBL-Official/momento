"""Gaussian remaining-score arithmetic shared by L2/L3/L6/L7/L8-analytic, and normal win-probability helpers (home perspective)."""
from __future__ import annotations
import math
from dataclasses import dataclass


def Phi(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


@dataclass
class Rates:
    pi: float          # possessions per team per second
    ppp_h: float
    ppp_a: float
    pace40: float
    flags: list


def base_rates(contract, c: dict) -> Rates:
    """Per-team possession rate and points per possession implied by the pregame contract. A total_mu that includes overtime is
    NOT reconciled with the regulation clock (declared, as in the NBA L7 protocol)."""
    flags = []
    pace = contract.pace
    if pace is None:
        pace, _ = c["pace_per_40"], flags.append("PACE_LEAGUE_DEFAULT")
    if contract.margin_mu is None or contract.total_mu is None:
        raise ValueError("margin_mu and total_mu required")
    ppp_h = (contract.total_mu + contract.margin_mu) / (2.0 * pace)
    ppp_a = (contract.total_mu - contract.margin_mu) / (2.0 * pace)
    return Rates(pace / 2400.0, ppp_h, ppp_a, pace, flags)


def p_ot_home(mu_rate_margin_per_s: float, pi: float, var_ppp: float, ot_s: float = 300.0) -> float:
    """P(home wins an overtime) with a Gaussian 5-minute margin; ties inside OT broken 50/50."""
    mu = mu_rate_margin_per_s * ot_s
    sd = math.sqrt(max(2.0 * pi * ot_s * var_ppp, 1e-9))
    return Phi(mu / sd)


def win_normal(margin_now: float, mean_rem: float, sd_rem: float, p_ot: float) -> tuple[float, float]:
    """(P(home wins), P(regulation tie)) for an integer final margin ~ N(margin_now + mean_rem, sd_rem^2) with continuity correction."""
    m, sd = margin_now + mean_rem, max(sd_rem, 1e-6)
    p_win = 1.0 - Phi((0.5 - m) / sd)
    p_tie = Phi((0.5 - m) / sd) - Phi((-0.5 - m) / sd)
    return p_win + p_tie * p_ot, p_tie
