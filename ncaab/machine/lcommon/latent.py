"""Bayesian latent updating shared by the methods: team efficiency tilt (relative ppp deviation) and pace tilt (relative possession rate).

prior: theta_eff ~ N(0, tau_eff^2), pace ratio ~ N(1, tau_pace^2) (constants_dev.json, fit on DEV games only);
data: closed possessions of the PBP log (points ~ N(ppp0 (1 + theta), ppp_var)) and the possession count against the clock.
Conjugate normal updating; every number returned carries its sd so the methods can marginalise instead of plugging in.
"""
from __future__ import annotations
from dataclasses import dataclass
import math

POSS_COVERAGE_MIN = 0.6    # the pace update needs the possession log to cover at least this share of the expected count (a feed that drops rows is not slow play)
POSS_COUNT_OD = 0.6        # variance of the possession-count ratio relative to Poisson (declared, possession counts are under-dispersed; not fitted)


@dataclass
class Latent:
    eff_h: tuple      # (mean, sd) relative efficiency tilt of the home offence
    eff_a: tuple
    pace: tuple       # (mean, sd) relative possession rate multiplier (prior mean 1.0 handled as a tilt: mean = ratio - 1)
    n_obs: tuple      # (home possessions, away possessions)
    flags: tuple = ()

    def to_dict(self):
        return {"eff_h": self.eff_h, "eff_a": self.eff_a, "pace": self.pace, "n_obs": self.n_obs}


def _norm_update(prior_sd, theta_hat, data_prec):
    prec = 1.0 / prior_sd ** 2 + data_prec
    return data_prec * theta_hat / prec, 1.0 / math.sqrt(prec)


def posterior(state, ppp0_h: float, ppp0_a: float, pi_per_s: float, c: dict, *, eff_scale: float = 1.0, learn: bool = True) -> Latent:
    """eff_scale scales the prior sd (a method-level shrink knob); learn=False returns the prior (for the no-update baseline)."""
    tau_e, tau_p = c["tau_eff"] * eff_scale, c["tau_pace"]
    if not learn:
        return Latent((0.0, tau_e), (0.0, tau_e), (0.0, tau_p), (0, 0))
    out = []
    for i, ppp0 in ((0, ppp0_h), (1, ppp0_a)):
        n, pts = state.poss_n[i], state.poss_pts[i]
        if n == 0:
            out.append((0.0, tau_e))
            continue
        th = (pts - n * ppp0) / (n * ppp0)
        out.append(_norm_update(tau_e, th, n * ppp0 ** 2 / c["ppp_var"]))
    e_reg = min(state.elapsed_s, 2400.0)
    n_exp = 2.0 * pi_per_s * e_reg
    n_obs = state.poss_n[0] + state.poss_n[1]
    flags = ()
    if n_exp >= 4.0 and n_obs / n_exp >= POSS_COVERAGE_MIN:
        r = n_obs / n_exp - 1.0
        pace = _norm_update(tau_p, r, n_exp / POSS_COUNT_OD)
    else:
        pace = (0.0, tau_p)
        if n_exp >= 4.0:
            flags = ("POSS_LOG_INCOMPLETE_NO_PACE_UPDATE",)
    return Latent(out[0], out[1], pace, state.poss_n, flags)
