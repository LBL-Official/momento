"""Offline tests: stat vocabulary, player resolution, line series / movement, consensus flags, grading and the
article parser. No network."""
from __future__ import annotations

import datetime as dt
import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NBA_PROPS_DATA", str(tmp_path))
    import nba_props.core as core
    importlib.reload(core)
    for m in ("store", "players", "grade", "games"):
        importlib.reload(importlib.import_module(f"nba_props.{m}"))
    return tmp_path


GAME = {"game_id": "0022600001", "game_date": "2026-10-20", "tip": "2026-10-20T23:00:00Z", "away": "BOS",
        "home": "DET", "season_type": "regular"}


def _registry(env):
    from nba_props import players
    r = players.Registry()
    r.persons = {"1628369": {"name": "Jayson Tatum", "first": "Jayson", "last": "Tatum", "team": "BOS"},
                 "1630595": {"name": "Cade Cunningham", "first": "Cade", "last": "Cunningham", "team": "DET"},
                 "1628960": {"name": "Grayson Allen", "first": "Grayson", "last": "Allen", "team": "PHX"},
                 "1628386": {"name": "Jarrett Allen", "first": "Jarrett", "last": "Allen", "team": "CLE"},
                 "1630193": {"name": "Herbert Jones", "first": "Herbert", "last": "Jones", "team": "NOP"},
                 "1628401": {"name": "Derrick White", "first": "Derrick", "last": "White", "team": "BOS"}}
    r._build()
    return r


def test_stat_codes(env):
    from nba_props import core
    assert core.stat_code("Pts+Rebs+Asts") == "pra"
    assert core.stat_code("3-PT Made") == "fg3m"
    assert core.stat_code("3-pointers") == "fg3m"
    assert core.stat_code("three_points_made") == "fg3m"
    assert core.stat_code("points + rebounds + assists") == "pra"
    assert core.stat_code("period_1_points") == "q1_pts"
    assert core.stat_code("Blks+Stls") == "stl_blk"
    assert core.stat_code("Fantasy Score") == "fpts"
    assert core.stat_code("Dunks").startswith("x:")
    st = {"points": 30, "reboundsTotal": 10, "assists": 9, "steals": 1, "blocks": 0, "threePointersMade": 4}
    assert core.stat_value("pra", st) == 49 and core.stat_value("fg3m", st) == 4
    assert core.stat_value("dd", st) == 1 and core.stat_value("td", st) == 0
    assert core.stat_value("fpts", st) is None


def test_names_and_registry(env):
    from nba_props import core
    assert core.norm_name("Jaren Jackson Jr.") == "jarenjackson"
    assert core.norm_name("Nikola Jokić") == "nikolajokic"
    r = _registry(env)
    assert r.resolve("prizepicks", "Jayson Tatum", "BOS", 1) == "nba:1628369"
    assert r.resolve("x", "Herb Jones", None) == "nba:1630193"            # nickname table
    assert r.resolve("x", "J. Allen", "CLE") == "nba:1628386"             # initial + team breaks the tie
    assert r.resolve("x", "Allen", None).startswith("name:")               # ambiguous: not guessed
    assert r.resolve("x", "Nobody Here", None) == "name:nobodyhere"
    assert "x:nobodyhere" in r.unmatched
    assert r.site_map["prizepicks:1"] == "nba:1628369"


def test_series_movement_and_pull(env):
    from nba_props import core, store
    st = store.Store()
    L = lambda line, over=None: core.line_rec("prizepicks", "dfs", GAME["game_id"], "nba:1628369", "pts", line,  # noqa: E731
                                              over=over)
    gids = {GAME["game_id"]}
    assert st.apply("prizepicks", [L(26.5)], "2026-10-19T10:00:00+00:00", gids)["open"] == 1
    assert sum(st.apply("prizepicks", [L(26.5)], "2026-10-19T10:05:00+00:00", gids).values()) == 0   # unchanged: nothing
    assert st.apply("prizepicks", [L(27.5)], "2026-10-19T12:00:00+00:00", gids)["move"] == 1
    assert st.apply("prizepicks", [], "2026-10-21T01:00:00+00:00", gids)["pulled"] == 1
    rows = store.read_series(GAME["game_id"])
    assert [r["ev"] for r in rows] == ["open", "move", "pulled"]
    c = next(iter(st.cur.values()))
    assert c["open_line"] == 26.5 and c["line"] == 27.5 and c["n_moves"] == 1 and c["pulled_at"]
    close = store.line_at(rows, GAME["tip"])
    assert close[("nba:1628369", "pts", "prizepicks", "main")]["line"] == 27.5


