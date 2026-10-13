import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nba_rotations import build, live, mcs, parse, profiles  # noqa: E402


def act(n, period, clock, atype, team, pid=None, sub=None, sh=0, sa=0, **kw):
    return dict(actionNumber=n, period=period, clock=clock, actionType=atype, teamTricode=team, teamId=1 if team == "HOM" else 2,
                personId=pid, subType=sub, scoreHome=str(sh), scoreAway=str(sa), **kw)


def tiny_game():
    """Each team: players 1-6 (home), 11-16 (away); home 6 subs for 1 at 6:00 of Q1; Q2 starts with 6 on."""
    a = []
    n = 0
    for pid in (1, 2, 3, 4, 5):
        n += 1
        a.append(act(n, 1, "PT11M50.00S", "2pt", "HOM", pid, "jump", shotResult="Missed"))
    for pid in (11, 12, 13, 14, 15):
        n += 1
        a.append(act(n, 1, "PT11M40.00S", "rebound", "AWY", pid, "defensive"))
    a.append(act(100, 1, "PT10M00.00S", "2pt", "HOM", 1, "layup", sh=2, shotResult="Made"))
    a.append(act(101, 1, "PT06M00.00S", "substitution", "HOM", 1, "out", sh=2))
    a.append(act(102, 1, "PT06M00.00S", "substitution", "HOM", 6, "in", sh=2))
    a.append(act(103, 1, "PT05M00.00S", "foul", "HOM", 6, "personal", sh=2))
    a.append(act(104, 2, "PT11M30.00S", "3pt", "HOM", 6, "jump", sh=5, shotResult="Made"))
    for pid in (2, 3, 4, 5):
        a.append(act(105 + pid, 2, "PT11M00.00S", "turnover", "HOM", pid, "bad pass", sh=5))
    for pid in (11, 12, 13, 14, 15):
        a.append(act(120 + pid, 2, "PT10M00.00S", "rebound", "AWY", pid, "defensive", sh=5))
    return a


def test_clock_and_elapsed():
    assert parse.clock_s("PT11M48.00S") == 708
    assert parse.elapsed(1, "PT12M00.00S") == 0
    assert parse.elapsed(4, "PT00M00.00S") == 2880
    assert parse.elapsed(5, "PT00M00.00S") == 3180


def test_stints_rebuild():
    r = parse.build("0022500001", tiny_game(), meta={"home": "HOM", "away": "AWY", "date": "2025-10-21"})
    p = r["players"]
    assert p["1"]["stints"] == [[0.0, 360.0]] and p["1"]["pts"] == 2
    assert p["6"]["stints"] == [[360.0, 720], [720, 1440]] and p["6"]["pf"] == 1 and p["6"]["pts"] == 3
    assert round(p["2"]["min"]) == 24 and round(p["11"]["min"]) == 24
    # 2 pts while 1 was on court, 3 more with 6 on
    assert p["1"]["on_pf"] == 2 and p["6"]["on_pf"] == 3 and p["11"]["on_pa"] == 5


def test_minute_seconds_and_heat():
    sec = profiles._minute_seconds([[0, 90], [600, 660]])
    assert sec[0] == 60 and sec[1] == 30 and sec[10] == 60 and sum(sec) == 150
    assert profiles.heat_minutes([1.0] * 48, 46.5) == 1.5


def test_expected_minutes_sum_and_outs():
    base = {"a": 36, "b": 34, "c": 30, "d": 30, "e": 28, "f": 24, "g": 20, "h": 16, "i": 10}
    e = profiles.expected_minutes(base, {"a"})
    assert abs(sum(v[0] for v in e.values()) - 240) < 0.05
    assert abs(sum(v[1] for v in e.values()) - 240) < 0.05
    assert e["a"][0] == 0 and e["b"][0] > e["b"][1] and max(v[0] for v in e.values()) <= 42


def test_foul_trouble_rules():
    assert live.foul_trouble(2, 1) and not live.foul_trouble(2, 2)
    assert live.foul_trouble(3, 2) and live.foul_trouble(4, 3) and live.foul_trouble(5, 4)
    assert live.foul_trouble(6, 2) == "fouled out"


def _team(tri, o, d):
    pl = [mcs.PlayerIn(f"{tri}{i}", f"{tri}{i}", exp_min=m, full_min=m) for i, m in enumerate([34, 33, 32, 30, 28, 24, 20, 18, 14, 7])]
    return mcs.TeamIn(tri, o, d, 99.0, pl)


def test_mcs_sanity():
    lg = {"ppp": 1.14, "pace": 99.0}
    strong, weak = _team("S", 120, 108), _team("W", 108, 120)
    p = mcs.Params(kappa=0.01)
    r = mcs.simulate(strong, weak, lg, p, n=600, seed=1)
    assert r["p_home"] > 0.85 and r["margin_mean"] > 10
    assert abs(sum(v["min_mean"] for k, v in r["players"].items() if v["team"] == "S") - 240) < 8
    # live: the weak home team up 20 with a minute left wins nearly always
    r2 = mcs.simulate(weak, strong, lg, p, live=mcs.LiveIn(elapsed_s=2820, home_pts=110, away_pts=90, period=4), n=600, seed=2)
    assert r2["p_home"] > 0.97
    # an out player moves the availability shift the right way
    s2 = _team("S", 120, 108)
    s2.players[0].exp_min, s2.players[0].onoff = 0.0, 8.0
    for pl in s2.players[1:]:
        pl.exp_min = pl.full_min * 240 / 206
    _, _, parts = mcs.team_ppp(s2, weak, lg, p)
    assert parts["avail_net48"]["S"] < 0


