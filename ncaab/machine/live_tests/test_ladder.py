import math, numpy as np
from lcommon import ladder as LD
from lcommon.interface import METHODS
from lcommon.providers import _backend, M1Engine
import l1
from helpers import *


def engine_contract():
    _backend()
    from ncaab_machine import model as MD, rules as RU
    rules = RU.active_rules()
    k = contract(margin=1.0, total=146.0)
    k.engine = M1Engine(MD.provisional_table(rules.max_possession_s()), rules, 1.0, 0.0, 250, "fp", rules.max_possession_s())
    return k


def half_snap(h=31, a=29):
    st = state(period=2, clock=1200.0, home=h, away=a, possession=1, tf=(0, 0))
    st.stoppage = "END_PERIOD"
    return snap(st, engine_contract())


def paths(S=3000):
    s = half_snap()
    res = l1.method.run_paths(s, S)
    return s, LD.paths_from_result(res, 31, 29)


def test_fixture_arithmetic_31_29_over_144_5():
    s, P = paths(1000)
    lad = LD.ladder(P, elapsed_s=1200.0, rem_reg_s=1200.0, total_strikes=[144.5])
    r = lad["totals"][0]
    assert r["additional_points_needed"] == 85 and abs(r["required_pts_per_remaining_reg_min"] - 4.25) < 1e-12
    assert abs(r["observed_pts_per_min"] - 3.0) < 1e-12 and abs(r["change_vs_observed"] - 0.41666666) < 1e-6


def test_checks_pass_and_monotone_and_ot_from_same_paths():
    s, P = paths()
    lad = LD.ladder(P, 1200.0, 1200.0, [125.5, 135.5, 140.5, 145.5, 150.5, 160.5], spread_lines=[-3.5, 0.5, 4.5], team_total_strikes=[70.5])
    assert all(v for v in lad["checks"].values() if v is not None), lad["checks"]
    unders = [r["p_under"] for r in lad["totals"]]
    assert unders == sorted(unders)
    for r in lad["totals"]:
        assert r["p_over"] >= r["p_over_reg_only"] - 1e-12 and r["ot_contribution_to_over"] >= 0 and 0 < r["mc_se"] < 0.02 or r["p_over"] in (0.0, 1.0)
    assert lad["remaining"]["possessions_mean"] > 20 and lad["p_ot"] > 0
    assert lad["remaining"]["total_points_incl_ot"]["mean"] >= lad["remaining"]["total_points_regulation"]["mean"]


def test_reproducible_same_seed():
    _, P1 = paths(500)
    _, P2 = paths(500)
    assert (P1["H"] == P2["H"]).all() and (P1["A"] == P2["A"]).all()


def test_ladder_accepts_any_simulators_paths_and_rejects_illegal():
    import pytest
    rng = np.random.default_rng(1)
    rh, ra = rng.integers(25, 50, 2000), rng.integers(25, 50, 2000)
    tie = (31 + rh) == (29 + ra)
    oh, oa = np.where(tie, 6, 0), np.where(tie, 4, 0)
    P = LD.paths_from_arrays(31, 29, rh, ra, oh, oa, poss_per_path=65.0, ppp=[1.05, 1.0])
    lad = LD.ladder(P, 1200.0, 1200.0, [130.5, 145.5, 150.5])
    assert all(v for v in lad["checks"].values() if v is not None)
    with pytest.raises(ValueError):
        LD.paths_from_arrays(31, 29, rh.astype(float), ra, oh, oa)
    with pytest.raises(ValueError):
        LD.paths_from_arrays(31, 29, -rh, ra, oh, oa)
    with pytest.raises(ValueError):
        LD.paths_from_arrays(31, 29, np.full(3, 40), np.full(3, 38), ot_home=np.array([5, 5, 5]), ot_away=np.array([3, 3, 3]))


def test_paths_from_sim_output_shape():
    rng = np.random.default_rng(2)
    hr, ar = 31 + rng.integers(25, 50, 1000), 29 + rng.integers(25, 50, 1000)
    tie = hr == ar
    P = {"home_reg": hr, "away_reg": ar, "home_final": hr + np.where(tie, 7, 0), "away_final": ar + np.where(tie, 5, 0)}
    lad = LD.ladder(LD.paths_from_sim(P, 31, 29), 1200.0, 1200.0, [140.5, 150.5])
    assert all(v for v in lad["checks"].values() if v is not None) and lad["p_ot"] == tie.mean()
