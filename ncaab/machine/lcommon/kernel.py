"""A moment-matched M1-kernel engine for ANY M (L1 must not require M1's own coefficients).

Base: the release's league-average table (two unknown teams on a neutral court, from a point-in-time coefficient set `cs`; league constants only).
Then two pilot rounds scale each offence's make probabilities (x (1 + theta / FG_SHARE)) until the simulated mean scores equal the contract's
(total_mu +/- margin_mu) / 2, and the clock is calibrated to the contract pace. The M supplies the moments, the kernel supplies the basketball.
"""
from __future__ import annotations
import copy
import numpy as np
from .providers import _backend, M1Engine
from .interface import sha

FG_SHARE = 0.8


def moment_engine(cs, contract, gid: str, cutoff_iso: str, rules=None, block_size: int = 250) -> M1Engine:
    _backend()
    from ncaab_machine import estimation as EST, pace as PACE, rules as RU
    from ncaab_machine.engine import StartState, simulate
    rules = rules or RU.active_rules()
    tgt_h = (contract.total_mu + contract.margin_mu) / 2.0
    tgt_a = (contract.total_mu - contract.margin_mu) / 2.0
    tab = EST.game_table(cs, "__avg_home__", "__avg_away__", rules.max_possession_s(), neutral=True)
    pace_target = contract.pace * 1.0
    cal = PACE.calibrate(tab, rules, pace_target, PACE.pilot_seed(gid, cutoff_iso), block_size)
    mult = np.ones(2)
    base_pm = tab.pm.copy()
    for rnd in range(3):
        t = copy.copy(tab)
        t.pm = np.clip(base_pm * mult[:, None, None], 0.02, 0.95)
        res = simulate(t, rules, StartState(), PACE.pilot_seed(gid, cutoff_iso) + 1 + rnd, [0, 1, 2, 3], 1000, block_size, dur_scale=cal["dur_scale"])
        sh, sa = float(res.home_final.mean()), float(res.away_final.mean())
        mult *= np.array([1 + (tgt_h / sh - 1.0) / FG_SHARE, 1 + (tgt_a / sa - 1.0) / FG_SHARE])
    t = copy.copy(tab)
    t.pm = np.clip(base_pm * mult[:, None, None], 0.02, 0.95)
    t.provenance = {**tab.provenance, "moment_matched": True, "pm_multiplier": mult.tolist(), "targets": [tgt_h, tgt_a], "pace_target": pace_target}
    return M1Engine(t, rules, float(cal["dur_scale"]), float(cal["pace_sigma"]), block_size, sha({"cs": cs.fingerprint, "m": contract.m_id, "g": gid, "mult": mult.tolist()}), float(rules.max_possession_s()))
