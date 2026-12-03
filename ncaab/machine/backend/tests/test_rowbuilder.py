"""rowbuilder: store -> team-game rows, PIT filter, cache reuse, fit_from_store."""
from __future__ import annotations

import datetime as dt

import duckdb
import pytest

from ncaab_machine import releases as R, rowbuilder as RB


def make_db(path, n_games=60):
    c = duckdb.connect(str(path))
    c.execute("""create table games (season varchar, game_id varchar, date_et date, completed boolean, home_team_id varchar, away_team_id varchar,
                 home_score int, away_score int, neutral_site boolean, conference_competition boolean, home_conf_id varchar, away_conf_id varchar,
                 venue_state varchar, periods int)""")
    c.execute("""create table plays (game_id varchar, seq bigint, period int, clock_seconds double, type_text varchar, team_id varchar,
                 scoring boolean, score_value int, shooting boolean, text varchar)""")
    for g in range(n_games):
        date = dt.date(2026, 11, 3) + dt.timedelta(days=g // 4)
        h, a = f"T{g % 8}", f"T{(g + 3) % 8}"
        c.execute("insert into games values ('2026-27', ?, ?, true, ?, ?, 70, 66, false, false, '2', '2', 'TX', 2)", [f"g{g}", date, h, a])
        seq, clock = 0, 1200.0
        for k in range(160):                      # 160 alternating plays: made 2s / misses + def rebounds / turnovers
            tm = h if k % 2 == 0 else a
            rows = [("JumpShot", tm, True, 2, True, "makes jumper")] if k % 3 == 0 else [("JumpShot", tm, False, 2, True, "misses jumper"),
                                                                                             ("Defensive Rebound", a if tm == h else h, False, 0, False, "rebound")]
            for tt, team, sc, v, sh, tx in rows:
                c.execute("insert into plays values (?,?,?,?,?,?,?,?,?,?)", [f"g{g}", seq, 1 if clock > 0 else 2, max(clock, 1.0), tt, team, sc, v, sh, tx]); seq += 1
            clock -= 7.0
    c.close()


def test_rows_pit_cache_and_fit(tmp_path):
    db, cache = tmp_path / "s.duckdb", tmp_path / "cache.jsonl"
    make_db(db)
    st = {}
    rows = RB.build_rows(db, "2026-27", cache=cache, stats=st)
    assert st["games"] == 60 and len(rows) == 120 and st["newly_parsed"] == 60
    r = rows[0]
    for k in ("poss", "fg2a", "fg2m", "fg3a", "fta", "ft_trips", "tov", "oreb_cont", "and1", "team_conf", "venue_state", "home", "neutral", "date"):
        assert k in r
    st2 = {}
    early = RB.build_rows(db, "2026-27", before_date="2026-11-10", cache=cache, stats=st2)
    assert st2["newly_parsed"] == 0 and all(x["date"] < "2026-11-10" for x in early) and 0 < len(early) < len(rows)   # PIT + cache reuse
    spec = R.load("ncaab-machine-mcs1/1.0.0")
    cs, _, fst = R.fit_from_store(spec, db, "2026-11-12", cache=cache)
    assert cs.train_through < "2026-11-12" and cs.status == "FITTED" and fst["last_date"] == cs.train_through
    with pytest.raises(R.ReleaseError):
        R.fit_from_store(spec, db, "2026-10-01", cache=cache)
