"""Service / cache / derive tests for the NCAAB Advanced Stats payload. Store-dependent tests skip when the derived
store is not built (CI without the 1 GB archive)."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest

from ncaab.stryke.features import cache as CA
from ncaab.stryke.features import derive as D
from ncaab.stryke.features.scope import Scope

# the NBA payload's top-level blocks (stryke/features/service.py compute): NCAAB must expose the same names
NBA_KEYS = {"schema", "version", "pid", "team", "scope", "context", "exposure", "exposure_all", "n_shots", "bundle", "css", "css_by", "ure", "xsv", "uef", "oei", "rsi", "uss",
            "csmr", "sdd", "sdd_drift", "sgp", "sss", "shots", "scev", "orrp", "fgi", "tsm", "poe", "tacr", "lie", "tsmi", "sce", "psa", "ore", "cps", "multi_horizon",
            "changepoints", "last_game_timeline", "last_game_changepoints", "discovery", "seconds"}

have_store = D.derived_path().exists()
needs_store = pytest.mark.skipif(not have_store, reason="derived store not built")


# ------------------------------------------------------------------ pure derivation helpers
def test_elapsed_college_clock():
    assert D.elapsed(1, 1200) == 0 and D.elapsed(1, 0) == 1200 and D.elapsed(2, 1200) == 1200 and D.elapsed(2, 0) == 2400
    assert D.elapsed(3, 300) == 2400 and D.elapsed(4, 0) == 2400 + 600


def test_geometry_and_zones():
    x, y, d, a = D.geom(25, 0.4)
    assert abs(d) < 1e-9 and D.primary_zone(False, x, y, d) == "ra"
    x, y, d, _ = D.geom(25, 22.4)                       # 22 ft straight on: a three at the top
    assert D.primary_zone(True, x, y, d) == "atb3"
    x, y, d, _ = D.geom(3, 3)                           # corner three
    assert D.primary_zone(True, x, y, d) == "corner3"
    assert D.geom(-214748340.0, 5) == (None, None, None, None)      # ESPN's "no location" sentinel
    assert D.zone11("paint", -3.0, 8.0) == "paint_l" and D.zone11("corner3", 20.0, 2.0) == "corner3_r"


def test_mechanics():
    m = D.mechanics("JumpShot", "X misses 16-foot pullup jump shot")
    assert m["pullup"] and m["jump"] and D.mech_class(m) == "pullup"
    assert D.mech_class(D.mechanics("DunkShot", "X makes dunk")) == "dunk"
    assert D.mech_class(D.mechanics("TipShot", "X makes 0-foot tip in layup")) in ("putback", "tip")


def _game(plays, box):
    g = {"game_id": "g", "home_team_id": "H", "away_team_id": "A", "home_score": 2, "away_score": 0}
    return D.reconstruct_game(g, plays, box)


def _p(seq, per, clock, tt, team, a1=None, a2=None, scoring=False, val=0, text="", x=None, y=None, hs=0, as_=0):
    return {"seq": seq, "period": per, "clock_seconds": clock, "type_text": tt, "team_id": team, "athlete_id_1": a1, "athlete_id_2": a2, "scoring": scoring, "score_value": val,
            "home_score": hs, "away_score": as_, "coordinate_x": x, "coordinate_y": y, "text": text}


def _box():
    rows = []
    for t, base in (("H", 100), ("A", 200)):
        for i in range(6):
            rows.append({"team_id": t, "athlete_id": str(base + i), "starter": i < 5, "did_not_play": False, "minutes": 10.0, "fga": 1, "fta": 0, "tov": 0, "reb": 0, "pf": 0})
    return rows


def test_possession_engine_and_substitution_group_ordering():
    plays = [
        _p(1, 1, 1190, "JumpShot", "H", "100", "101", True, 2, "P100 makes 10-foot jumper", 25, 10, 2, 0),
        _p(2, 1, 1170, "JumpShot", "A", "200", None, False, 3, "P200 misses 24-foot three point jumper", 25, 24),
        _p(3, 1, 1168, "Defensive Rebound", "H", "101", None, False, 0, "P101 Defensive Rebound."),
        # a same-clock group: the substitution out is logged BEFORE the player's own turnover (ESPN ordering quirk)
        _p(4, 1, 1150, "Substitution", "H", "102", None, False, 0, "P102 subbing out for H"),
        _p(5, 1, 1150, "Lost Ball Turnover", "H", "102", None, False, 0, "P102 bad pass\nturnover"),
        _p(6, 1, 1150, "Substitution", "H", "105", None, False, 0, "P105 subbing in for H"),
        _p(7, 1, 1100, "End Period", None, None),
    ]
    box = _box()
    rc = _game(plays, box)
    outs = [p["outcome"] for p in rc["possessions"]]
    assert outs[:3] == ["made_fg", "missed_fg", "turnover"]
    assert rc["possessions"][2]["tov"] == 1 and rc["possessions"][2]["end_pid"] == 102
    # the turnover is on the floor of the old five (102 still in), the possession after uses the new five
    tov = [e for e in rc["events"] if e["action_type"] == "turnover"][0]
    assert "102" in tov["home_lineup"].split("-") and rc["quality"]["n_bad_lineup_events"] == 0
    assert rc["shots"][0]["made"] and rc["shots"][0]["assist_pid"] == 101 and rc["shots"][0]["zone"] in ("mid_short", "paint")


# ------------------------------------------------------------------ cache
def test_cache_fresh_stale_miss(tmp_path, monkeypatch):
    monkeypatch.setattr(CA, "cache_path", lambda: tmp_path / "cache.duckdb")
    CA._state.update(con=None, path=None)
    sc = Scope(season="2026-27")
    key = CA.bundle_key(7, sc, "", "v1")
    assert CA.lookup(key, "dv1")[1] == "miss"
    CA.put(key, 7, sc, "", {"version": "v1", "x": 1}, 0.5, "dv1")
    p, state, _ = CA.lookup(key, "dv1")
    assert state == "fresh" and p["x"] == 1
    p, state, _ = CA.lookup(key, "dv2")
    assert state == "stale" and p["x"] == 1
    monkeypatch.setattr(CA, "STALE_MAX_S", -1)
    assert CA.lookup(key, "dv2")[1] == "miss"
    s = CA.stats()
    assert s["bundles"] == 1 and s["compressed_bytes"] > 0
    CA._state.update(con=None, path=None)


# ------------------------------------------------------------------ service on the real store
def _a_player(sc):
    from ncaab.stryke.features import service as FS
    ps = FS.rotation_players(sc, min_games=8, min_min=150)
    assert ps
    return ps[0]


@needs_store
def test_payload_parity_and_determinism(tmp_path, monkeypatch):
    from ncaab.stryke.features import service as FS
    monkeypatch.setattr(CA, "cache_path", lambda: tmp_path / "cache.duckdb")
    CA._state.update(con=None, path=None)
    sc = Scope(season="2026-27")
    pid = _a_player(sc)
    a = FS.compute(pid, sc)
    b = FS.compute(pid, sc)
    assert NBA_KEYS <= set(a), NBA_KEYS - set(a)
    import json as _json
    def strip(d):                                                         # round floats: the league priors are cached between calls
        return _json.loads(_json.dumps({k: v for k, v in d.items() if k not in ("seconds", "cache")}, default=str),
                           parse_float=lambda x: round(float(x), 9))
    assert strip(a) == strip(b)                                          # deterministic (seeded bootstrap)
    first = FS.get(pid, sc)
    assert first["cache"]["state"] == "miss"
    second = FS.get(pid, sc)
    assert second["cache"]["state"] == "fresh" and strip(first) == strip(second)
    CA._state.update(con=None, path=None)


@needs_store
def test_point_in_time_as_of_excludes_later_games():
    from ncaab.stryke.features import service as FS
    sc = Scope(season="2026-27")
    pid = _a_player(sc)
    full = FS.compute(pid, sc)
    mid = dt.datetime(2026, 11, 20, tzinfo=dt.timezone.utc)
    early = FS.compute(pid, Scope(season="2026-27", as_of=mid))
    assert early.get("unsupported") or len(early["games"]) < len(full["games"])
    assert all(d < "2026-11-21" for d, _ in early.get("games", []))
