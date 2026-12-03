"""Kernel: determinism, block regeneration, mechanics invariants, terminal-distribution exactness, foul/bonus flow."""
from __future__ import annotations

import numpy as np

from ncaab_machine.engine import StartState, simulate
from ncaab_machine.model import BASE_CLASS, provisional_table
from ncaab_machine.rules import provisional_2026_27

RULES = provisional_2026_27()


def _table():
    return provisional_table(RULES.max_possession_s())


def _dicts_equal(r1, r2) -> bool:
    for k in ("sim_id", "block", "home_final", "away_final", "periods", "n_ot", "n_poss", "lead_changes",
              "max_home_lead", "max_away_lead", "final_elapsed", "grid"):
        if not np.array_equal(getattr(r1, k), getattr(r2, k)):
            return False
    return True


def test_same_seed_bit_identical():
    t = _table()
    r1 = simulate(t, RULES, StartState(), seed=7, blocks=[0, 1, 2], n_total=600, block_size=200)
    r2 = simulate(t, RULES, StartState(), seed=7, blocks=[0, 1, 2], n_total=600, block_size=200)
    assert _dicts_equal(r1, r2)


def test_block_regeneration():
    """Any path regenerates exactly by re-running only its block (transfer-matrix row 1)."""
    t = _table()
    full = simulate(t, RULES, StartState(), seed=13, blocks=[0, 1, 2, 3], n_total=1000, block_size=250,
                    dur_scale=0.97, pace_sigma=0.02)
    one = simulate(t, RULES, StartState(), seed=13, blocks=[2], n_total=1000, block_size=250,
                   dur_scale=0.97, pace_sigma=0.02)
    m = full.block == 2
    assert np.array_equal(full.sim_id[m], one.sim_id)
    assert np.array_equal(full.home_final[m], one.home_final)
    assert np.array_equal(full.away_final[m], one.away_final)
    assert np.array_equal(full.grid[m], one.grid)


def test_mechanics_invariants():
    t = _table()
    r = simulate(t, RULES, StartState(), seed=3, blocks=[0, 1, 2, 3], n_total=1000, block_size=250)
    assert (r.home_final != r.away_final).all()                       # no final ties
    reg = r.n_ot == 0
    assert np.allclose(r.final_elapsed[reg], 2400.0)
    assert np.allclose(r.final_elapsed[~reg], 2400.0 + 300.0 * r.n_ot[~reg])
    assert (r.periods.sum(1)[:, 0] == r.home_final).all() and (r.periods.sum(1)[:, 1] == r.away_final).all()
    # plausible college possession counts under the provisional pace shape (no calibration here, wide bounds)
    per_team = r.n_poss[reg].mean() / 2
    assert 40 < per_team < 110
    # bonus flow: all three trip kinds occur over 1000 games
    assert r.diag["trips_shooting"] > 0 and r.diag["trips_one_and_one"] > 0 and r.diag["trips_two"] > 0
    assert r.diag["forced_end"] / max(r.acc["stats"]["poss"][0] + r.acc["stats"]["poss"][1], 1) < 0.01


def test_terminal_distribution_exact():
    """The simulated terminal outcome distribution equals the fitted one (matrix row 3: exact action solve)."""
    t = _table()
    want = t.terminal_probs(0, BASE_CLASS)
    assert np.allclose(want, t.t[0, BASE_CLASS], atol=1e-12)          # round trip of the solve
    r = simulate(t, RULES, StartState(), seed=5, blocks=list(range(8)), n_total=2000, block_size=250)
    st = r.acc["stats"]
    n_term = st["fga"][0] - st["oreb"][0] + st["ft_trips"][0] + st["tov"][0]
    got = np.array([(st["fga"][0] - st["oreb"][0]) / n_term, st["ft_trips"][0] / n_term, st["tov"][0] / n_term])
    assert np.abs(got - want).max() < 0.02                            # MC tolerance at ~70k possessions


def test_from_state_and_ot_handling():
    t = _table()
    s = StartState(period=2, clock=240.0, home_score=55, away_score=55, possession="home", arrow="away",
                   team_fouls={"home": 8, "away": 3}, period_scores={"home": [30], "away": [31]})
    r = simulate(t, RULES, s, seed=9, blocks=[0, 1], n_total=500, block_size=250)
    assert (r.home_final >= 55).all() and (r.away_final >= 55).all()
    assert (r.periods[:, 0, 0] == 30).all() and (r.periods[:, 0, 1] == 31).all()
    assert (r.n_ot > 0).any()                                          # tied late games reach OT sometimes
    assert (r.home_final != r.away_final).all()


def test_pace_shock_scales_spread_not_mean():
    t = _table()
    r0 = simulate(t, RULES, StartState(), seed=21, blocks=list(range(8)), n_total=2000, block_size=250, pace_sigma=0.0)
    r1 = simulate(t, RULES, StartState(), seed=21, blocks=list(range(8)), n_total=2000, block_size=250, pace_sigma=0.08)
    reg0, reg1 = r0.n_poss[r0.n_ot == 0], r1.n_poss[r1.n_ot == 0]
    assert abs(reg0.mean() - reg1.mean()) / reg0.mean() < 0.02        # E[1/psi] = 1 keeps the mean
    assert reg1.std() > reg0.std() * 1.2                              # spread widens
