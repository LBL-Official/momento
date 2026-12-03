"""Canonical ncaab/rules adapter: agrees with the provisional config on every kernel-facing query, and the kernel
runs under it unchanged (the real swap)."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[4]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))                     # for `ncaab.rules`

from ncaab_machine.engine import StartState, simulate
from ncaab_machine.model import provisional_table
from ncaab_machine.rules import CanonicalRulesAdapter, provisional_2026_27

pytest.importorskip("yaml", reason="canonical ncaab/rules needs pyyaml")
pytest.importorskip("ncaab.rules", reason="canonical ncaab/rules not present")


def test_adapter_matches_provisional_on_kernel_queries():
    a = CanonicalRulesAdapter("2026-27")
    p = provisional_2026_27()
    assert a.status != "PROVISIONAL" and a.season == p.season
    assert a.n_regulation_periods == p.n_regulation_periods == 2
    for period in (1, 2, 3, 4):
        assert a.period_length_s(period) == p.period_length_s(period)
        assert a.period_start_possession(period) == p.period_start_possession(period)
        assert a.team_fouls_reset(period) == p.team_fouls_reset(period)
    assert a.regulation_end_s() == p.regulation_end_s() == 2400.0
    assert a.max_possession_s() == p.max_possession_s() == 35.0
    for fouls in range(1, 14):
        assert a.trip_kind(fouls) == p.trip_kind(fouls), fouls
    assert a.arrow_after_jump(0) == 1 and a.arrow_after_jump(1) == 0
    assert a.foul_out_limit() == p.foul_out_limit() == 5


def test_kernel_runs_bit_identically_under_the_adapter():
    """Same seed, same table: the canonical adapter and the provisional config produce identical paths, because
    every kernel-facing value agrees. This is the real rules swap the scaffold promised."""
    a, p = CanonicalRulesAdapter("2026-27"), provisional_2026_27()
    t = provisional_table(p.max_possession_s())
    r_a = simulate(t, a, StartState(), seed=31, blocks=[0, 1], n_total=400, block_size=200)
    r_p = simulate(t, p, StartState(), seed=31, blocks=[0, 1], n_total=400, block_size=200)
    assert np.array_equal(r_a.home_final, r_p.home_final)
    assert np.array_equal(r_a.away_final, r_p.away_final)
    assert np.array_equal(r_a.grid, r_p.grid)
    assert r_a.diag == r_p.diag
