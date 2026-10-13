"""SQLite store (DATA/nba.sqlite): the queryable copy of the normalized game records.

Tables (stable keys: NBA gameId, personId, team tricode):
    games         one row per game: date, teams, score, possessions, source, record hash, ingested_at
    teams         tricode, NBA team id, last seen
    players       personId, name, position, last team, first / last game date
    team_game     (gid, tri): team counting stats, the opponent's, possessions, starters, bench points, points by period
    player_game   (gid, pid): box line (official boxscore; `src` = 'box', or 'pbp' when only the play-by-play
                  was available), minutes from stints, on-court team / opponent counting stats, minutes and points
                  by period, clutch, stints (JSON)
    lineup_game   (gid, tri, lineup): 5-man unit seconds, points and possessions for / against
    ingest_log    every upsert with its source and hash

Only counting stats are stored; every rate (TS%, USG%, per-36, per-100, ratings, on/off) is computed from sums so
any filter (season, dates, opponent, home / away, starter) stays consistent. NULL means not available (for example
on-court stats of a game with no play-by-play); 0 means observed zero.

upsert_game() replaces a game's rows in one transaction (corrections re-ingest cleanly) and skips a record whose
hash is unchanged.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from . import core
from .parse import STATS

OWN = ("pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")
ON = [f"on_{k}_t" for k in STATS] + [f"on_{k}_o" for k in STATS]
TEAM = ("pts", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf")

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS games (gid TEXT PRIMARY KEY, season TEXT, stype TEXT, date TEXT, tip TEXT, home TEXT, away TEXT,
  home_pts INT, away_pts INT, home_poss REAL, away_poss REAL, periods INT, length_s INT, status INT, has_pbp INT, has_box INT,
  inferred_gaps INT, check_json TEXT, source TEXT, fetched_at TEXT, record_hash TEXT, ingested_at TEXT);
CREATE TABLE IF NOT EXISTS teams (tri TEXT PRIMARY KEY, team_id INT, last_date TEXT);
CREATE TABLE IF NOT EXISTS players (pid TEXT PRIMARY KEY, name TEXT, nameI TEXT, pos TEXT, jersey TEXT, last_team TEXT,
  first_date TEXT, last_date TEXT);
CREATE TABLE IF NOT EXISTS team_game (gid TEXT, tri TEXT, opp TEXT, season TEXT, stype TEXT, date TEXT, home INT, win INT,
  {", ".join(f"{k} INT" for k in TEAM)}, poss REAL,
  {", ".join(f"opp_{k} INT" for k in TEAM)}, opp_poss REAL, minutes REAL,
  starters TEXT, bench_pts INT, q_pts TEXT, PRIMARY KEY (gid, tri));
CREATE TABLE IF NOT EXISTS player_game (gid TEXT, pid TEXT, tri TEXT, opp TEXT, season TEXT, stype TEXT, date TEXT,
  home INT, win INT, starter INT, status TEXT, dnp TEXT, src TEXT, min REAL, min_box REAL, pm INT,
  {", ".join(f"{k} INT" for k in OWN)}, on_sec REAL, {", ".join(f"{c} INT" for c in ON)},
  q_min TEXT, q_pts TEXT, cl_sec REAL, cl_pts INT, cl_pf INT, cl_pa INT, stints TEXT, PRIMARY KEY (gid, pid));
CREATE INDEX IF NOT EXISTS pg_pid ON player_game (pid, date);
CREATE INDEX IF NOT EXISTS pg_tri ON player_game (tri, date);
CREATE TABLE IF NOT EXISTS lineup_game (gid TEXT, tri TEXT, season TEXT, stype TEXT, date TEXT, lineup TEXT, sec REAL,
  pts_f INT, pts_a INT, poss_f REAL, poss_a REAL, PRIMARY KEY (gid, tri, lineup));
CREATE INDEX IF NOT EXISTS lg_tri ON lineup_game (tri, date);
CREATE TABLE IF NOT EXISTS ingest_log (at TEXT, gid TEXT, action TEXT, record_hash TEXT, note TEXT);
CREATE VIEW IF NOT EXISTS player_game_adv AS SELECT *,
  CASE WHEN fga + 0.44 * fta > 0 THEN pts / (2.0 * (fga + 0.44 * fta)) END AS ts_pct,
  CASE WHEN fga > 0 THEN (fgm + 0.5 * fg3m) * 1.0 / fga END AS efg_pct,
  CASE WHEN on_fga_t + 0.44 * on_fta_t + on_tov_t > 0
       THEN (fga + 0.44 * fta + tov) / (on_fga_t + 0.44 * on_fta_t + on_tov_t) END AS usg_pct,
  on_fga_t + 0.44 * on_fta_t - on_oreb_t + on_tov_t AS on_poss_t,
  on_fga_o + 0.44 * on_fta_o - on_oreb_o + on_tov_o AS on_poss_o
FROM player_game;
"""


