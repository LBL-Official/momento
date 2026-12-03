"""Results contract: league tag, separated uncertainty, cover probs, absent (never zero-filled) player stats."""
from __future__ import annotations

import numpy as np

from ncaab_machine import estimation as EST, runner
from ncaab_machine.model import provisional_table
from ncaab_machine.rules import provisional_2026_27
from tests.test_estimation import synth_rows

RULES = provisional_2026_27()


def _run(epistemic=False, cs=None, n=2000):
    import datetime as dt
    table = None if cs is not None else provisional_table(RULES.max_possession_s(), jitter={"p_make2": 0.02})
    return runner.simulate_game(cs, RULES, "T00", "T01", n_sims=n, seed=17, table=table,
                                cutoff="2026-12-01T23:00:00+00:00", game_date_et="2026-12-01",
                                epistemic=epistemic, calibrate_clock=cs is not None,
                                spread_lines=[-3.5, -2.0, 2.5], total_lines=[140.5, 150.0],
                                now=dt.datetime(2026, 12, 2, tzinfo=dt.timezone.utc))   # after the cutoff -> retrospective


def test_contract_shape_and_league_tag():
    out = _run()
    assert out["contract"] == "ncaab-machine-results/0.1" and out["league"] == "ncaab"
    assert out["rules"]["status"] == "PROVISIONAL" and out["rules"]["version"].startswith("ncaab-rules")
    assert 0.0 < out["win"]["p_home"] < 1.0 and abs(out["win"]["p_home"] + out["win"]["p_away"] - 1) < 1e-12
    assert out["win"]["mc_se"]["p_home"] > 0
    assert out["provenance"]["classification"] == "retrospective_research"
    assert out["provenance"]["config_fingerprint"] and out["provenance"]["run_identity"]
    # periods are halves
    labels = [p["period"] for p in out["periods"]]
    assert labels[:2] == ["H1", "H2"]
    # player stats are ABSENT and declared, never zero-filled
    assert "player_dist" not in out and "players" not in out
    assert "rebounds" in out["not_modelled"]["stats"] or "player minutes" in out["not_modelled"]["stats"]


def test_cover_and_total_probs():
    out = _run()
    cov = {c["home_line"]: c for c in out["cover"]}
    assert set(cov) == {-3.5, -2.0, 2.5}
    # cover prob is monotone in the line (more favourable line -> higher cover prob)
    assert cov[2.5]["p_home_cover"] >= cov[-2.0]["p_home_cover"] >= cov[-3.5]["p_home_cover"]
    c = cov[-2.0]
    assert abs(c["p_home_cover"] + c["p_push"] + c["p_away_cover"] - 1) < 1e-9
    assert cov[-3.5]["p_push"] == 0.0                                  # half-point line never pushes
    tot = {t["total_line"]: t for t in out["totals"]}
    assert abs(tot[150.0]["p_over"] + tot[150.0]["p_push"] + tot[150.0]["p_under"] - 1) < 1e-9


def test_epistemic_sampling_widens_clustered_se():
    rows, _ = synth_rows(np.random.default_rng(7), n_teams=16, games_per_team=8)   # thin data -> big posterior sds
    cs = EST.fit(rows)
    base = _run(cs=cs, n=4000)
    epi = _run(epistemic=True, cs=cs, n=4000)
    assert epi["uncertainty"]["parameter_uncertainty"]["status"] == "sampled_per_block"
    assert base["uncertainty"]["parameter_uncertainty"]["status"] == "not_sampled"
    b0 = base["win"]["block_clustered_se"]["p_home"]
    b1 = epi["win"]["block_clustered_se"]["p_home"]
    assert b1 > b0                                                     # coefficient uncertainty shows up in the clusters


def test_pit_refusal_through_runner():
    rows, _ = synth_rows(np.random.default_rng(8))
    cs = EST.fit(rows)
    import pytest
    with pytest.raises(EST.EstimationError, match="not eligible"):
        runner.simulate_game(cs, RULES, "T00", "T01", n_sims=500, seed=1, cutoff="2026-11-20T23:00:00+00:00",
                             game_date_et=cs.train_through)            # game on the train_through date is refused
