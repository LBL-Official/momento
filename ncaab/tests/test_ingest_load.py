"""Offline fixture test: raw ESPN documents -> DuckDB normalize, PIT semantics, identities."""

import json

import pytest

from ncaab.stryke.store.raw import RawStore

SB = {
    "events": [{
        "id": "999001", "date": "2025-01-16T00:00Z", "name": "B Bears at A Aggies",
        "season": {"year": 2025, "type": 2},
        "competitions": [{
            "neutralSite": False, "conferenceCompetition": True, "attendance": 1234,
            "venue": {"id": "77", "fullName": "A Arena", "address": {"city": "Aville", "state": "AA"}},
            "status": {"period": 2, "type": {"name": "STATUS_FINAL", "completed": True}},
            "competitors": [
                {"homeAway": "home", "score": "80", "team": {"id": "11", "conferenceId": "5"}},
                {"homeAway": "away", "score": "70", "team": {"id": "22", "conferenceId": "6"}},
            ],
        }],
    }],
}

SUM = {
    "plays": [
        {"id": "p1", "sequenceNumber": "1", "period": {"number": 1}, "clock": {"displayValue": "19:40"},
         "type": {"id": "558", "text": "JumpShot"}, "text": "X makes jumper", "team": {"id": "11"},
         "participants": [{"athlete": {"id": "a1"}}], "scoringPlay": True, "scoreValue": 2,
         "awayScore": 0, "homeScore": 2, "shootingPlay": True, "coordinate": {"x": 25, "y": 10},
         "wallclock": "2025-01-16T00:10:00Z"},
        {"id": "p2", "sequenceNumber": "2", "period": {"number": 2}, "clock": {"displayValue": "0:05"},
         "type": {"id": "598", "text": "Turnover"}, "text": "Y turnover", "team": {"id": "22"},
         "participants": [{"athlete": {"id": "b1"}}], "scoringPlay": False, "scoreValue": 0,
         "awayScore": 70, "homeScore": 80, "shootingPlay": False,
         "wallclock": "2025-01-16T02:00:00Z"},
    ],
    "boxscore": {
        "teams": [
            {"team": {"id": "11"}, "homeAway": "home", "statistics": [
                {"name": "fieldGoalsMade-fieldGoalsAttempted", "displayValue": "30-60"},
                {"name": "threePointFieldGoalsMade-threePointFieldGoalsAttempted", "displayValue": "8-20"},
                {"name": "freeThrowsMade-freeThrowsAttempted", "displayValue": "12-15"},
                {"name": "offensiveRebounds", "displayValue": "9"},
                {"name": "defensiveRebounds", "displayValue": "22"},
                {"name": "totalRebounds", "displayValue": "31"},
                {"name": "assists", "displayValue": "15"}, {"name": "steals", "displayValue": "7"},
                {"name": "blocks", "displayValue": "3"}, {"name": "totalTurnovers", "displayValue": "11"},
                {"name": "fouls", "displayValue": "18"}]},
            {"team": {"id": "22"}, "homeAway": "away", "statistics": []},
        ],
        "players": [
            {"team": {"id": "11"}, "statistics": [{
                "keys": ["minutes", "points", "fieldGoalsMade-fieldGoalsAttempted",
                         "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
                         "freeThrowsMade-freeThrowsAttempted", "rebounds", "assists", "turnovers",
                         "steals", "blocks", "offensiveRebounds", "defensiveRebounds", "fouls"],
                "athletes": [
                    {"athlete": {"id": "a1", "displayName": "Al Alpha"}, "starter": True,
                     "didNotPlay": False,
                     "stats": ["34", "20", "7-11", "0-1", "6-8", "4", "3", "4", "1", "2", "1", "3", "2"]},
                    {"athlete": {"id": "a2", "displayName": "Ben Bench"}, "starter": False,
                     "didNotPlay": True, "reason": "DNP - Injury",
                     "stats": []},
                ]}]},
        ],
    },
}


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("NCAAB_STRYKE_DATA", str(tmp_path))
    rs = RawStore(tmp_path / "raw")
    rs.put("espn_scoreboard", "20250115", json.dumps(SB).encode(), url="u", status=200,
           request_sent_at_ns=1, received_at_ns=1_800_000_000_000_000_000)   # ~2027: a backfill fetch
    rs.put("espn_summary", "999001", json.dumps(SUM).encode(), url="u", status=200,
           request_sent_at_ns=1, received_at_ns=1_800_000_000_000_000_000)
    return tmp_path


