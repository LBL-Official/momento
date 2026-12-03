"""L3 -- Bayesian latent efficiency / pace filter (Gaussian; Kalman over the observed possession sequence).

State: relative efficiency tilt theta_h, theta_a of each offence (random walk with per-possession variance q, DEV-fitted: lcommon.fit_constants
fit_drift) and a pace multiplier. Observation: points of each closed possession y = pts / ppp0 - 1 ~ N(theta, ppp_var / ppp0^2). The filtered
posterior feeds a closed-form Gaussian remaining margin and total; overtime enters through the tie mass (Gaussian 5-min OT, coin on a OT tie).
Requires margin_mu and total_mu. No simulation: runtime is microseconds, MC error is absent (the Gaussian approximation is the error).
"""
from __future__ import annotations
import math
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, STATUS_DEGRADED, register_method
from lcommon import core, analytic as AN, latent as LT
from lcommon.latent import Latent


def kalman(seq, ppp0_h, ppp0_a, tau, var, q):
    m, P = [0.0, 0.0], [tau ** 2, tau ** 2]
    ppp0 = (ppp0_h, ppp0_a)
    for i, p in seq:
        r = var / ppp0[i] ** 2
        S = P[i] + r
        K = P[i] / S
        m[i] += K * (p / ppp0[i] - 1.0 - m[i])
        P[i] = (1 - K) * P[i] + q
        P[1 - i] += q
    return (m[0], math.sqrt(P[0])), (m[1], math.sqrt(P[1]))


@register_method
class L3Method(LiveMethod):
    id, version, name = "L3", "0.1.0", "Bayesian latent efficiency and pace filter (Kalman, Gaussian continuation)"
    requires = ("margin_mu", "total_mu")

    def _forecast(self, snap, budget):
        c = core.constants()
        st = snap.state
        rt = AN.base_rates(snap.contract, c)
        e_h, e_a = kalman(st.poss_seq, rt.ppp_h, rt.ppp_a, c["tau_eff"], c["ppp_var"], c["q_drift"])
        # core.prepare computes pace + availability; its efficiency latent is replaced by the Kalman filter
        base = core.prepare(snap)
        lat = Latent(e_h, e_a, base.lat.pace, base.lat.n_obs, base.lat.flags)
        p = _with_latent(base, lat, st)
        win, tie = AN.win_normal(st.margin, p.mean_m, math.sqrt(p.var_m), p.p_ot) if not st.in_ot else (None, None)
        if st.in_ot:
            win, tie = AN.Phi((st.margin + p.mean_m) / math.sqrt(max(p.var_m, 1e-6))), 0.0
        sd = math.sqrt(p.var_m + tie * (2 * p.rates.pi * 300 * c["ppp_var"]))
        flags = list(p.flags)
        status = STATUS_OK
        if st.in_ot:
            flags.append("OVERTIME_GAUSSIAN")
        return LiveForecast(self.id, self.version, status, p_home=win, margin_mean=st.margin + p.mean_m, margin_sd=sd,
                            total_mean=st.home + st.away + p.mean_t + tie * p.ot_total, total_sd=math.sqrt(p.var_t), p_ot=tie, flags=flags,
                            extra={"latent_var": (p.rates.ppp_h * p.n * e_h[1]) ** 2 + (p.rates.ppp_a * p.n * e_a[1]) ** 2, "latent": {"eff_h": e_h, "eff_a": e_a, "pace": base.lat.pace}, "q_drift": c["q_drift"], "n_poss_obs": list(st.poss_n),
                                   "availability_shift_pts": p.shift, "constants_id": c["constants_id"]})


def _with_latent(base, lat, st):
    """Recompute the Gaussian remaining moments of a Prep with a different efficiency latent (the Kalman posterior)."""
    from lcommon.core import Prep
    rt, c, v = base.rates, base.c, base.c["ppp_var"]
    ph, pa = rt.ppp_h * (1 + lat.eff_h[0]), rt.ppp_a * (1 + lat.eff_a[0])
    pi = rt.pi * (1 + lat.pace[0])
    n = pi * base.R
    mean_m = n * (ph - pa) + base.shift
    if base.R > 0 and st.possession != 0:
        mean_m += 0.5 * (ph if st.possession > 0 else -pa)
    var_m = 2 * n * v + (n * rt.ppp_h * lat.eff_h[1]) ** 2 + (n * rt.ppp_a * lat.eff_a[1]) ** 2
    pbar = 0.5 * (ph + pa)
    var_t = var_m + (2 * n * pbar * lat.pace[1]) ** 2
    p_ot = AN.p_ot_home((ph - pa) * pi, pi, v) if not st.in_ot else 0.5
    return Prep(c, rt, lat, base.R, n, ph, pa, base.shift, mean_m, var_m, n * (ph + pa), var_t, p_ot, 2 * pi * 300 * pbar, base.flags)
