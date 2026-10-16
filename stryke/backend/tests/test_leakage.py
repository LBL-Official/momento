"""Leakage detection tests (Phase II historical expansion) on a temp store of real games.

future-game mutation: altering a later game's shots must not change an earlier-cutoff prediction (same bundle, seed)
future-lineup: altering a later game's starters must not change an earlier pregame lineup projection
future-shot: altering a later shot result must not change earlier shot probabilities
future-model: a bundle trained past the cutoff is rejected by the inference service
season-average contamination: a cutoff feature equals the value computed from pre-cutoff games only
revision-time / strict mode: a game without a known finalization time is excluded under strict mode
cross-season: a prior bundle from a later season is never used for an earlier cutoff
lineup hindsight: eventual starters are stored as targets, not inserted into the pregame projection
"""
from __future__ import annotations

import datetime as dt
import json

import pytest

from stryke.ingest import raw
from stryke.metrics.scope import Scope
from stryke.reconstruct import game as recon
from stryke.store import db

SEASON, STYPE = "2025-26", "regular"


def _ingest(gids):
    res = []
    for gid in gids:
        box, acts, prov = raw.load_game(gid, fetch=False)
        r = recon.build(gid, acts, box)
        r["provenance"] = prov
        res.append(r)
    db.upsert_results(res)


@pytest.fixture(scope="module")
def hist_store():
    gids = sorted(g for g in raw.local_gids(SEASON) if g.startswith("00225"))
    if len(gids) < 80:
        pytest.skip("sibling raw archive not present")
    _ingest(gids[:70])
    dates = db.q("SELECT gid, date, tip FROM games ORDER BY date, gid")
    mid = dates[40]
    cutoff = dt.datetime.combine(mid["date"], dt.time(0, 0), tzinfo=dt.timezone.utc)
    return {"gids": [d["gid"] for d in dates], "cutoff": cutoff, "later": [d["gid"] for d in dates if d["date"] >= mid["date"]], "earlier": [d["gid"] for d in dates if d["date"] < mid["date"]]}


def _predict(scope_cut: Scope, bid: str, state: dict) -> str:
    from stryke.models import machine
    r = machine.infer(scope_cut, [state], bundle_id=bid, cutoff=scope_cut.as_of.isoformat())
    return json.dumps(r["results"][0], sort_keys=True, default=str)


def test_cutoff_bundle_and_future_game_mutation(hist_store):
    from stryke.models import service
    sc = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"])
    meta = service.fit(sc, publish=True)
    assert meta["train_through"] < hist_store["cutoff"].date().isoformat()
    assert meta["lineage"]["games"]["n"] == len(hist_store["earlier"])
    bid = meta["bundle_id"]
    seg = db.q("SELECT home_lineup, away_lineup FROM segments WHERE gid = ? AND home_n = 5 AND away_n = 5 LIMIT 1", [hist_store["earlier"][-1]])[0]
    state = {"id": "s", "off": [int(x) for x in seg["home_lineup"].split("-")], "def": [int(x) for x in seg["away_lineup"].split("-")], "period": 2, "clock_rem": 300, "score_diff": 2}
    before = _predict(sc, bid, state)
    # mutate a FUTURE game: flip every shot result and triple the points of a later game
    g_future = hist_store["later"][-1]
    db.connect().execute("UPDATE shots SET made = NOT made, pts = CASE WHEN NOT made THEN 3 ELSE 0 END WHERE gid = ?", [g_future])
    db.connect().execute("UPDATE player_game SET pts = pts * 3, fga = fga + 5 WHERE gid = ?", [g_future])
    with service._lock:
        service._loaded.clear()
    after = _predict(sc, bid, state)
    assert before == after
    # and a bundle refit through the same cutoff is identical (the mutated game is after the cutoff)
    meta2 = service.fit(sc, publish=False)
    b1 = service.load(sc, bundle_id=bid)
    b2 = service.load(sc, bundle_id=meta2["bundle_id"])
    import numpy as np
    assert np.allclose(b1["make"].beta, b2["make"].beta, atol=1e-6) and np.allclose(b1["make"].delta, b2["make"].delta, atol=1e-6)
    assert b1["make"].offsets.keys() == b2["make"].offsets.keys() and all(abs(b1["make"].offsets[k] - b2["make"].offsets[k]) < 1e-6 for k in b1["make"].offsets)
    assert b1["usage"].u.keys() == b2["usage"].u.keys() and all(abs(b1["usage"].u[k] - b2["usage"].u[k]) < 1e-5 for k in b1["usage"].u)
    assert np.allclose(b1["usage"].beta, b2["usage"].beta, atol=1e-5)
    assert b1["meta"]["lineage"]["games"]["n"] == b2["meta"]["lineage"]["games"]["n"]
    hist_store["bid"] = bid
    hist_store["state"] = state


def test_future_lineup_mutation_does_not_change_pregame_projection(hist_store):
    from stryke.lineup import engine
    g_future = hist_store["later"][-1]
    team = db.q("SELECT home FROM games WHERE gid = ?", [g_future])[0]["home"]
    sc = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"])
    before = json.dumps(engine.project(sc, team)["starters"], sort_keys=True, default=str)
    db.connect().execute("UPDATE player_game SET starter = NOT starter WHERE gid = ? AND team = ?", [g_future, team])
    after = json.dumps(engine.project(sc, team)["starters"], sort_keys=True, default=str)
    assert before == after


