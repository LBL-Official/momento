"""L4 -- absorbing semi-Markov framework with dynamic-programming valuation and Bayesian latent updating.

The remaining game is a chain of alternating possessions (n_h home, n_a away, from the posterior pace and the possession holder) over an
absorbing terminal set {home win, away win, overtime}. Valuation is the exact terminal-value recursion V(margin, possessions left),
evaluated by exact convolution of the per-possession points pmf (FFT powers, no Monte Carlo): V = P(final margin > 0) + P(tie) * V_OT, where
V_OT is the same recursion on the 300 s overtime chain. Fractional possession counts are a linear mixture of floor / ceil chains. The latent
efficiency is MARGINALISED over a 3 x 3 Gauss-Hermite grid of its Bayesian posterior (home x away), not plugged in.
Needs margin_mu + total_mu. Deterministic: p_home has no MC error. Limits: possessions alternate strictly; no clock-management regime.
"""
from __future__ import annotations
import itertools, math
import numpy as np
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, register_method
from lcommon import core
from lcommon.pointsdist import tilt, pmf_power

SIZE = 1024
OFF = SIZE // 2
GH_X = np.array([-math.sqrt(3.0), 0.0, math.sqrt(3.0)])
GH_W = np.array([1 / 6, 2 / 3, 1 / 6])


def margin_pmf(p0, ppp_h, ppp_a, n_h: int, n_a: int):
    """pmf (index = margin + OFF) of sum of n_h home possessions minus n_a away possessions."""
    ph = pmf_power(tilt(p0, ppp_h)[0], n_h, SIZE)
    pa = pmf_power(tilt(p0, ppp_a)[0], n_a, SIZE)
    f = np.fft.rfft(ph) * np.conj(np.fft.rfft(pa))
    d = np.fft.irfft(f, SIZE)                         # circular correlation: index j = (h - a) mod SIZE
    out = np.zeros(SIZE)
    out[OFF:] = d[: SIZE - OFF]                        # margins 0 .. SIZE-OFF-1
    out[:OFF] = d[SIZE - OFF:]                         # margins -OFF .. -1
    return np.clip(out, 0, None) / max(d.sum(), 1e-12)


def _counts(n_tot: float, possession: int):
    """Possession counts (n_h, n_a) as floor / ceil mixture over the alternating chain."""
    lo = math.floor(n_tot)
    fr = n_tot - lo
    out = []
    for m, w in ((lo, 1 - fr), (lo + 1, fr)):
        if w <= 1e-12:
            continue
        a_first = (m + 1) // 2
        b_second = m // 2
        nh, na = (a_first, b_second) if possession >= 0 else (b_second, a_first)
        out.append((nh, na, w))
    return out


def win_value(p0, ppp_h, ppp_a, margin0, n_tot, possession, v_ot):
    pw = pt = 0.0
    for nh, na, w in _counts(n_tot, possession):
        pm = margin_pmf(p0, ppp_h, ppp_a, nh, na)
        ks = np.arange(SIZE) - OFF + margin0
        pw += w * pm[ks > 0].sum()
        pt += w * pm[ks == 0].sum()
    return pw + pt * v_ot, pt


@register_method
class L4Method(LiveMethod):
    id, version, name = "L4", "0.1.0", "Absorbing semi-Markov chain with exact DP valuation and Bayesian latent updating"
    requires = ("margin_mu", "total_mu")

    def _forecast(self, snap, budget):
        p = core.prepare(snap)
        c, st, rt = p.c, snap.state, p.rates
        p0 = np.array(c["pts_dist"])
        pi = rt.pi * (1 + p.lat.pace[0])
        n_reg = 0.0 if st.in_ot else 2.0 * p.n
        n_ot_tot = 2.0 * pi * (st.clock_s if st.in_ot else 300.0)
        pw = pt = ev = ev2 = 0.0
        tie_tot = 0.0
        n_eff = max(p.n, 1.0)
        for (i, xh), (j, xa) in itertools.product(enumerate(GH_X), enumerate(GH_X)):
            ph = max(rt.ppp_h * (1 + p.lat.eff_h[0] + xh * p.lat.eff_h[1]), 0.2) + p.shift / (2 * n_eff)
            pa = max(rt.ppp_a * (1 + p.lat.eff_a[0] + xa * p.lat.eff_a[1]), 0.2) - p.shift / (2 * n_eff)
            w = GH_W[i] * GH_W[j]
            v_ot, _ = win_value(p0, ph, pa, 0, n_ot_tot, 0, 0.5)         # overtime chain: ties inside OT split 50/50 (declared)
            if st.in_ot:
                val, tie = win_value(p0, ph, pa, st.margin, n_ot_tot, st.possession, 0.5)
            else:
                val, tie = win_value(p0, ph, pa, st.margin, n_reg, st.possession, v_ot)
            pw += w * val
            tie_tot += w * tie
            ev += w * (ph - pa) * n_eff
        flags = list(p.flags)
        if st.in_ot:
            flags.append("OVERTIME_CHAIN")
        return LiveForecast(self.id, self.version, STATUS_OK, p_home=float(pw), margin_mean=float(st.margin + p.mean_m), margin_sd=math.sqrt(p.var_m),
                            total_mean=float(st.home + st.away + p.mean_t), total_sd=math.sqrt(p.var_t), p_ot=float(tie_tot), flags=flags,
                            extra={"latent": p.lat.to_dict(), "n_poss_left": [n_reg / 2, n_reg / 2], "latent_marginalised": "3x3 Gauss-Hermite",
                                   "availability_shift_pts": p.shift, "constants_id": c["constants_id"], "valuation": "exact FFT convolution"})
