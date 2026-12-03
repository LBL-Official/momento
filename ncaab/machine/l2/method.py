"""L2 -- continuous-time competing-risks live framework.

The game is a renewal process in continuous time on one shared possession clock: possessions alternate and arrive with Gamma(k) spacing
(k = the DEV possession-gap fit) at the posterior pace; at each arrival the possession ends in one of the competing outcomes
{0, 1, 2, 3, 4+ points} with the DEV league mix exponentially tilted to the offence's posterior points-per-possession. The latent
efficiency and pace are DRAWN from their Bayesian posteriors per path (marginalised, not plugged in). Overtimes use the same clock.
Needs margin_mu + total_mu. Documented limits: no late-game fouling / clock-kill regime, the mix is not conditioned on score.
"""
from __future__ import annotations
import numpy as np
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, register_method
from lcommon import core, sim, summarize as SU


@register_method
class L2Method(LiveMethod):
    id, version, name = "L2", "0.1.0", "Continuous-time competing-risks hazard framework (renewal simulation)"
    requires = ("margin_mu", "total_mu")

    def _forecast(self, snap, budget):
        p = core.prepare(snap)
        c, st = p.c, snap.state
        S = budget.plan_sims()
        rng = np.random.default_rng(SU.seed_of(snap, "L2"))
        lat, rt = p.lat, p.rates
        th_h = rng.normal(lat.eff_h[0], lat.eff_h[1], S)
        th_a = rng.normal(lat.eff_a[0], lat.eff_a[1], S)
        pc = rng.normal(lat.pace[0], lat.pace[1], S)
        ppp_h = np.maximum(rt.ppp_h * (1 + th_h), 0.2)
        ppp_a = np.maximum(rt.ppp_a * (1 + th_a), 0.2)
        n_eff = max(p.n, 1.0)
        ppp_h = ppp_h + p.shift / (2.0 * n_eff)           # availability: split the remaining-margin shift across the two offences
        ppp_a = ppp_a - p.shift / (2.0 * n_eff)
        pi = rt.pi * (1.0 + pc)
        k = c["dur_k"]
        R = st.clock_s if st.in_ot else st.rem_reg_s
        if st.in_ot:
            return self._ot(snap, p, rng, S, ppp_h, ppp_a, pi, k)
        H, A, n_ot = sim.simulate_remaining(rng, st.home, st.away, R, ppp_h, ppp_a, pi, k, np.array(c["pts_dist"]), possession=st.possession)
        out = SU.from_samples(H, A, n_ot)
        return LiveForecast(self.id, self.version, STATUS_OK, flags=list(p.flags) + (["SAMPLES_REDUCED_FOR_DEADLINE"] if S < budget.n_sims_max else []),
                            extra={"n_sims": S, "erlang_k": k, "latent": p.lat.to_dict(), "availability_shift_pts": p.shift, "constants_id": c["constants_id"]}, **out)

    def _ot(self, snap, p, rng, S, ppp_h, ppp_a, pi, k):
        st, c = snap.state, p.c
        H, A, n_ot = sim.simulate_remaining(rng, st.home, st.away, st.clock_s, ppp_h, ppp_a, pi, k, np.array(c["pts_dist"]), possession=st.possession)
        out = SU.from_samples(H, A, n_ot)
        return LiveForecast(self.id, self.version, STATUS_OK, flags=list(p.flags) + ["OVERTIME_CLOCK_ONLY"], extra={"n_sims": S}, **out)
