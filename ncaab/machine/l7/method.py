"""L7 -- particle-based live filtering with latent regimes.

P = 256 particles carry (theta_h, theta_a, regime). Regime 0 is stable (random-walk variance q0 = DEV-fitted drift), regime 1 is volatile
(q1 = 100 x q0, PROVISIONAL, not fitted: it lets the filter follow a team whose efficiency has genuinely shifted); each possession a particle
switches regime with probability P_SWITCH (PROVISIONAL). Each observed possession of the PBP log reweights the particles by the Gaussian points
likelihood; systematic resampling (seeded from the snapshot hash) when ESS < P/2. The continuation draws C = 8 paths per particle through
the shared renewal simulator (lcommon.sim), so latent uncertainty is carried, not collapsed. With no observed possessions (tip, or a feed that
carries no possession rows) the particles are the prior and the output is flagged PRIOR_ONLY (mirrors the NBA L7 pregame protocol).
Needs margin_mu + total_mu.
"""
from __future__ import annotations
import math
import numpy as np
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, STATUS_DEGRADED, register_method
from lcommon import core, sim, summarize as SU

P_PART, C_PATHS = 256, 8
Q_VOLATILE_MULT = 100.0
P_SWITCH = 0.01
MIN_POSS_ROWS = 20


def systematic(rng, w):
    n = len(w)
    pos = (rng.random() + np.arange(n)) / n
    return np.minimum(np.searchsorted(np.cumsum(w), pos), n - 1)


def run_filter(seq, rng, ppp0, tau, var, q0):
    th = rng.normal(0.0, tau, (P_PART, 2))
    reg = np.zeros(P_PART, int)
    w = np.full(P_PART, 1.0 / P_PART)
    ess_min = float(P_PART)
    for side, pts in seq:
        sw = rng.random(P_PART) < P_SWITCH
        reg = np.where(sw, 1 - reg, reg)
        q = np.where(reg == 1, q0 * Q_VOLATILE_MULT, q0)
        th += rng.normal(0.0, 1.0, (P_PART, 2)) * np.sqrt(q)[:, None]
        mu = ppp0[side] * (1.0 + th[:, side])
        lw = -0.5 * (pts - mu) ** 2 / var
        w = w * np.exp(lw - lw.max())
        w /= w.sum()
        ess = 1.0 / np.sum(w ** 2)
        ess_min = min(ess_min, ess)
        if ess < P_PART / 2:
            idx = systematic(rng, w)
            th, reg, w = th[idx], reg[idx], np.full(P_PART, 1.0 / P_PART)
    return th, reg, w, ess_min


@register_method
class L7Method(LiveMethod):
    id, version, name = "L7", "0.1.0", "Particle live filter with latent regimes (SMC)"
    requires = ("margin_mu", "total_mu")

    def _forecast(self, snap, budget):
        base = core.prepare(snap, learn=False)               # pace posterior only is used; efficiency comes from the particles
        c, st, rt = base.c, snap.state, base.rates
        rng = np.random.default_rng(SU.seed_of(snap, "L7"))
        seq = st.poss_seq
        th, reg, w, ess = run_filter(seq, rng, (rt.ppp_h, rt.ppp_a), c["tau_eff"], c["ppp_var"], c["q_drift"])
        pace_p = core.prepare(snap).lat.pace                  # observed-possession pace posterior (same Bayesian pace update as the other methods)
        flags = list(base.flags)
        status = STATUS_OK
        if len(seq) < MIN_POSS_ROWS:
            flags.append("PRIOR_ONLY")
            status = STATUS_DEGRADED
        idx = systematic(rng, w)
        th = np.repeat(th[idx], C_PATHS, axis=0)
        S = len(th)
        n_eff = max(base.n, 1.0)
        ppp_h = np.maximum(rt.ppp_h * (1 + th[:, 0]), 0.2) + base.shift / (2 * n_eff)
        ppp_a = np.maximum(rt.ppp_a * (1 + th[:, 1]), 0.2) - base.shift / (2 * n_eff)
        pi = rt.pi * (1 + rng.normal(pace_p[0], pace_p[1], S))
        k = c["dur_k"]
        R = st.clock_s if st.in_ot else st.rem_reg_s
        H, A, n_ot = sim.simulate_remaining(rng, st.home, st.away, R, ppp_h, ppp_a, pi, k, np.array(c["pts_dist"]), possession=st.possession)
        out = SU.from_samples(H, A, n_ot)
        out["mc_se"] = float(math.sqrt(max(out["p_home"] * (1 - out["p_home"]), 1e-12) / S))
        return LiveForecast(self.id, self.version, status, flags=flags,
                            extra={"particles": P_PART, "paths_per_particle": C_PATHS, "ess_min": ess, "n_poss_rows": len(seq), "volatile_share": float(np.mean(reg)),
                                   "regime_params": {"q_volatile_mult": Q_VOLATILE_MULT, "p_switch": P_SWITCH, "status": "PROVISIONAL_UNFITTED"},
                                   "theta_mean": [float(th[:, 0].mean()), float(th[:, 1].mean())], "availability_shift_pts": base.shift,
                                   "constants_id": c["constants_id"]}, **out)