def connect(data: Path = core.DATA) -> sqlite3.Connection:
    data.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(data / "nba.sqlite", timeout=30)
    c.execute("PRAGMA journal_mode=WAL")
    c.executescript(SCHEMA)
    return c


def rec_hash(rec: dict) -> str:
    r = {k: v for k, v in rec.items() if k != "source"}
    return hashlib.sha1(json.dumps(r, sort_keys=True).encode()).hexdigest()[:16]


def _ins(c, table, row: dict):
    c.execute(f"INSERT OR REPLACE INTO {table} ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))


def upsert_game(rec: dict, data: Path = core.DATA, conn: sqlite3.Connection | None = None) -> str:
    """-> 'insert' | 'replace' | 'same'. Only finished games (status 3 or box-less history) belong here."""
    c = conn or connect(data)
    h = rec_hash(rec)
    old = c.execute("SELECT record_hash FROM games WHERE gid=?", (rec["gid"],)).fetchone()
    if old and old[0] == h:
        if conn is None:
            c.close()
        return "same"
    gid, home, away = rec["gid"], rec["home"], rec["away"]
    T = rec["team"]
    has_pbp = rec.get("schema", 1) >= 2 and not rec.get("box_only")
    has_box = any(p.get("box") for p in rec["players"].values()) or bool(rec.get("box_only"))
    now = core.now_utc().isoformat(timespec="seconds")
    with c:
        for t in ("player_game", "team_game", "lineup_game"):
            c.execute(f"DELETE FROM {t} WHERE gid=?", (gid,))
        src = rec.get("source") or {}
        _ins(c, "games", {"gid": gid, "season": rec["season"], "stype": rec["stype"], "date": rec["date"], "tip": rec.get("tip"),
                          "home": home, "away": away, "home_pts": T[home]["pts"], "away_pts": T[away]["pts"],
                          "home_poss": T[home].get("poss"), "away_poss": T[away].get("poss"), "periods": rec.get("periods"),
                          "length_s": rec.get("length_s"), "status": rec.get("status"), "has_pbp": int(has_pbp), "has_box": int(has_box),
                          "inferred_gaps": rec.get("inferred_gaps"), "check_json": json.dumps(rec.get("check")),
                          "source": json.dumps(src), "fetched_at": src.get("fetched_at"), "record_hash": h, "ingested_at": now})
        mins = (rec.get("length_s") or 2880) / 60
        for tri, oth in ((home, away), (away, home)):
            me, op = T[tri], T[oth]
            starters = me.get("starters") or [pid for pid, p in rec["players"].items() if p.get("team") == tri and p.get("starter")]
            bench = sum((p.get("pts") or 0) for pid, p in rec["players"].items() if p.get("team") == tri and pid not in starters)
            row = {"gid": gid, "tri": tri, "opp": oth, "season": rec["season"], "stype": rec["stype"], "date": rec["date"],
                   "home": int(tri == home), "win": int(me["pts"] > op["pts"]) if rec.get("status") == 3 else None}
            for k in TEAM:
                row[k] = me.get(k)
                row[f"opp_{k}"] = op.get(k)
            row.update(poss=me.get("poss"), opp_poss=op.get("poss"), minutes=mins, starters=json.dumps(starters),
                       bench_pts=bench, q_pts=json.dumps(me.get("q_pts")))
            _ins(c, "team_game", row)
            _ins(c, "teams", {"tri": tri, "team_id": rec.get("home_id") if tri == home else rec.get("away_id"), "last_date": rec["date"]})
        for pid, p in rec["players"].items():
            tri = p.get("team")
            if tri not in (home, away):
                continue
            oth = away if tri == home else home
            box = p.get("box")
            own = box if box else (p.get("pbp") if has_pbp else None)
            row = {"gid": gid, "pid": pid, "tri": tri, "opp": oth, "season": rec["season"], "stype": rec["stype"], "date": rec["date"],
                   "home": int(tri == home), "win": int(T[tri]["pts"] > T[oth]["pts"]) if rec.get("status") == 3 else None,
                   "starter": int(bool(p.get("starter"))), "status": p.get("status"), "dnp": p.get("dnp"),
                   "src": "box" if box else ("pbp" if has_pbp else "box-lite"), "min": p.get("min") if has_pbp else p.get("min"),
                   "min_box": (box or {}).get("min", p.get("min_box")), "pm": (box or {}).get("pm", p.get("pm"))}
            for k in OWN:
                row[k] = (own or {}).get(k) if own else (p.get(k) if k in ("pts", "pf") else None)
            on = p.get("on")
            row["on_sec"] = on["sec"] if on else None
            for k in STATS:
                row[f"on_{k}_t"] = on["t"][k] if on else None
                row[f"on_{k}_o"] = on["o"][k] if on else None
            cl = p.get("clutch")
            row.update(q_min=json.dumps(p.get("q_min")), q_pts=json.dumps(p.get("q_pts")),
                       cl_sec=cl["sec"] if cl else None, cl_pts=cl["pts"] if cl else None,
                       cl_pf=cl["pf"] if cl else None, cl_pa=cl["pa"] if cl else None,
                       stints=json.dumps(p.get("stints")) if p.get("stints") is not None else None)
            _ins(c, "player_game", row)
            prev = c.execute("SELECT first_date FROM players WHERE pid=?", (pid,)).fetchone()
            last = c.execute("SELECT last_date, last_team, name, pos FROM players WHERE pid=?", (pid,)).fetchone()
            newer = not last or (last[0] or "") <= rec["date"]
            _ins(c, "players", {"pid": pid, "name": p.get("name") if newer or not last else last[2],
                                "nameI": p.get("nameI"), "pos": (p.get("pos") if newer else last[3]) or (last[3] if last else None),
                                "jersey": p.get("jersey"), "last_team": tri if newer else last[1],
                                "first_date": min(rec["date"], prev[0]) if prev and prev[0] else rec["date"],
                                "last_date": rec["date"] if newer else last[0]})
        for tri, lus in (rec.get("lineups") or {}).items():
            for key, v in lus.items():
                f, a = v["f"], v["a"]
                _ins(c, "lineup_game", {"gid": gid, "tri": tri, "season": rec["season"], "stype": rec["stype"], "date": rec["date"],
                                        "lineup": key, "sec": v["sec"], "pts_f": f["pts"], "pts_a": a["pts"],
                                        "poss_f": f["fga"] + 0.44 * f["fta"] - f["oreb"] + f["tov"],
                                        "poss_a": a["fga"] + 0.44 * a["fta"] - a["oreb"] + a["tov"]})
        _ins(c, "ingest_log", {"at": now, "gid": gid, "action": "replace" if old else "insert", "record_hash": h,
                               "note": f"schema {rec.get('schema', 1)} pbp={int(has_pbp)} box={int(has_box)}"})
    if conn is None:
        c.close()
    return "replace" if old else "insert"


def rebuild(data: Path = core.DATA, log=print) -> dict:
    """Load every stored record into the database (idempotent)."""
    from . import store
    c = connect(data)
    n = {"insert": 0, "replace": 0, "same": 0}
    for season_dir in sorted((data / "games").glob("*")):
        for rec in store.load_season(season_dir.name, data):
            if rec.get("status") not in (3, None) and not rec.get("box_only"):
                continue
            n[upsert_game(rec, data, c)] += 1
        log(season_dir.name, n)
    c.close()
    return n


def coverage(data: Path = core.DATA) -> list[dict]:
    c = connect(data)
    rows = c.execute("""SELECT season, stype, COUNT(*), SUM(has_pbp), SUM(has_box), MIN(date), MAX(date), MAX(ingested_at)
                        FROM games GROUP BY season, stype ORDER BY season, stype""").fetchall()
    c.close()
    return [{"season": r[0], "stype": r[1], "games": r[2], "with_pbp": r[3], "with_box": r[4], "first": r[5], "last": r[6],
             "ingested_at": r[7]} for r in rows]
