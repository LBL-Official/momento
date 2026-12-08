"""Trailing league SCORING LEVEL (release 1.4.0): league points per possession from team-games strictly BEFORE the forecast cutoff (exponentially weighted,
half-life chosen on the DEV block only) and the global make-probability shift that makes a league-only neutral simulation reproduce it.
Why: the fitted league rates are carry-forward block levels with tiny prior drift (selected by log-loss), so a rising points-per-possession through the season
(1.044 -> 1.09 over November) was not tracked; totals ran 4.6 low. The shift is applied to make2 and make3 in logit units for EVERY team (estimation._side_params,
`league['level_shift_make']`). Point-in-time: rows dated on/after `as_of` are never read."""
from __future__ import annotations

import datetime as dt

import numpy as np

MIN_WEIGHT = 150.0           # effective team-games required before the level is trusted (else shift 0, recorded)


def _d(x) -> dt.date:
    return dt.date.fromisoformat(str(x)[:10])


def ewma_ppp(rows: list[dict], as_of: str, half_life_days: float | None) -> tuple[float, float]:
    """(points per possession, effective team-game weight) over rows dated strictly before as_of. half_life None = plain expanding mean."""
    t0 = _d(as_of)
    num = den = w_tot = 0.0
    for r in rows:
        d = _d(r["date"])
        if d >= t0:
            continue
        w = 1.0 if half_life_days is None else 0.5 ** ((t0 - d).days / half_life_days)
        num += w * float(r["pts"]); den += w * float(r["poss"]); w_tot += w
    return (num / den if den else float("nan")), w_tot


def sim_league_ppp(cs, rules, shift: float, n_sims: int = 12000, seed: int = 17) -> float:
    """Points per possession of a league-only neutral simulation (no team effects, no epistemic noise) at a given make-logit shift."""
    import dataclasses
    import datetime as _dt

    from . import runner
    lg = dataclasses.replace(cs, teams={}, conf={}, conf_of={}, home={}, home_team={}, cov={}, hyper={},
                             league={**cs.league, "level_shift_make": float(shift)})
    day = (_dt.date.fromisoformat(cs.train_through) + _dt.timedelta(days=1)).isoformat()          # a pseudo game the day after train_through (PIT guard)
    now = _dt.datetime.fromisoformat(day + "T12:00:00+00:00")
    r = runner.simulate_game(lg, rules, "LEVEL_A", "LEVEL_B", n_sims=n_sims, seed=seed, cutoff=day + "T12:00:00+00:00", game_date_et=day,
                             epistemic=False, neutral=True, now=now)
    t = r["teams"]
    return float((t["home"]["points_per_possession"] + t["away"]["points_per_possession"]) / 2.0)


def calibrate_level(cs, rules, rows: list[dict], as_of: str, half_life_days: float | None, n_sims: int = 12000, probe: float = 0.03,
                    min_weight: float = MIN_WEIGHT) -> dict:
    """Shift s such that sim_league_ppp(cs, s) = trailing realised ppp (secant from a 0 / +probe pair; one correction step)."""
    target, w = ewma_ppp(rows, as_of, half_life_days)
    if not np.isfinite(target) or w < min_weight:
        return {"shift": 0.0, "target_ppp": target, "weight": w, "applied": False, "reason": f"effective weight {w:.0f} < {min_weight:.0f}"}
    p0 = sim_league_ppp(cs, rules, 0.0, n_sims); p1 = sim_league_ppp(cs, rules, probe, n_sims)
    slope = (p1 - p0) / probe
    s = (target - p0) / slope if slope > 0 else 0.0
    s = float(np.clip(s, -0.25, 0.25))
    p2 = sim_league_ppp(cs, rules, s, n_sims)
    if abs(p2 - target) > 0.004 and slope > 0:                         # one secant correction
        slope2 = (p2 - p0) / s if abs(s) > 1e-6 else slope
        s = float(np.clip(s + (target - p2) / (slope2 if slope2 > 0 else slope), -0.25, 0.25))
        p2 = sim_league_ppp(cs, rules, s, n_sims)
    return {"shift": s, "target_ppp": target, "sim_ppp_before": p0, "sim_ppp_after": p2, "slope": slope, "weight": w, "applied": True, "half_life_days": half_life_days}
