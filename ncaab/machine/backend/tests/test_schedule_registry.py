import datetime as dt
import json

import duckdb
import pytest

from ncaab_machine import schedule_registry as SR

NOW = dt.datetime(2026, 12, 5, 4, 0, tzinfo=dt.timezone.utc)


def reg_game(gid, h, a, start, code_h="HOM", code_a="AWY"):
    ev = f"KXNCAAMBGAME-26DEC05{code_a}{code_h}"
    return {"game_key": ev, "sport": "NCAAB", "tickers": [f"{ev}-{code_a}", f"{ev}-{code_h}"], "home_code": code_h, "away_code": code_a, "espn_game_id": gid,
            "scheduled_start_utc": start, "mapping_authority": "X", "mapping_confidence": "ALIAS"}


@pytest.fixture()
def env(tmp_path):
    db = tmp_path / "s.duckdb"
    c = duckdb.connect(str(db))
    c.execute("CREATE TABLE games (season TEXT, game_id TEXT, date_utc TIMESTAMP, date_et DATE, status TEXT, completed BOOLEAN, neutral_site BOOLEAN, home_team_id TEXT, away_team_id TEXT,"
              " home_score INTEGER, away_score INTEGER, last_play_wallclock_ns BIGINT, venue_state TEXT)")
    c.execute("CREATE TABLE teams (season TEXT, team_id TEXT, abbreviation TEXT, display_name TEXT, short_name TEXT)")
    c.execute("INSERT INTO teams VALUES ('2026-27','10','HOM','Home U','HOM'),('2026-27','20','AWY','Away U','AWY'),('2026-27','30','CCC','C','C')")
    c.execute("INSERT INTO games VALUES ('2026-27','g_store',?,'2026-12-05','S',false,false,'10','20',NULL,NULL,NULL,'OH')", [dt.datetime(2026, 12, 5, 20, 0)])
    c.close()
    root = tmp_path / "arch" / "registry" / "games"
    root.mkdir(parents=True)
    (root / "2026-12-05.json").write_text(json.dumps({"schedule_date": "2026-12-05", "games": [
        reg_game("g_store", "10", "20", "2026-12-05T20:00:00Z"),                         # already in the store: not duplicated
        reg_game("g_abbr", "10", "20", "2026-12-05T23:00:00Z"),                          # ids from teams.abbreviation
        reg_game("g_sb", "x", "y", "2026-12-05T22:00:00Z", "ZZZ", "YYY"),                # unknown codes: ESPN scoreboard supplies ids + neutral + state
        reg_game("g_unres", "x", "y", "2026-12-05T21:00:00Z", "QQQ", "RRR"),             # unresolvable: skipped, counted
        reg_game("g_far", "10", "20", "2026-12-09T23:00:00Z")]}))
    return tmp_path, db


def test_registry_games_join_the_slate_with_resolved_ids(env):
    tmp, db = env
    sb = {"g_sb": {"home_id": "77", "away_id": "88", "neutral": True, "venue_state": "NV", "start": None}}
    p = SR.RegistryScheduleProvider(db, archive_root=tmp / "arch", scoreboard_fn=lambda d: sb)
    sl = {g.gid: g for g in p.slate(NOW, 1)}
    assert set(sl) == {"g_store", "g_abbr", "g_sb"} and "g_unres" in p.unresolved and "g_far" not in sl
    assert (sl["g_abbr"].home, sl["g_abbr"].away) == ("10", "20") and p.notes["g_abbr"]["team_id_source"] == "abbreviation"
    assert (sl["g_sb"].home, sl["g_sb"].away, sl["g_sb"].neutral, sl["g_sb"].venue_state) == ("77", "88", True, "NV") and p.notes["g_sb"]["team_id_source"] == "espn_scoreboard"
    assert sl["g_store"].venue_state == "OH" and list(sl.values()) == sorted(sl.values(), key=lambda g: g.tip)


def test_scoreboard_failure_skips_not_guesses(env):
    tmp, db = env
    def boom(d):
        raise OSError("no network")
    p = SR.RegistryScheduleProvider(db, archive_root=tmp / "arch", scoreboard_fn=boom)
    assert {g.gid for g in p.slate(NOW, 1)} == {"g_store", "g_abbr"} and {"g_sb", "g_unres"} <= set(p.unresolved)


def test_no_registry_falls_back_to_store(env):
    tmp, db = env
    p = SR.RegistryScheduleProvider(db, archive_root=tmp / "missing")
    assert [g.gid for g in p.slate(NOW, 1)] == ["g_store"]