def test_news_names():
    assert build.norm_name("Jaren Jackson Jr.") == build.norm_name("jaren jackson")
    assert build.norm_name("Nikola Jokić") == "nikolajokic"


def test_live_alerts_deep_bench_and_under():
    rec = {"players": {
        "1": {"team": "HOM", "nameI": "A. Star", "stints": [[0, 300]], "pf": 0, "pts": 4},
        "9": {"team": "HOM", "nameI": "Z. Deep", "stints": [], "open": 300, "pf": 0, "pts": 0}}}
    prof = {"1": {"heat": [1.0] * 48, "mpg_roster": 36, "heat_n": 5, "start_rate": 1.0, "nameI": "A. Star"},
            "9": {"heat": [0.0] * 48, "mpg_roster": 2, "heat_n": 5, "start_rate": 0.0, "nameI": "Z. Deep"}}
    a = live.analyze("HOM", rec, 900.0, 2, 3, prof, {"1": (36, 36), "9": (2, 2)})
    kinds = {x["kind"] for x in a["alerts"]}
    assert {"under", "early hook", "deep bench in"} <= kinds
    assert a["oncourt"] == ["9"]


def test_db_upsert_idempotent_and_views(tmp_path):
    from nba_rotations import db, views
    rec = parse.build("0022500001", tiny_game(), meta={"home": "HOM", "away": "AWY", "date": "2025-10-21"})
    rec["status"] = 3
    assert db.upsert_game(rec, tmp_path) == "insert"
    assert db.upsert_game(rec, tmp_path) == "same"
    rec["team"]["HOM"]["pts"] += 0  # unchanged
    rec["players"]["1"]["pts"] = 4    # a correction re-ingests and replaces the rows
    assert db.upsert_game(rec, tmp_path) == "replace"
    c = db.connect(tmp_path)
    assert c.execute("SELECT COUNT(*) FROM player_game WHERE gid='0022500001'").fetchone()[0] == len(rec["players"])
    r = c.execute("SELECT src, pts, on_fga_t, usg_pct FROM player_game_adv WHERE pid='6'").fetchone()
    assert r[0] == "pbp" and r[2] is not None          # no boxscore: own stats from the play-by-play
    assert c.execute("SELECT COUNT(*) FROM lineup_game").fetchone()[0] >= 2
    c.close()
    views.write_all(tmp_path, log=lambda *a: None)
    v = views.read_view("player", "6", tmp_path)
    assert v and v["games"]["rows"] and "on_pts_t" in v["games"]["cols"]
    assert views.read_view("player", "../etc", tmp_path) is None and views.read_view("team", "hom", tmp_path) is None
    assert views.read_view("team", "HOM", tmp_path)["lineups"]["rows"]


def test_box_only_rows_are_null_not_zero(tmp_path):
    from nba_rotations import db, store
    box = {"gameEt": "2024-10-22T19:30:00Z", "gameTimeUTC": "2024-10-22T23:30:00Z", "gameStatus": 3, "period": 4,
           "homeTeam": {"teamTricode": "HOM", "teamId": 1, "score": 100, "statistics": {"fieldGoalsAttempted": 80},
                        "players": [{"personId": 7, "name": "A B", "nameI": "A. B", "starter": "1",
                                     "statistics": {"minutes": "PT30M00.00S", "points": 20}}]},
           "awayTeam": {"teamTricode": "AWY", "teamId": 2, "score": 90, "statistics": {}, "players": []}}
    rec = store.box_record("0022400001", box)
    db.upsert_game(rec, tmp_path)
    c = db.connect(tmp_path)
    r = c.execute("SELECT pts, fga, on_sec, src FROM player_game WHERE pid='7'").fetchone()
    assert r == (20, None, None, "box-lite")


def test_offline_logs_once_and_gap_marker(tmp_path, monkeypatch, capsys):
    import datetime as dt
    import json as _j
    from nba_rotations import core, run

    def down(*a, **k):
        raise core.HttpError("URLError offline")
    monkeypatch.setattr(core, "http_get", down)
    assert run.online_now(tmp_path) is False and run.online_now(tmp_path) is False
    assert len(capsys.readouterr().out.strip().splitlines()) == 1   # only the first poll of an outage logs
    monkeypatch.setattr(core, "http_get", lambda *a, **k: b"{}")
    assert run.online_now(tmp_path) is True and "back online" in capsys.readouterr().out
    p = tmp_path / "g.jsonl"
    t0 = dt.datetime(2026, 10, 20, 2, 0, tzinfo=dt.timezone.utc)
    p.write_text(_j.dumps({"at": t0.isoformat()}) + "\n")
    assert run.gap_since(p, t0 + dt.timedelta(seconds=40)) is None
    assert run.gap_since(p, t0 + dt.timedelta(minutes=12)) == 720


def test_window_cur_is_preseason_then_regular_only():
    def g(gid, date, st):
        return {"gid": gid, "date": date, "stype": st, "home": "HOM", "away": "AWY", "players": {}, "team": {
            "HOM": {"pts": 100, "poss": 100}, "AWY": {"pts": 90, "poss": 100}}, "season": "2026-27"}
    pre = [g("0012600001", "2026-10-05", "preseason")]
    ctx = build.Context(pre, [])
    assert ctx.games("cur", "regular", "HOM")[1] == "this preseason"        # no regular-season game yet
    ctx = build.Context(pre + [g("0022600001", "2026-10-20", "regular")], [])
    games, label = ctx.games("cur", "regular", "HOM")
    assert label == "this regular season" and all(x["stype"] == "regular" for x in games)
    assert ctx.games("cur_pre", "regular", "HOM")[0] == pre
