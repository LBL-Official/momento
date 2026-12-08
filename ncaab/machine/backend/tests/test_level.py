"""Release 1.4.0: trailing league scoring level (point-in-time, exponential weights, kernel calibration)."""
from __future__ import annotations

import numpy as np

from ncaab_machine import level as LV, releases as R


def rows_with_trend(n_days=14, per_day=20, p0=1.00, p1=1.15):
    rows = []
    for d in range(n_days):
        ppp = p0 + (p1 - p0) * d / (n_days - 1)
        for g in range(per_day):
            rows.append({"date": f"2026-11-{d + 1:02d}", "pts": ppp * 70.0, "poss": 70.0})
    return rows


def test_ewma_is_point_in_time_and_tracks_a_trend():
    rows = rows_with_trend()
    f_short, w = LV.ewma_ppp(rows, "2026-11-15", 2.0)
    f_exp, _ = LV.ewma_ppp(rows, "2026-11-15", None)
    assert f_short > f_exp > 1.0 and f_short > 1.12 and w > 20          # a short half-life tracks the rise, the expanding mean lags
    assert LV.ewma_ppp(rows, "2026-11-05", 2.0)[0] < 1.06                # only rows before 11-05 are read
    changed = [dict(r, pts=r["pts"] + 50) if r["date"] >= "2026-11-10" else r for r in rows]
    assert LV.ewma_ppp(changed, "2026-11-10", 2.0) == LV.ewma_ppp(rows, "2026-11-10", 2.0)


def test_release_1_4_0_pins_a_level_and_leaves_1_1_0_structure():
    s = R.load("ncaab-machine-mcs1/1.4.0")
    lv = s["settings"]["level"]
    assert lv["half_life_days"] == 2.0 and "state_classes" not in s["settings"] and s["supersedes"] == "ncaab-machine-mcs1/1.1.0"
    assert R.check_constants_consistent(s) == [] and s["settings"]["hyper"] == R.load("ncaab-machine-mcs1/1.1.0")["settings"]["hyper"]


def test_calibration_hits_the_trailing_level_and_shifts_every_team():
    from tests.test_v1_home_away import synth
    import copy
    s = copy.deepcopy(R.load("ncaab-machine-mcs1/1.4.0")); s["settings"]["level"]["min_effective_team_games"] = 20     # small synthetic sample
    rows, _ = synth(np.random.default_rng(7), games=900)
    for r in rows:                                     # attach the fields the level reads, with a target above the model's level
        r["pts"] = 1.06 * 70.0; r["poss"] = 70.0
    cs = R.fit_for_release(s, rows)
    info = cs.league["level_info"]
    assert info["applied"] == 1.0 and abs(info["sim_ppp_after"] - info["target_ppp"]) < 0.01 and cs.league["level_shift_make"] > 0
    from ncaab_machine import estimation as EST
    base = cs.league["level_shift_make"]
    p_with = EST._side_params(cs, "T00", "T01").pm[0, 0]
    cs.league["level_shift_make"] = 0.0
    assert p_with > EST._side_params(cs, "T00", "T01").pm[0, 0]; cs.league["level_shift_make"] = base
