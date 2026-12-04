"""Reconcile replayed state, play-derived box stats and minutes against the stored box scores for EVERY finished 2026-27 game (spec §8).
Each assertion is exact or has an explicit documented tolerance; a failure prints the denominator and the game ids. The table with explanations is
docs/SM_V1_VERIFICATION.md."""
from __future__ import annotations

import pytest

from .common import needs_store, SEASON

pytestmark = needs_store


@pytest.fixture(scope="module")
def R():
    from . import recon
    return list(recon.rows(SEASON))


def fails(R, pred):
    return [r["gid"] for r in R if pred(r)]


def report(name, bad, R):
    return f"{name}: {len(bad)}/{len(R)} games {bad[:20]}"


def test_denominator(R):
    assert len(R) >= 1600


def test_no_duplicate_play_ids_or_clock_rises(R):
    assert not fails(R, lambda r: r["dups"] or r["clock_viol"])


def test_box_points_equal_games_table(R):
    bad = fails(R, lambda r: (r["box_pts_home"], r["box_pts_away"]) != (r["games_home"], r["games_away"]))
    assert not bad, report("box points != games", bad, R)


def test_replayed_final_score_equals_games_table(R):
    bad = fails(R, lambda r: (r["builder_home"], r["builder_away"]) != (r["games_home"], r["games_away"]))
    assert not bad, report("replayed final != games", bad, R)


def test_last_play_score_equals_games_table(R):
    bad = fails(R, lambda r: (r["last_home"], r["last_away"]) != (r["games_home"], r["games_away"]))
    assert not bad, report("last play score != games", bad, R)


def test_scoring_plays_sum_to_games_table(R):
    bad = fails(R, lambda r: (r["scoring_sum_home"], r["scoring_sum_away"]) != (r["games_home"], r["games_away"]))
    assert not bad, report("sum of scoring plays != games", bad, R)


def test_every_game_ends_with_end_game(R):
    bad = fails(R, lambda r: r["last_type"] != "End Game")
    assert not bad, report("last play is not End Game", bad, R)


def test_replayed_period_equals_games_periods(R):
    assert not fails(R, lambda r: r["builder_period"] != r["periods"])


@pytest.mark.parametrize("k", ["fga", "fta", "oreb", "tov"])
def test_play_counts_equal_box_counts(R, k):
    bad = fails(R, lambda r: any(r[f"{k}_{s}_box"] is not None and r[f"{k}_{s}_play"] != r[f"{k}_{s}_box"] for s in ("home", "away")))
    assert not bad, report(f"play-derived {k} != box", bad, R)


def test_personal_plus_technical_fouls_equal_box_pf(R):
    """ESPN's team `pf` = PersonalFoul rows + Technical Foul rows (3184 of 3270 team-games with a box pf match this way; PersonalFoul alone matches 2845)."""
    bad = fails(R, lambda r: any(r[f"pf_{s}_box"] is not None and r[f"pf_{s}_play"] + r[f"tf_{s}_play"] != r[f"pf_{s}_box"] for s in ("home", "away")))
    assert not bad, report("PersonalFoul + Technical Foul rows != box pf", bad, R)


def test_player_minutes_within_rounding_band(R):
    """ESPN publishes whole minutes per player, so a team sum can drift by a few; the band is +-3 (observed bulk)."""
    bad = fails(R, lambda r: any(r[f"minutes_{s}"] is None or abs(r[f"minutes_{s}"] - (200 + 25 * r["ot"])) > 3 for s in ("home", "away")))
    assert not bad, report("team minutes outside +-3 of 200 + 25*OT", bad, R)


def test_no_null_minutes_for_players_who_played(R):
    bad = fails(R, lambda r: (r["minutes_null_home"] or 0) + (r["minutes_null_away"] or 0) > 0)
    assert not bad, report("player rows with null minutes and not DNP", bad, R)


def test_replayed_possessions_within_10pct_of_box_formula(R):
    """Replay possessions are approximate by construction (events.py); box FGA-OREB+TOV+0.475 FTA is itself an estimate. Tolerance: 10%."""
    ok = [r for r in R if r["poss_box"]]
    bad = [r["gid"] for r in ok if abs(r["poss_replay"] / r["poss_box"] - 1) > 0.10]
    assert len(bad) / len(ok) <= 0.01, f"{len(bad)}/{len(ok)} games outside +-10% {bad[:20]}"


def test_replayed_player_fouls_equal_foul_rows(R):
    bad = fails(R, lambda r: r["pf_replay_players"] != r["pf_home_play"] + r["pf_away_play"])
    assert not bad, report("sum(player_fouls) != PersonalFoul rows with a team in the game", bad, R)


def test_supervisor_reconcile_runs_on_a_small_slice():
    """checkpoints.reconcile() is the supervisor's own reconciliation entry point. KNOWN FAILURE: it iterates a DuckDB connection (`for r in cur`), so it raises
    TypeError on its first call (checkpoints.py line ~266)."""
    from ncaab_machine import checkpoints as CP
    from .common import DB
    rows = list(CP.reconcile(DB, SEASON, limit=3))
    assert len(rows) == 3 and all("final_replay_vs_games" in r for r in rows)