def test_load_season_normalizes(root):
    from ncaab.stryke.ingest.load import load_season
    stats = load_season("2024-25", log=lambda *a: None)
    assert stats == {"games": 1, "team_game": 2, "player_game": 2, "plays": 2, "skipped": 0,
                     "plays_shared_espn_seq": 0, "plays_duplicate_id_dropped": 0}
    from ncaab.stryke.config import db_path
    from ncaab.stryke.store.db import open_db
    con = open_db(db_path(), read_only=True)
    g = con.execute("SELECT season, home_team_id, away_team_id, home_score, away_score, periods, "
                    "pit_basis, home_conf_id FROM games").fetchone()
    assert g == ("2024-25", "11", "22", 80, 70, 2, "reconstructed", "5")
    # PIT: backfilled game -> last play wallclock + 3 h, not the fetch time
    pit, last_w = con.execute("SELECT pit_known_at_ns, last_play_wallclock_ns FROM games").fetchone()
    assert pit == last_w + 3 * 3600 * 1_000_000_000
    row = con.execute("SELECT clock_seconds, scoring, coordinate_x FROM plays WHERE seq = 0").fetchone()
    assert row == (1180.0, True, 25.0)
    tg = con.execute("SELECT fgm, fga, fg3m, oreb, tov, pf, points FROM team_game WHERE team_id='11'").fetchone()
    assert tg == (30, 60, 8, 9, 11, 18, 80)
    pg = con.execute("SELECT starter, minutes, pts, fgm FROM player_game WHERE athlete_id='a1'").fetchone()
    assert pg == (True, 34.0, 20, 7)
    dnp = con.execute("SELECT did_not_play, dnp_reason, minutes FROM player_game WHERE athlete_id='a2'").fetchone()
    assert dnp == (True, "DNP - Injury", None)
    # season-versioned conference membership derived from games, never hardcoded
    tc = dict(con.execute("SELECT team_id, conference_group_id FROM team_conference").fetchall())
    assert tc == {"11": "5", "22": "6"}
    con.close()


def test_identities_and_availability(root):
    from ncaab.stryke.availability.feed import derive_from_box
    from ncaab.stryke.config import db_path
    from ncaab.stryke.identities.build import build_identities
    from ncaab.stryke.ingest.load import load_season
    from ncaab.stryke.store.db import open_db, writer_lock

    load_season("2024-25", log=lambda *a: None)
    # a transfer: same athlete id on another team in the next season's roster
    with writer_lock(db_path()):
        con = open_db(db_path(), read_only=False)
        con.execute("INSERT INTO rosters VALUES ('2025-26','33','a1','Al Alpha','5','G',75,190,'Junior',2,"
                    "'X','Y',1)")
        con.execute("INSERT INTO rosters VALUES ('2025-26','33','zz','Al Alpha','6','F',78,210,'Senior',3,"
                    "'X','Y',1)")   # duplicate name, different id
        con.close()
    counts = build_identities(log=lambda *a: None)
    assert counts["teams"] >= 2 and counts["players"] >= 3
    con = open_db(db_path(), read_only=True)
    a1 = con.execute("SELECT first_seen_season, last_seen_season, transfer, duplicate_name "
                     "FROM identity_players WHERE espn_athlete_id='a1'").fetchone()
    assert a1 == ("2024-25", "2025-26", True, True)
    zz = con.execute("SELECT transfer, duplicate_name FROM identity_players WHERE espn_athlete_id='zz'").fetchone()
    assert zz == (False, True)
    con.close()

    out = derive_from_box(season="2024-25", log=lambda *a: None)
    assert out["signals"] == 1
    con = open_db(db_path(), read_only=True)
    sig = con.execute("SELECT athlete_id, status, confirmation, source FROM availability_signals").fetchone()
    assert sig == ("a2", "dnp", "confirmed", "espn_summary_box")
    con.close()


def test_export_manifest(root):
    from ncaab.stryke.config import exports_dir
    from ncaab.stryke.export import export
    from ncaab.stryke.ingest.load import load_season
    load_season("2024-25", log=lambda *a: None)
    man = export(log=lambda *a: None)
    assert man["league"] == "ncaab-m"
    assert man["parts"]["games"]["rows"] == 1
    # shots: field-goal attempts of the newest season only, free throws excluded (public shot charts)
    assert "shots" in man["parts"]
    import duckdb
    shots = duckdb.connect().execute(f"SELECT count(*), count(*) FILTER (WHERE text ILIKE '%free throw%') "
                                     f"FROM read_parquet('{man['parts']['shots']['path']}')").fetchone()
    assert shots[1] == 0 and shots[0] == man["parts"]["shots"]["rows"]
    assert (exports_dir() / "LATEST.json").exists()
    import hashlib
    from pathlib import Path
    p = Path(man["parts"]["games"]["path"])
    assert hashlib.sha256(p.read_bytes()).hexdigest() == man["parts"]["games"]["sha256"]


