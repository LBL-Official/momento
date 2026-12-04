"""Ladder invariants (spec §4.3/§5/§8), checked independently of lcommon.ladder.check(): legal scores, monotone unders, spread/total reconcile, 31-29 fixture.
Paths are generated here (simulator-agnostic `paths_from_arrays`), so the checks do not depend on any simulator."""
from __future__ import annotations

import math

import numpy as np
import pytest

LD = pytest.importorskip("lcommon.ladder")
START = (31, 29)


def gen(n=40000, seed=7, start=START, mu=(36.0, 34.0), sd=7.5, ot_mean=(4.0, 4.0)):
    rng = np.random.default_rng(seed)
    rh = np.rint(rng.normal(mu[0] + 0, sd, n)).astype(np.int64).clip(0)
    ra = np.rint(rng.normal(mu[1] + 0, sd, n)).astype(np.int64).clip(0)
    tied = (start[0] + rh) == (start[1] + ra)
    oh = np.zeros(n, np.int64)
    oa = np.zeros(n, np.int64)
    while True:                                           # extra periods until the tie breaks
        t = ((start[0] + rh + oh) == (start[1] + ra + oa)) & tied
        if not t.any():
            break
        oh = oh + np.where(t, rng.poisson(ot_mean[0], n), 0)
        oa = oa + np.where(t, rng.poisson(ot_mean[1], n), 0)
    return LD.paths_from_arrays(start[0], start[1], rh, ra, oh, oa, poss_per_path=70.0, ppp=[1.0, 0.95])


STRIKES = [120.5, 130.5, 135.5, 140.0, 140.5, 144.5, 145.0, 150.5, 160.5]
SPREADS = [-6.5, -3.5, -3.0, 0.5, 3.5, 7.5]


@pytest.fixture(scope="module")
def lad():
    P = gen()
    return P, LD.ladder(P, 1200.0, 1200.0, STRIKES, SPREADS, [66.5, 72.5])


def test_scores_legal(lad):
    P, _ = lad
    H, A = P["H"], P["A"]
    assert H.dtype.kind == "i" and A.dtype.kind == "i"
    assert (H >= START[0]).all() and (A >= START[1]).all()
    assert (P["ot_h"] >= 0).all() and (P["ot_a"] >= 0).all()
    reg_h, reg_a = H - P["ot_h"], A - P["ot_a"]
    assert ((P["ot_h"] + P["ot_a"] > 0) <= (reg_h == reg_a)).all(), "OT points on a path that was not tied after regulation"
    assert (H != A).all(), "a path ends tied after overtime"


def test_totals_probabilities_sum_to_one_and_monotone(lad):
    _, L = lad
    rows = sorted(L["totals"], key=lambda r: r["strike"])
    for r in rows:
        assert abs(r["p_over"] + r["p_push"] + r["p_under"] - 1) < 1e-12
        assert 0 <= r["p_over"] <= 1 and 0 <= r["p_push"] <= 1 and 0 <= r["p_under"] <= 1
        assert r["p_push"] == 0 or float(r["strike"]).is_integer()
    for a, b in zip(rows, rows[1:]):
        assert b["p_over"] <= a["p_over"] + 1e-12 and b["p_under"] >= a["p_under"] - 1e-12
        # over(k) + push(k) is also monotone: P(total >= k)
        assert b["p_over"] + b["p_push"] <= a["p_over"] + a["p_push"] + 1e-12


def test_totals_match_direct_count(lad):
    P, L = lad
    tot = P["H"] + P["A"]
    for r in L["totals"]:
        assert r["p_over"] == pytest.approx(float((tot > r["strike"]).mean()))
        assert r["p_push"] == pytest.approx(float((tot == r["strike"]).mean()))
        reg = (P["H"] - P["ot_h"]) + (P["A"] - P["ot_a"])
        assert r["p_over_reg_only"] == pytest.approx(float((reg > r["strike"]).mean()))
        assert r["ot_contribution_to_over"] == pytest.approx(r["p_over"] - r["p_over_reg_only"]) and r["ot_contribution_to_over"] >= -1e-12
        assert r["additional_points_needed"] == math.floor(r["strike"]) + 1 - sum(START)
        assert 0 <= r["mc_se"] <= 0.5 / math.sqrt(P["n"]) + 1e-12