def test_consensus_flags(env):
    from nba_props import store
    lines = [{"site": "prizepicks", "kind": "dfs", "line": 24.5, "p_over": None},
             {"site": "underdog", "kind": "dfs", "line": 26.5, "p_over": 0.5},
             {"site": "book:fanduel", "kind": "book", "line": 26.5, "p_over": 0.52},
             {"site": "book:pinnacle", "kind": "book", "line": 26.5, "p_over": 0.5}]
    c = store.consensus(lines)
    assert c["book_median"] == 26.5 and c["consensus"] == 26.5 and c["book_p_over"] == 0.51
    assert [(f["site"], f["diff"], f["soft_side"]) for f in c["flags"]] == [("prizepicks", -2.0, "over")]


def test_grading_reuses_prediction_benchmarks(env):
    from nba_props import core, grade
    box = {"players": {"1628369": {"name": "Jayson Tatum", "team": "BOS", "played": True,
                                   "statistics": {"points": 30, "reboundsTotal": 8, "assists": 5}},
                       "1628401": {"name": "Derrick White", "team": "BOS", "played": False, "statistics": {}}}}
    pre = dt.datetime(2026, 10, 20, 18, tzinfo=dt.timezone.utc)
    picks = [core.pick_rec("covers", "A. Writer", "expert", GAME, "nba:1628369", "pts", "over", line=26.5,
                           captured=pre),
             core.pick_rec("covers", "A. Writer", "expert", GAME, "nba:1628369", "reb", "over", line=8.0,
                           captured=pre),
             core.pick_rec("covers", "A. Writer", "expert", GAME, "nba:1628401", "pts", "over", line=12.5,
                           captured=pre),
             core.pick_rec("covers", "B. Late", "expert", GAME, "nba:1628369", "pts", "under", line=26.5,
                           captured=pre + dt.timedelta(hours=8))]
    rows = grade.graded(picks, {GAME["game_id"]: box})
    res = {(r["author"], r["stat"]): r["result"] for r in rows if r["pkey"] == "nba:1628369"}
    assert res[("A. Writer", "pts")] == "W" and res[("A. Writer", "reb")] == "P" and res[("B. Late", "pts")] == "L"
    assert [r["result"] for r in rows if r["pkey"] == "nba:1628401"] == ["V"]       # did not play: void
    recs = {(b["author"], b["market"]): b for b in grade.author_records(rows)}
    a = recs[("A. Writer", "all")]
    assert (a["w"], a["l"], a["p"], a["n"]) == (1, 0, 1, 1) and a["ci_lo"] is not None
    assert recs[("B. Late", "pts")]["n"] == 0 and recs[("B. Late", "pts")]["retro_n"] == 1   # post-tip: not counted


def test_article_extraction(env):
    from nba_props.sources import articles as A
    page = """<script type="application/ld+json">{"@type":"NewsArticle","headline":"Celtics vs Pistons Props",
      "isAccessibleForFree": true,"author":[{"mainEntity":{"name":"Douglas Farmer"}}],
      "datePublished":"2026-10-20T12:00:00-05:00"}</script>
      <table><tr><td>Jayson Tatum</td><td>Over 26.5 points</td><td>-115</td></tr></table>
      <h3>Prop #2: Cade Cunningham Under 8.5 assists (+105)</h3>
      <p>Tatum o26.5 points</p><p>Projection: 28.1 points</p>"""
    m = A.meta(page)
    assert m["author"] == "Douglas Farmer" and not m["paid"]
    raws = A.extract(A.text_lines(page))
    got = {(r["name"], r["stat"], r["side"], r["line"]) for r in raws}
    assert ("Jayson Tatum", "pts", "over", 26.5) in got and ("Cade Cunningham", "ast", "under", 8.5) in got
    from nba_props import core
    ctx = core.Ctx([GAME], _registry(env), "t", None)
    ps = A.parse_article(ctx, "covers", "https://www.covers.com/nba/celtics-vs-pistons-props-oct-20",
                         page, dt.datetime(2026, 10, 20, 17, tzinfo=dt.timezone.utc))
    by = {(p["pkey"], p["stat"]): p for p in ps}
    assert by[("nba:1628369", "pts")]["side"] == "over" and by[("nba:1628369", "pts")]["author"] == "Douglas Farmer"
    assert by[("nba:1630595", "ast")]["capture"] == "pre_tip"
    assert A.meta(page.replace('"isAccessibleForFree": true', '"isAccessibleForFree": false'))["paid"]