# Real case (raw ESPN summary of game 401721342, Oregon 73 - Ohio State 71, 2025-01-09, the last three plays
# verbatim minus unused fields): ESPN gives 'End Period' and 'End Game' the SAME sequenceNumber 102999911
# with DISTINCT play ids. It crashed the 2026-11-03 backfill with a duplicate-key error on (game_id, seq).
DUP_SEQ_PLAYS = [
    {"id": "401721342102999906", "sequenceNumber": "102999908", "type": {"id": "579", "text": "ShortTimeOut"},
     "text": "Ohio State  Timeout", "awayScore": 73, "homeScore": 71, "period": {"number": 2},
     "clock": {"displayValue": "0:00"}, "scoringPlay": False, "scoreValue": 0, "team": {"id": "194"},
     "shootingPlay": False, "wallclock": "2025-01-10T01:12:58Z"},
    {"id": "401721342102999902", "sequenceNumber": "102999911", "type": {"id": "412", "text": "End Period"},
     "text": "End of 2nd half", "awayScore": 73, "homeScore": 71, "period": {"number": 2},
     "clock": {"displayValue": "0:00"}, "scoringPlay": False, "scoreValue": 0, "shootingPlay": False,
     "wallclock": "2025-01-10T01:10:21Z"},
    {"id": "401721342102999911", "sequenceNumber": "102999911", "type": {"id": "402", "text": "End Game"},
     "text": "End of Game", "awayScore": 73, "homeScore": 71, "period": {"number": 2},
     "clock": {"displayValue": "0:00"}, "scoringPlay": False, "scoreValue": 0, "shootingPlay": False,
     "wallclock": "2025-01-10T01:13:11Z"},
]


def test_shared_espn_sequence_number_keeps_both_plays(root):
    """Regression (backfill crash 2026-11-03): two distinct plays sharing an ESPN sequenceNumber are both
    kept, keyed by ordinal position, with ESPN's number preserved; a repeated play id is dropped once."""
    from ncaab.stryke.config import db_path
    from ncaab.stryke.ingest.load import load_season
    from ncaab.stryke.store.db import open_db

    doc = dict(SUM)
    doc["plays"] = DUP_SEQ_PLAYS + [dict(DUP_SEQ_PLAYS[-1])]   # + a true duplicate of the last play id
    RawStore(root / "raw").put("espn_summary", "999001", json.dumps(doc).encode(), url="u", status=200,
                               request_sent_at_ns=2, received_at_ns=1_800_000_000_000_000_001)
    stats = load_season("2024-25", log=lambda *a: None)
    assert stats["plays"] == 3
    assert stats["plays_shared_espn_seq"] == 1
    assert stats["plays_duplicate_id_dropped"] == 1
    con = open_db(db_path(), read_only=True)
    rows = con.execute("SELECT seq, play_id, espn_seq, type_text FROM plays ORDER BY seq").fetchall()
    con.close()
    assert rows == [
        (0, "401721342102999906", 102999908, "ShortTimeOut"),
        (1, "401721342102999902", 102999911, "End Period"),
        (2, "401721342102999911", 102999911, "End Game"),
    ]
    # a reload of the same season is idempotent (season rows are replaced, never duplicated)
    assert load_season("2024-25", log=lambda *a: None)["plays"] == 3


def test_open_db_migrates_plays_without_espn_seq(tmp_path, monkeypatch):
    """Stores created before 2026-11-04 have no plays.espn_seq; a writer open adds it in place."""
    import duckdb
    monkeypatch.setenv("NCAAB_STRYKE_DATA", str(tmp_path))
    from ncaab.stryke.config import db_path
    from ncaab.stryke.store.db import open_db
    db_path().parent.mkdir(parents=True)
    con = duckdb.connect(str(db_path()))
    con.execute("CREATE TABLE plays (season TEXT, game_id TEXT, seq BIGINT, play_id TEXT, period INTEGER, "
                "PRIMARY KEY (game_id, seq))")
    con.execute("INSERT INTO plays VALUES ('2024-25','g',0,'p',1)")
    con.close()
    con = open_db(db_path(), read_only=False)
    cols = [r[0] for r in con.execute("DESCRIBE plays").fetchall()]
    assert "espn_seq" in cols
    assert con.execute("SELECT count(*) FROM plays").fetchone()[0] == 1
    con.close()