def test_spreads_reconcile_and_monotone(lad):
    P, L = lad
    d = P["H"] - P["A"]
    rows = sorted(L["spreads"], key=lambda r: r["home_line"])
    for r in rows:
        cover, push = float((d + r["home_line"] > 0).mean()), float((d + r["home_line"] == 0).mean())
        assert r["p_home_cover"] == pytest.approx(cover) and r["p_push"] == pytest.approx(push)
        assert r["p_push"] == 0 or float(r["home_line"]).is_integer()
    for a, b in zip(rows, rows[1:]):
        assert b["p_home_cover"] >= a["p_home_cover"] - 1e-12           # a more generous home line covers more often
    # a half-point-line at the origin: cover(+0.5) == P(home wins) because no path ties
    r = next(x for x in rows if x["home_line"] == 0.5)
    assert r["p_home_cover"] == pytest.approx(L["p_home"])


def test_winner_spread_total_share_one_path_set(lad):
    P, L = lad
    assert L["n_paths"] == P["n"]
    assert L["p_home"] == pytest.approx(float((P["H"] > P["A"]).mean()))
    assert L["p_ot"] == pytest.approx(float((P["n_ot"] > 0).mean()))
    assert (P["H"] + P["A"]).mean() == pytest.approx(P["H"].mean() + P["A"].mean())
    # team totals consistent with team scores
    for t in L["team_totals"]:
        x = P["H"] if t["team"] == "home" else P["A"]
        assert t["p_over"] == pytest.approx(float((x > t["strike"]).mean()))


def test_fixture_31_29_over_144_5():
    P = gen()
    r = LD.ladder(P, 1200.0, 1200.0, [144.5])["totals"][0]
    assert r["additional_points_needed"] == 85
    assert r["required_pts_per_remaining_reg_min"] == pytest.approx(4.25)
    assert r["observed_pts_per_min"] == pytest.approx(3.0)
    assert r["change_vs_observed"] == pytest.approx(0.41666666666, abs=1e-9)         # +41.7%


def test_remaining_points_incl_ot_ge_regulation(lad):
    _, L = lad
    R = L["remaining"]
    assert R["total_points_incl_ot"]["mean"] >= R["total_points_regulation"]["mean"] - 1e-12
    for q in ("q05", "q25", "q50", "q75", "q95"):
        assert R["total_points_incl_ot"][q] >= R["total_points_regulation"][q] - 1e-12
    qs = [R["total_points_regulation"][q] for q in ("q05", "q25", "q50", "q75", "q95")]
    assert qs == sorted(qs)


@pytest.mark.parametrize("bad", ["float", "negative", "ot_untied"])
def test_illegal_paths_are_rejected(bad):
    rh, ra = np.full(10, 30), np.full(10, 28)
    if bad == "float":
        with pytest.raises(ValueError):
            LD.paths_from_arrays(31, 29, rh.astype(float), ra.astype(float))
    elif bad == "negative":
        with pytest.raises(ValueError):
            LD.paths_from_arrays(31, 29, rh - 40, ra)
    else:
        with pytest.raises(ValueError):
            LD.paths_from_arrays(31, 29, rh, ra, np.full(10, 3), np.zeros(10, np.int64))


def test_path_tied_after_overtime_is_rejected():
    """A path tied after regulation whose OT points are 0-0 ends tied: not a legal final. KNOWN FAILURE if paths_from_arrays accepts it (no tie-break check)."""
    rh = np.array([30, 30, 31]); ra = np.array([32, 32, 29])         # 61-61 after regulation on the first two paths? 31+30=61, 29+32=61 -> tied
    with pytest.raises(ValueError):
        LD.paths_from_arrays(31, 29, rh, ra, np.zeros(3, np.int64), np.zeros(3, np.int64))


def test_mid_game_start_required_rate():
    """Media-timeout style snapshot: 14:57 elapsed 1503 s? use exact arithmetic: 45-47 after 1495 s, 905 s left in regulation."""
    P = gen(start=(45, 47), mu=(35.0, 33.0))
    r = LD.ladder(P, elapsed_s=1495.0, rem_reg_s=905.0, total_strikes=[150.5])["totals"][0]
    assert r["additional_points_needed"] == 150 + 1 - 92
    assert r["required_pts_per_remaining_reg_min"] == pytest.approx(59 / (905 / 60))
    assert r["observed_pts_per_min"] == pytest.approx(92 / (1495 / 60))
