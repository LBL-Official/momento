"""L1 -- MACHINE live baseline continuation (stoppage-based possession simulation with Bayesian live updating).

The pregame M1 kernel (ncaab_machine.engine.simulate, rules from ncaab/rules: two 20-min halves, 5-min overtimes, one-and-one / double bonus,
alternating-possession arrow, five-foul DQ at the team level) is CONTINUED from the live checkpoint: score, half, clock, possession,
the held arrow and team fouls start the simulation. Bayesian updating (lcommon.latent) tilts the kernel with the posterior mean of each
offence's efficiency (make probabilities x (1 + theta / 0.8): ~80 % of points come from field goals, an approximation) and the pace
(durations / (1 + pace tilt)). Availability / lineup shifts enter as extra efficiency tilt. The kernel is team-level (no players), so
injuries act only through that tilt. Needs the M1 engine inputs (`contract.engine`); margin_mu/total_mu are optional (latent updating needs them
for the prior ppp, else the kernel's own pregame moments are used). Uses ncaab_machine's deterministic block RNG (seed from the snapshot hash).
"""
from __future__ import annotations
import copy
import numpy as np
from lcommon.interface import LiveMethod, LiveForecast, STATUS_OK, register_method
from lcommon import core, latent as LT, avail as AV, summarize as SU
from lcommon.providers import _backend

FG_SHARE = 0.8


def tilted_table(table, th_h: float, th_a: float):
    t = copy.copy(table)
    t.pm = np.clip(table.pm * np.array([1 + th_h / FG_SHARE, 1 + th_a / FG_SHARE])[:, None, None], 0.02, 0.95)
    return t


def start_state(st, StartState):
    sd = {1: "home", -1: "away"}
    return StartState(period=st.period, clock=float(st.clock_s), home_score=st.home, away_score=st.away, possession=sd.get(st.possession),
                      arrow=sd.get(st.arrow), team_fouls={"home": st.team_fouls[0], "away": st.team_fouls[1]})


def tilts(snap, learn: bool = True):
    """Bayesian efficiency / pace tilts of L1 for a snapshot: (theta_h, theta_a, pace tilt, flags, extra)."""
    k = snap.contract
    flags, extra = [], {}
    th_h = th_a = pace_t = 0.0
    if k.margin_mu is not None and k.total_mu is not None:
        p = core.prepare(snap, learn=learn)
        th_h, th_a, pace_t = p.lat.eff_h[0], p.lat.eff_a[0], p.lat.pace[0]
        if p.shift and p.n > 0.5:
            th_h += p.shift / (2 * p.n * p.rates.ppp_h)
            th_a -= p.shift / (2 * p.n * p.rates.ppp_a)
        flags += p.flags
        extra.update({"latent": p.lat.to_dict(), "availability_shift_pts": p.shift})
    else:
        flags.append("NO_LATENT_UPDATE_NO_MOMENTS")
    return th_h, th_a, pace_t, flags, extra


def run_paths(snap, S: int, th_h: float = 0.0, th_a: float = 0.0, pace_t: float = 0.0):
    """One joint set of S kernel paths from the snapshot (SimResult: finals, per-period points, possessions, per-side accumulators). Same seed -> same paths."""
    _backend()
    from ncaab_machine.engine import StartState, simulate
    eng, st = snap.contract.engine, snap.state
    bs = eng.block_size
    nb = (S + bs - 1) // bs
    return simulate(tilted_table(eng.table, th_h, th_a), eng.rules, start_state(st, StartState), SU.seed_of(snap, "L1"), list(range(nb)), S, bs,
                    dur_scale=eng.dur_scale / (1.0 + pace_t), pace_sigma=eng.pace_sigma)


@register_method
class L1Method(LiveMethod):
    id, version, name = "L1", "0.1.0", "MACHINE live baseline continuation (M1 kernel from state + Bayesian efficiency / pace updating)"
    needs_engine = True

    def __init__(self, learn: bool = True):
        self.learn = learn

    def _forecast(self, snap, budget):
        _backend()
        from ncaab_machine.engine import StartState, simulate
        eng, k, st = snap.contract.engine, snap.contract, snap.state
        c = core.constants()
        th_h, th_a, pace_t, flags, extra = tilts(snap, self.learn)
        S = budget.plan_sims()
        res = run_paths(snap, S, th_h, th_a, pace_t)
        H, A = res.home_final.astype(float), res.away_final.astype(float)
        out = SU.from_samples(H, A, res.n_ot)
        if S < budget.n_sims_max:
            flags.append("SAMPLES_REDUCED_FOR_DEADLINE")
        extra.update({"n_sims": S, "tilts": {"theta_h": th_h, "theta_a": th_a, "pace": pace_t}, "kernel": "ncaab-machine-kernel-0.1.0", "constants_id": c["constants_id"],
                      "rules_version": eng.rules.rules_version, "coefficients": eng.coefficients_fp})
        return LiveForecast(self.id, self.version, STATUS_OK, flags=flags, extra=extra, **out)