def test_prizepicks_parse(env):
    from nba_props import core
    from nba_props.sources import prizepicks
    d = {"data": [{"id": "1", "attributes": {"line_score": 27.5, "odds_type": "standard", "projection_type": "Single Stat",
                                             "stat_type": "Points", "start_time": "2026-10-20T19:00:00-04:00",
                                             "status": "pre_game", "is_promo": False},
                   "relationships": {"new_player": {"data": {"id": "9"}}, "game": {"data": {"id": "5"}},
                                     "duration": {"data": {"id": "11"}}}},
                  {"id": "2", "attributes": {"line_score": 25.5, "odds_type": "goblin", "projection_type": "Single Stat",
                                             "stat_type": "Points", "start_time": "2026-10-20T19:00:00-04:00",
                                             "status": "pre_game"},
                   "relationships": {"new_player": {"data": {"id": "9"}}, "game": {"data": {"id": "5"}}}},
                  {"id": "3", "attributes": {"line_score": 0.5, "is_promo": True, "projection_type": "Single Stat",
                                             "stat_type": "Points"}, "relationships": {}}],
         "included": [{"type": "new_player", "id": "9", "attributes": {"name": "Jayson Tatum", "team": "BOS"}},
                      {"type": "duration", "id": "11", "attributes": {"name": "Full"}},
                      {"type": "game", "id": "5", "attributes": {"metadata": {"game_info": {"teams": {
                          "away": {"abbreviation": "BOS"}, "home": {"abbreviation": "DET"}}}}}}]}
    ctx = core.Ctx([GAME], _registry(env), "t", None)
    rows = prizepicks.parse(d, ctx)
    assert [(r["variant"], r["line"], r["pkey"], r["stat"]) for r in rows] == [
        ("main", 27.5, "nba:1628369", "pts"), ("goblin", 25.5, "nba:1628369", "pts")]


def test_odds_helpers(env):
    from nba_props import core
    assert core.american("+105") == 105 and core.american("-120") == -120 and core.american("1.91") == -110
    assert abs(core.devig2(core.prob_of(-110), core.prob_of(-110)) - 0.5) < 1e-9
    json.dumps(core.line_rec("x", "book", "g", "p", "pts", 1, p_over=0.5))


def test_gap_marker_and_resume(env):
    from nba_props import core, store
    st = store.Store()
    gids = {GAME["game_id"]}
    L = lambda line: core.line_rec("underdog", "dfs", GAME["game_id"], "nba:1628369", "pts", line)  # noqa: E731
    M = lambda line: core.line_rec("underdog", "dfs", GAME["game_id"], "nba:1630595", "pts", line)  # noqa: E731
    st.apply("underdog", [L(26.5), M(24.5)], "2026-10-19T10:00:00+00:00", gids)
    # the Mac slept 3 h: Tatum unchanged, Cunningham moved
    n = st.apply("underdog", [L(26.5), M(25.5)], "2026-10-19T13:00:00+00:00", gids, gap_from="2026-10-19T10:00:30+00:00")
    assert n["gap"] == 2 and n["move"] == 1
    rows = store.read_series(GAME["game_id"])
    evs = [(r["ev"], r["pkey"][-4:], r["t"][11:16]) for r in rows]
    assert ("gap", "8369", "10:00") in evs and ("gap", "0595", "10:00") in evs
    assert ("resume", "8369", "13:00") in evs and ("move", "0595", "13:00") in evs
    assert not any(e == ("resume", "0595", "13:00") for e in evs)      # the move row already marks the resume
    gap = next(r for r in rows if r["ev"] == "gap")
    assert gap["until"] == "2026-10-19T13:00:00+00:00"
    close = store.line_at(rows, GAME["tip"])
    assert close[("nba:1628369", "pts", "underdog", "main")]["line"] == 26.5   # a gap never drops the line


def test_network_error_classification(env):
    import socket
    import urllib.error
    from nba_props import run
    assert run.is_network_error(urllib.error.URLError(socket.gaierror(8, "nodename nor servname")))
    assert run.is_network_error(TimeoutError())
    assert not run.is_network_error(urllib.error.HTTPError("u", 403, "Forbidden", {}, None))
    assert not run.is_network_error(KeyError("x"))