def test_future_model_is_rejected(hist_store):
    from stryke.models import machine, service
    sc_full = Scope(season=SEASON, stype=STYPE)
    meta = service.fit(sc_full, publish=False)        # trained through the last stored game (after the cutoff)
    sc = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"])
    with pytest.raises(machine.CutoffViolation):
        machine.infer(sc, [hist_store["state"]], bundle_id=meta["bundle_id"], cutoff=hist_store["cutoff"].isoformat())
    # retrospective mode is allowed but labelled
    r = machine.infer(sc, [hist_store["state"]], bundle_id=meta["bundle_id"], cutoff=hist_store["cutoff"].isoformat(), retrospective=True)
    assert r["retrospective"] is True
    # unpinned historical inference picks an eligible bundle
    r2 = machine.infer(sc, [hist_store["state"]], cutoff=hist_store["cutoff"].isoformat())
    assert r2["bundle_id"] == hist_store["bid"] or r2["train_through"] < hist_store["cutoff"].date().isoformat()


def test_season_average_contamination(hist_store):
    from stryke.metrics import players
    pid = db.q("SELECT pid FROM player_game WHERE gid = ? AND min > 20 LIMIT 1", [hist_store["earlier"][0]])[0]["pid"]
    sc_cut = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"])
    sc_full = Scope(season=SEASON, stype=STYPE)
    cut = players.player_summary(sc_cut, pid)
    full = players.player_summary(sc_full, pid)
    gl = players.game_log(sc_cut, pid)
    assert all(dt.datetime.fromisoformat(g["date"] + "T00:00:00+00:00") < hist_store["cutoff"] for g in gl)
    if full["rates"] and cut["rates"]:
        assert cut["rates"]["gp"] <= full["rates"]["gp"]
        manual = db.q("SELECT sum(p.pts) pts, sum(p.min) min FROM player_game p JOIN games g USING (gid) WHERE p.pid = ? AND g.tip < ?", [pid, hist_store["cutoff"]])[0]
        assert abs(cut["rates"]["pts_min"] - manual["pts"] / manual["min"]) < 1e-9


def test_strict_mode_excludes_games_without_finalization_time(hist_store):
    g = hist_store["earlier"][5]
    db.connect().execute("UPDATE games SET final_at = NULL WHERE gid = ?", [g])
    sc_strict = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"], mode="strict")
    sc_default = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"])
    n_strict = db.q(f"SELECT count(*) n FROM games g WHERE {sc_strict.game_where('g')[0]}", sc_strict.game_where("g")[1])[0]["n"]
    n_default = db.q(f"SELECT count(*) n FROM games g WHERE {sc_default.game_where('g')[0]}", sc_default.game_where("g")[1])[0]["n"]
    assert n_strict == n_default - 1


def test_cross_season_prior_is_not_future(hist_store):
    from stryke.models import service
    sc = Scope(season=SEASON, stype=STYPE, as_of=hist_store["cutoff"])
    ps = service.prior_scope(sc)
    assert ps.season < SEASON
    b = service.load(sc, bundle_id=hist_store["bid"])
    assert b["meta"]["lineage"]["prior_bundle"] in (None, "2024-25_regular")


def test_lineup_hindsight_targets_are_separate(hist_store):
    from stryke.historical import backtest
    res = backtest.pregame(SEASON, STYPE, str(db.q("SELECT date FROM games WHERE gid = ?", [hist_store["later"][0]])[0]["date"]), "2027-01-01", max_games=2, train_cutoff=False)
    ok = [r for r in res["rows"] if not r.get("unsupported")]
    assert ok, res["unsupported"]
    for r in ok:
        for t in r["teams"].values():
            assert set(t["projected"]) != set() and "actual_starters" in t
            assert r["train_through"] < r["cutoff"][:10]
            assert r["audit"]["lineup_input"].startswith("projected starters")


def test_same_day_cutoff_is_timestamp_precise(hist_store):
    """A bundle whose own knowledge cutoff is T1 serves any cutoff >= T1 (same calendar day included) and is rejected
    for any cutoff < T1, even on the same day; a full-season bundle is judged by its last eligible observation."""
    from stryke.models import machine, service
    t1 = hist_store["cutoff"] + dt.timedelta(hours=18)      # 18:00 UTC on the cutoff day: earlier games that day count
    sc1 = Scope(season=SEASON, stype=STYPE, as_of=t1)
    meta = service.fit(sc1, publish=False)
    assert service.bundle_eligible(meta, t1)
    assert service.bundle_eligible(meta, t1 + dt.timedelta(minutes=1))
    assert not service.bundle_eligible(meta, t1 - dt.timedelta(minutes=1))
    assert not service.bundle_eligible(meta, hist_store["cutoff"])
    r = machine.infer(sc1, [hist_store["state"]], bundle_id=meta["bundle_id"], cutoff=t1.isoformat())
    assert r["bundle_id"] == meta["bundle_id"]
    with pytest.raises(machine.CutoffViolation):
        machine.infer(sc1, [hist_store["state"]], bundle_id=meta["bundle_id"], cutoff=hist_store["cutoff"].isoformat())
    full = service.load(Scope(season=SEASON, stype=STYPE))
    assert full is not None and not service.bundle_eligible(full["meta"], t1)
