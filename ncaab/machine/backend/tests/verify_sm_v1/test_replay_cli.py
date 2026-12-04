"""Replay CLI end to end on real games (spec §8): labels, determinism, cutoff, store write. Models run: M1 only, n_sims small. ~15 s per game."""
from __future__ import annotations

import datetime as dt

import pytest

from ncaab_machine import replay_cli, checkpoints as CP
from .common import CASES, STORE, needs_store

pytestmark = needs_store

GIDS = [CASES["overtime_1ot"], CASES["no_media_2h"], CASES["same_clock_media"]]


@pytest.fixture(scope="module")
def runs():
    return {g: replay_cli.replay_game(STORE, g, ["M1"], [], "event_time", 200) for g in GIDS}


def test_three_checkpoints_present_and_labelled(runs):
    for g, r in runs.items():
        assert set(r["snapshots"]) == set(CP.CHECKPOINTS)
        assert r["basis"] == "event_time" and all(s["basis"] == "event_time" for s in r["snapshots"].values())
        assert r["snapshots"]["halftime"]["status"] == "ok"
    assert runs[CASES["no_media_2h"]]["snapshots"]["media_2h"]["status"] == "unavailable"
    assert runs[CASES["no_media_2h"]]["snapshots"]["media_2h"]["inferred_candidate"]["kind"] == "inferred"


def test_pregame_cutoff_is_tip_minus_12h_and_inputs_precede_it(runs):
    for g, r in runs.items():
        tip = dt.datetime.fromisoformat(r["game"]["tip"])
        cut = dt.datetime.fromisoformat(r["cutoff"])
        assert tip - cut == dt.timedelta(hours=12)
        ts = r["snapshots"]["pregame"]["decision"]["inputs_ts"]
        if ts.get("availability_known_through_ns"):
            assert ts["availability_known_through_ns"] <= cut.timestamp() * 1e9
        for m, tt in (ts.get("coefficient_train_through") or {}).items():
            if tt:
                assert dt.date.fromisoformat(str(tt)[:10]) < dt.date.fromisoformat(r["game"]["date_et"]), (g, m, tt)


def test_replay_is_deterministic():
    g = GIDS[0]
    a = replay_cli.replay_game(STORE, g, ["M1"], [], "event_time", 200)
    b = replay_cli.replay_game(STORE, g, ["M1"], [], "event_time", 200)
    assert {k: v["sha256"] for k, v in a["snapshots"].items()} == {k: v["sha256"] for k, v in b["snapshots"].items()}
    assert a["forecasts"]["M1"].get("p_home") == b["forecasts"]["M1"].get("p_home")


def test_halftime_score_in_report_equals_independent_state(runs):
    for g in GIDS:
        game, plays = __import__("tests.verify_sm_v1.common", fromlist=["load"]).load(g)
        P, _ = CP.dedup_order(plays)
        i = CP.identify(P)["halftime"]["index"]
        s = runs[g]["snapshots"]["halftime"]
        assert (s["score"]["home"], s["score"]["away"]) == (P[i]["home_score"], P[i]["away_score"])


def test_receipt_basis_run_labelled():
    r = replay_cli.replay_game(STORE, GIDS[2], ["M1"], [], "receipt_time_reconstructed", 200)
    assert all(s["basis"] == "receipt_time_reconstructed" and s["pit_basis"] == "reconstructed" for s in r["snapshots"].values())


def test_save_writes_immutable_originals_and_replay_matches_store(tmp_path):
    g = GIDS[0]
    r1 = replay_cli.replay_game(STORE, g, ["M1"], [], "event_time", 200, save=True, data_dir=tmp_path)
    from ncaab_machine.prediction_store import PredictionStore
    ps = PredictionStore(tmp_path)
    rec = ps.get(g, "pregame", "pregame", "M1")
    assert rec and rec["snapshot_sha256"] == r1["snapshots"]["pregame"]["sha256"]
    assert rec["payload"]["p_home"] == r1["forecasts"]["M1"]["p_home"]
    first = ps.path.read_bytes()
    replay_cli.replay_game(STORE, g, ["M1"], [], "event_time", 200, save=True, data_dir=tmp_path)       # re-run: new version only
    assert ps.path.read_bytes().startswith(first)
    assert ps.get(g, "pregame", "pregame", "M1")["id"] == rec["id"] and ps.verify()["ok"]
