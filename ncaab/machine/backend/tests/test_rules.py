"""Rules interface: provisional 2026-27 values + the swap test (the kernel reads mechanics ONLY via RulesEngine)."""
from __future__ import annotations

import numpy as np

from ncaab_machine.engine import StartState, simulate
from ncaab_machine.model import provisional_table
from ncaab_machine.rules import PROVISIONAL, ConfigRules, provisional_2026_27


def test_provisional_2026_27_values():
    r = provisional_2026_27()
    assert r.status == PROVISIONAL and r.league == "ncaab" and r.season == "2026-27"
    assert r.n_regulation_periods == 2 and r.period_length_s(1) == 1200.0 and r.period_length_s(3) == 300.0
    assert r.regulation_end_s() == 2400.0
    # bonus: one-and-one at 7-9, two from 10; pre-bonus trips are shooting fouls
    assert r.trip_kind(6) == "shooting" and r.trip_kind(7) == "one_and_one" and r.trip_kind(9) == "one_and_one" and r.trip_kind(10) == "two"
    # fouls reset at the half, carry into OT; OT opens with a jump ball; arrow to the jump loser
    assert r.team_fouls_reset(2) is True and r.team_fouls_reset(3) is False
    assert r.period_start_possession(1) == "jump" and r.period_start_possession(2) == "arrow" and r.period_start_possession(3) == "jump"
    assert r.arrow_after_jump(0) == 1 and r.foul_out_limit() == 5
    assert r.max_possession_s() == 35.0


def quarters_fake() -> ConfigRules:
    """A deliberately different league (quarters, no one-and-one, 5-foul double bonus per quarter, arrow OT) used to
    prove the kernel carries no NCAA/NBA constants of its own."""
    return ConfigRules(league="fakeq", season="x", rules_version="fake-quarters/1", status="test",
                       n_regulation_periods=4, regulation_period_s=600.0, ot_period_s=240.0,
                       bonus_one_and_one_from=99, bonus_two_from=5, one_and_one_exists=False,
                       fouls_reset_each_regulation_period=True, fouls_carry_into_ot=False, ot_opens_with="arrow")


def test_rules_swap():
    """The SAME kernel + model under swapped rules: different period structure, regulation end and trip typing."""
    ncaa = provisional_2026_27()
    fake = quarters_fake()
    out = {}
    for rules in (ncaa, fake):
        table = provisional_table(rules.max_possession_s())
        r = simulate(table, rules, StartState(), seed=11, blocks=[0, 1], n_total=400, block_size=200)
        reg = r.n_ot == 0
        assert reg.any()
        out[rules.league] = r
        # regulation games end exactly at the rules' regulation end
        assert np.allclose(r.final_elapsed[reg], rules.regulation_end_s())
        # period score slots beyond the rules' regulation count are zero for regulation games
        nr = rules.n_regulation_periods
        assert (r.periods[reg][:, nr:, :] == 0).all()
        assert (r.periods[reg][:, :nr, :].sum(axis=(1, 2)) == (r.home_final + r.away_final)[reg]).all()
        # no ties ever
        assert (r.home_final != r.away_final).all()
    # one-and-one trips exist under NCAA rules and are impossible under the fake rules
    assert out["ncaab"].diag["trips_one_and_one"] > 0
    assert out["fakeq"].diag["trips_one_and_one"] == 0
    assert out["fakeq"].diag["trips_two"] > 0
    # the two leagues produce different game lengths (2400 vs 2400 would alias; fake is 4 x 600 = 2400 too,
    # so distinguish by period structure instead: fake fills 4 regulation slots, NCAA fills 2)
    assert (out["ncaab"].periods[:, 1, :].sum() > 0) and (out["ncaab"].periods[:, 2, :].sum() == out["ncaab"].periods[out["ncaab"].n_ot > 0, 2, :].sum())
    assert out["fakeq"].periods[:, 3, :].sum() > 0


def test_no_nba_constants_in_kernel():
    """Static guard: the NCAAB kernel contains no NBA literals (720 s quarters, 2880 s regulation, 40 s duration cap)."""
    import inspect

    import ncaab_machine.engine as E
    src = inspect.getsource(E)
    for lit in ("720.0", "2880.0", "40.5", "40.0"):
        assert lit not in src, f"NBA literal {lit} leaked into the NCAAB kernel"
