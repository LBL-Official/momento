"""Synthetic STRYKE-NCAAB-shaped DuckDB for the M2/M3/M4 tests: 30 teams, 10 games/day, latent team strength, box scores + plays.
`make_db(path, garbage_from=date)` produces a DB that is IDENTICAL for games dated < garbage_from and DIFFERENT (different random draws) from that
date on: the PIT leakage tests compare model output on the two DBs for a target dated garbage_from."""
from __future__ import annotations

import csv
import datetime as dt
import tempfile
from pathlib import Path

import duckdb
import numpy as np

START = dt.date(2026, 11, 1)
NT, GPD, DAYS = 30, 10, 62


def make_db(path: Path, garbage_from: dt.date | None = None, season: str = "2026-27") -> Path:
    if Path(path).exists():
        Path(path).unlink()
    con = duckdb.connect(str(path))
    con.execute("""CREATE TABLE games (season VARCHAR, game_id VARCHAR, date_et DATE, date_utc TIMESTAMP, completed BOOLEAN, periods INTEGER, neutral_site BOOLEAN,
                   home_team_id VARCHAR, away_team_id VARCHAR, home_score INTEGER, away_score INTEGER, pit_known_at_ns BIGINT, last_play_wallclock_ns BIGINT)""")
    con.execute("""CREATE TABLE team_game (season VARCHAR, game_id VARCHAR, team_id VARCHAR, home BOOLEAN, points INTEGER, fgm INTEGER, fga INTEGER, fg3m INTEGER, fg3a INTEGER,
                   ftm INTEGER, fta INTEGER, oreb INTEGER, dreb INTEGER, reb INTEGER, ast INTEGER, stl INTEGER, blk INTEGER, tov INTEGER, pf INTEGER)""")
    con.execute("""CREATE TABLE player_game (season VARCHAR, game_id VARCHAR, team_id VARCHAR, athlete_id VARCHAR, minutes DOUBLE, starter BOOLEAN, did_not_play BOOLEAN)""")
    con.execute("""CREATE TABLE plays (season VARCHAR, game_id VARCHAR, seq BIGINT, period INTEGER, clock_seconds DOUBLE, type_text VARCHAR, text VARCHAR, team_id VARCHAR,
                   scoring BOOLEAN, score_value INTEGER, home_score INTEGER, away_score INTEGER, shooting BOOLEAN, coordinate_x DOUBLE, coordinate_y DOUBLE)""")
    strength = np.random.default_rng(1).normal(0, 6, NT)
    tmp = Path(tempfile.mkdtemp())
    fh = {k: open(tmp / f"{k}.csv", "w", newline="") for k in ("games", "team_game", "player_game", "plays")}
    out = {k: csv.writer(f) for k, f in fh.items()}
    for day in range(DAYS):
        d = START + dt.timedelta(days=day)
        garbage = garbage_from is not None and d >= garbage_from
        sched = np.random.default_rng(100 + day)             # same pairings in both DBs
        order = sched.permutation(NT)
        rng = np.random.default_rng(5000 + day + (777_000 if garbage else 0))
        for gi in range(GPD):
            h, a = int(order[2 * gi]), int(order[2 * gi + 1])
            gid = f"{day:03d}{gi:02d}"
            neutral = bool(sched.random() < 0.1)
            marg = strength[h] - strength[a] + (0 if neutral else 4) + rng.normal(0, 11)
            tot = 148 + rng.normal(0, 12)
            hp, ap = int(round((tot + marg) / 2)), int(round((tot - marg) / 2))
            if hp == ap:
                hp += 1
            ts = int(dt.datetime(d.year, d.month, d.day, 19, tzinfo=dt.timezone.utc).timestamp() * 1e9)
            out["games"].writerow([season, gid, d, f"{d} 19:00:00", True, 2, neutral, h, a, hp, ap, ts + 3 * 3600 * 10**9, ts + 3 * 3600 * 10**9])
            for tid, home, pts in ((h, True, hp), (a, False, ap)):
                fga = int(rng.integers(52, 66)); fg3a = int(rng.integers(18, 28)); fgm = int(min(fga - 1, max(10, round(pts * 0.28 + rng.normal(0, 2))))); fg3m = int(min(fg3a, max(2, fgm // 4)))
                ftm = int(max(0, pts - 2 * fgm - fg3m)); fta = ftm + int(rng.integers(2, 8)); oreb = int(rng.integers(6, 14)); tov = int(rng.integers(8, 16))
                out["team_game"].writerow([season, gid, tid, home, pts, fgm, fga, fg3m, fg3a, ftm, fta, oreb, int(rng.integers(18, 28)), 0, int(rng.integers(8, 16)), 5, 3, tov, 15])
                for pl in range(9):
                    out["player_game"].writerow([season, gid, tid, f"{tid}-{pl}", float(max(0, 32 - 3.4 * pl + rng.normal(0, 3))) if rng.random() > 0.05 else 0.0, pl < 5, False])
            # plays: ~170 shots/rebounds/fouls/turnovers with coordinates, alternating possessions
            seq, hs, as_, per, clk, tm = 0, 0, 0, 1, 1200.0, int(rng.integers(0, 2))
            kinds = ["JumpShot", "LayUpShot", "DunkShot", "MadeFreeThrow", "Offensive Rebound", "Defensive Rebound", "Lost Ball Turnover", "PersonalFoul"]
            probs = np.array([.34, .2, .03, .12, .08, .12, .06, .05]); probs /= probs.sum()
            while per <= 2:
                kd = kinds[int(rng.choice(len(kinds), p=probs))]
                clk -= float(rng.uniform(4, 24))
                if clk <= 0:
                    per += 1; clk = 1200.0; tm = int(rng.integers(0, 2)); continue
                tid = h if tm == 0 else a
                scoring, sv, shoot, x, y = False, 0, False, None, None
                if kd in ("JumpShot", "LayUpShot", "DunkShot"):
                    shoot = True; x = float(rng.uniform(0, 50)); y = float(rng.uniform(2, 45) if rng.random() < .5 else 94 - rng.uniform(2, 45))
                    scoring = bool(rng.random() < 0.45); sv = 3 if (kd == "JumpShot" and rng.random() < .35) else 2
                elif kd == "MadeFreeThrow":
                    scoring, sv = bool(rng.random() < 0.7), 1
                if scoring:
                    if tm == 0: hs += sv
                    else: as_ += sv
                out["plays"].writerow([season, gid, seq, per, clk, kd, "three point jumper" if sv == 3 else "x", tid, scoring, sv if scoring else 0, hs, as_, shoot, x, y])
                seq += 1
                if kd in ("Lost Ball Turnover", "Defensive Rebound") or scoring or kd == "PersonalFoul":
                    tm = 1 - tm
    for f in fh.values():
        f.close()
    for k in ("games", "team_game", "player_game", "plays"):
        con.execute(f"COPY {k} FROM '{tmp / (k + '.csv')}' (FORMAT csv)")
    con.close()
    return Path(path)