def test_supervisor_fires_t12h_for_a_registry_only_game(env, tmp_path_factory):
    from ncaab_machine import supervisor as SUP
    tmp, db = env
    p = SR.RegistryScheduleProvider(db, archive_root=tmp / "arch", scoreboard_fn=lambda d: {})
    d = tmp_path_factory.mktemp("sup")
    sup = SUP.Supervisor(p, d, clock=lambda: NOW, model_loader=lambda: None, settings={"horizon_days": 2, "release": "none"}, registry=__import__("ncaab_machine.registry", fromlist=["x"]).Registry())
    r = sup.cycle()
    assert r["error"] is None and r["actions"]["discovered"] == 2                # g_store + g_abbr get their initial triggers (due tip-12h)
    due = {t["gid"]: t["due_at"] for t in sup.triggers()}
    assert due["g_abbr"] == "2026-12-05T11:00:00+00:00"


def test_snapshot_store_atomic_copy_busy_and_unchanged(tmp_path, monkeypatch):
    import fcntl, importlib.util, os  # noqa: E401
    spec = importlib.util.spec_from_file_location("snapshot_store", __file__.replace("tests/test_schedule_registry.py", "../deploy/hz1/snapshot_store.py"))
    ss = importlib.util.module_from_spec(spec); spec.loader.exec_module(ss)  # noqa: E702
    src = tmp_path / "live" / "ncaab_stryke.duckdb"; src.parent.mkdir()  # noqa: E702
    c = duckdb.connect(str(src))
    for t in ("plays", "team_game", "player_game", "teams", "availability_signals"):
        c.execute(f"CREATE TABLE {t} (x INT)")
    c.execute("CREATE TABLE games (season TEXT, date_et DATE, completed BOOLEAN)")
    c.execute("INSERT INTO games VALUES ('2026-27','2026-12-03',true)")
    c.close()
    dst = tmp_path / "snap" / "db"
    assert ss.main(["--src", str(src), "--dst-dir", str(dst), "--wait-s", "1"]) == 0 and (dst / "ncaab_stryke.duckdb").exists()
    assert ss.main(["--src", str(src), "--dst-dir", str(dst), "--wait-s", "1"]) == 0                 # unchanged -> no-op
    meta = json.loads((dst / "snapshot.json").read_text())
    assert meta["status"] == "snapshotted" and meta["games"] == 1
    # a writer holds the lock: busy, current snapshot kept, no partial file left behind
    c = duckdb.connect(str(src)); c.execute("INSERT INTO games VALUES ('2026-27','2026-12-04',true)"); c.close()  # noqa: E702
    fd = os.open(src.parent / ".writer.lock", os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    assert ss.main(["--src", str(src), "--dst-dir", str(dst), "--wait-s", "0"]) == 2
    assert [p.name for p in dst.iterdir() if p.name.startswith(".part")] == []
    fcntl.flock(fd, fcntl.LOCK_UN); os.close(fd)  # noqa: E702
    assert ss.main(["--src", str(src), "--dst-dir", str(dst), "--wait-s", "1"]) == 0
    assert duckdb.connect(str(dst / "ncaab_stryke.duckdb"), read_only=True).execute("select count(*) from games").fetchone()[0] == 2


def test_api_cycle_is_forbidden_when_readonly(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from ncaab_machine import api
    monkeypatch.setenv("NCAAB_API_READONLY", "1")
    assert TestClient(api.app).post("/api/supervisor/cycle").status_code == 403


def test_observations_prefer_live_poller_store(tmp_path, monkeypatch):
    import sys, pathlib  # noqa: E401
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
    from ncaab_machine import supervisor as SUP
    db = tmp_path / "s.duckdb"
    c = duckdb.connect(str(db))
    c.execute("CREATE TABLE plays (game_id TEXT, seq BIGINT, play_id TEXT, wallclock_ns BIGINT, period INT, clock_seconds DOUBLE, home_score INT, away_score INT, type_text TEXT, text TEXT, team_id TEXT,"
              " athlete_id_1 TEXT, scoring BOOLEAN, score_value INT)")
    c.execute("INSERT INTO plays VALUES ('g1',1,'p1',1000,1,1190.0,0,0,'JumpShot','x','10','a',false,0)")
    c.close()
    p = SUP.StrykeDbProvider(db)
    assert p.observations("g1", 0)[0].payload.get("source") == "stryke_plays_reconstructed"
    live = tmp_path / "live"; live.mkdir()  # noqa: E702
    row = {"row": "play", "receipt_ns": 5_000, "seq": 1, "play_id": "p1", "period": 1, "clock_seconds": 1190.0, "home_score": 0, "away_score": 0, "type_text": "JumpShot", "text": "x",
           "team_id": "10", "athlete_id_1": "a", "scoring": False, "score_value": 0, "wallclock_ns": 1000, "prev_poll_ns": 4000, "request_sent_ns": 4900}
    (live / "g1.jsonl").write_text(json.dumps(row) + "\n")
    monkeypatch.setenv("NCAAB_LIVE_OBS", str(live))
    o = p.observations("g1", 0)
    assert o[0].received_ns == 5_000 and o[0].payload["source"] == "live_poller"          # recorded receipt time, not the play wallclock
