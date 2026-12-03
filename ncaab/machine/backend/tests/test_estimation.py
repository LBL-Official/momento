"""Estimation: synthetic-data parameter recovery, hierarchical shrinkage, season rule and PIT guards."""
from __future__ import annotations

import numpy as np
import pytest

from ncaab_machine import estimation as EST
from ncaab_machine.rules import provisional_2026_27

RULES = provisional_2026_27()


def synth_rows(rng: np.random.Generator, n_teams: int = 20, games_per_team: int = 12, season: str = "2026-27") -> tuple[list[dict], dict]:
    """Team-game rows generated from known team effects; returns (rows, truth)."""
    teams = [f"T{i:02d}" for i in range(n_teams)]
    truth = {t: {"make2": rng.normal(0, 0.12), "make3": rng.normal(0, 0.10), "pace_rel": float(np.exp(rng.normal(0, 0.05)))} for t in teams}
    league = {"make2": 0.50, "make3": 0.345, "pace": 68.0}
    rows = []
    day = 0
    for rep in range(games_per_team // 2):
        order = rng.permutation(n_teams)
        for i in range(0, n_teams - 1, 2):
            a, b = teams[order[i]], teams[order[i + 1]]
            day += 1
            date = f"2026-11-{min(day, 28):02d}"
            for t, o in ((a, b), (b, a)):
                poss = max(int(rng.normal(league["pace"] * truth[t]["pace_rel"], 3)), 40)
                fga = int(poss * 0.715)
                fg3a = int(fga * 0.40)
                fg2a = fga - fg3a
                p2 = 1 / (1 + np.exp(-(np.log(0.5 / 0.5) + np.log(league["make2"] / (1 - league["make2"])) + truth[t]["make2"])))
                p3 = 1 / (1 + np.exp(-(np.log(league["make3"] / (1 - league["make3"])) + truth[t]["make3"])))
                fg2m = int(rng.binomial(fg2a, p2))
                fg3m = int(rng.binomial(fg3a, p3))
                trips = int(poss * 0.125)
                fta = trips * 2
                ftm = int(rng.binomial(fta, 0.71))
                miss = fga - fg2m - fg3m
                rows.append({"date": date, "season": season, "team": t, "opp": o, "home": t == a, "poss": poss,
                             "fg2a": fg2a, "fg2m": fg2m, "fg3a": fg3a, "fg3m": fg3m, "fta": fta, "ftm": ftm,
                             "ft_trips": trips, "tov": int(poss * 0.16), "oreb_cont": int(miss * 0.28)})
    return rows, truth


def test_recovery_and_shrinkage():
    rng = np.random.default_rng(0)
    rows, truth = synth_rows(rng, n_teams=24, games_per_team=16)
    cs = EST.fit(rows)
    assert cs.status == "FITTED" and cs.fingerprint
    # league means recovered
    assert abs(cs.league["make2"] - 0.50) < 0.02 and abs(cs.league["make3"] - 0.345) < 0.02
    assert abs(cs.league["pace_per_reg"] - 68.0) < 2.5
    # team offensive make2 offsets correlate with truth and are SHRUNK (|estimate| <= |truth| on average)
    est = np.array([cs.teams[t]["off"]["make2"][0] for t in truth])
    tru = np.array([truth[t]["make2"] for t in truth])
    assert np.corrcoef(est, tru)[0, 1] > 0.5
    assert np.abs(est).mean() < np.abs(tru).mean() * 1.05             # hierarchical prior: no inflation of extremes
    # pace relatives recovered
    pr = np.array([cs.teams[t]["pace_rel"][0] for t in truth])
    pt = np.array([truth[t]["pace_rel"] for t in truth])
    assert np.corrcoef(pr, pt)[0, 1] > 0.6
    # posterior sds exist and are positive (epistemic sampling input)
    assert all(cs.teams[t]["off"]["make2"][1] > 0 for t in truth)


def test_season_rule():
    rng = np.random.default_rng(1)
    rows, _ = synth_rows(rng, season="2025-26")
    with pytest.raises(EST.EstimationError, match="standing rule"):
        EST.fit(rows)                                                  # earlier seasons never train
    cs = EST.fit(rows, infrastructure_validation=True)
    assert cs.status == "NOT_FOR_FORECASTS"


def test_pit_guards():
    rng = np.random.default_rng(2)
    rows, _ = synth_rows(rng)
    with pytest.raises(EST.EstimationError, match="point-in-time"):
        EST.fit(rows, train_through="2026-11-05")                     # rows after train_through refused
    cs = EST.fit(rows)
    ok, why = EST.check_eligible(cs, game_date_et=cs.train_through, cutoff_date_et="2027-01-01")
    assert not ok and "must precede" in why                           # same-day leak refused (matrix row 19)
    ok, _ = EST.check_eligible(cs, game_date_et="2027-01-02", cutoff_date_et="2027-01-02")
    assert ok


def test_game_table_and_epistemic_draw():
    rng = np.random.default_rng(3)
    rows, _ = synth_rows(rng)
    cs = EST.fit(rows)
    t0 = EST.game_table(cs, "T00", "T01", RULES.max_possession_s())
    t1 = EST.game_table(cs, "T00", "T01", RULES.max_possession_s(), rng=np.random.default_rng(42))
    t2 = EST.game_table(cs, "T00", "T01", RULES.max_possession_s(), rng=np.random.default_rng(42))
    assert not np.allclose(t0.pm, t1.pm)                              # a draw perturbs the point estimates
    assert np.allclose(t1.pm, t2.pm)                                  # deterministically per stream
    assert t0.provenance["status"] == "FITTED" and t1.provenance["epistemic_draw"]
