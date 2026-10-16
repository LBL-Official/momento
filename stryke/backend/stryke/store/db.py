"""DuckDB analytical store. One table per reconstructed object; every row carries gid so a game is replaced
atomically (idempotent re-ingest after a formula change or a feed correction).

All rates are computed at query time from counting columns, so any filter (season, competition, date cutoff,
opponent, home/away, lineup) stays internally consistent. NULL = not available; 0 = observed zero.
"""
from __future__ import annotations

import datetime as dt
import threading
from pathlib import Path

import duckdb
import pyarrow as pa

from .. import config

SCHEMAS: dict[str, list[tuple[str, str]]] = {
    "games": [("gid", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("date", "DATE"), ("tip", "TIMESTAMPTZ"),
              ("home", "VARCHAR"), ("away", "VARCHAR"), ("home_id", "BIGINT"), ("away_id", "BIGINT"), ("status", "INTEGER"),
              ("status_text", "VARCHAR"), ("home_pts", "INTEGER"), ("away_pts", "INTEGER"), ("periods", "INTEGER"),
              ("length_s", "DOUBLE"), ("arena", "VARCHAR"), ("attendance", "INTEGER"), ("inferred_gaps", "INTEGER"),
              ("n_events", "INTEGER"), ("n_possessions", "INTEGER"), ("max_min_diff", "DOUBLE"), ("max_pts_diff", "INTEGER"),
              ("segments_not_5v5", "INTEGER"), ("final", "BOOLEAN"), ("final_at", "TIMESTAMPTZ"), ("source_box", "VARCHAR"), ("source_pbp", "VARCHAR"),
              ("fetched_at", "VARCHAR"), ("ingested_at", "TIMESTAMPTZ"), ("engine_version", "VARCHAR")],
    "team_game": [("gid", "VARCHAR"), ("team", "VARCHAR"), ("team_id", "BIGINT"), ("opp", "VARCHAR"), ("home", "BOOLEAN"), ("pts", "INTEGER")]
                 + [(f"box_{k}", "INTEGER") for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")]
                 + [(f"pbp_{k}", "INTEGER") for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")]
                 + [("poss", "INTEGER"), ("poss_formula", "DOUBLE"), ("starters", "VARCHAR"), ("q_pts", "VARCHAR"), ("bench_pts", "INTEGER"),
                    ("pitp", "INTEGER"), ("fastbreak_pts", "INTEGER"), ("second_chance_pts", "INTEGER")],
    "player_game": [("gid", "VARCHAR"), ("pid", "BIGINT"), ("team", "VARCHAR"), ("opp", "VARCHAR"), ("home", "BOOLEAN"), ("name", "VARCHAR"),
                    ("name_i", "VARCHAR"), ("first_name", "VARCHAR"), ("last_name", "VARCHAR"), ("pos", "VARCHAR"), ("jersey", "VARCHAR"),
                    ("starter", "BOOLEAN"), ("status", "VARCHAR"), ("dnp", "VARCHAR"), ("dnp_desc", "VARCHAR"), ("played", "BOOLEAN"),
                    ("order", "INTEGER"), ("min", "DOUBLE"), ("min_box", "DOUBLE"), ("pm", "INTEGER"), ("pm_box", "DOUBLE"),
                    ("stints", "VARCHAR"), ("q_min", "VARCHAR"), ("on_sec", "DOUBLE")]
                   + [(f"box_{k}", "INTEGER") for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")]
                   + [(k, "INTEGER") for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "ast", "stl", "blk", "tov", "pf", "pts")]
                   + [(f"on_{k}_{s}", "INTEGER") for s in ("t", "o") for k in ("fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb", "tov", "pts", "poss")],
    "segments": [("gid", "VARCHAR"), ("seg_idx", "INTEGER"), ("period", "INTEGER"), ("start_s", "DOUBLE"), ("end_s", "DOUBLE"),
                 ("home_lineup", "VARCHAR"), ("away_lineup", "VARCHAR"), ("home_n", "INTEGER"), ("away_n", "INTEGER"),
                 ("home_pts", "INTEGER"), ("away_pts", "INTEGER"), ("home_poss", "INTEGER"), ("away_poss", "INTEGER"), ("n_events", "INTEGER")],
    "events": [("gid", "VARCHAR"), ("action_number", "INTEGER"), ("order_number", "INTEGER"), ("period", "INTEGER"), ("clock_s", "DOUBLE"),
               ("elapsed_s", "DOUBLE"), ("team", "VARCHAR"), ("pid", "BIGINT"), ("action_type", "VARCHAR"), ("sub_type", "VARCHAR"),
               ("descriptor", "VARCHAR"), ("qualifiers", "VARCHAR"), ("shot_result", "VARCHAR"), ("score_home", "INTEGER"),
               ("score_away", "INTEGER"), ("possession", "VARCHAR"), ("description", "VARCHAR"), ("assist_pid", "BIGINT"),
               ("block_pid", "BIGINT"), ("steal_pid", "BIGINT"), ("foul_drawn_pid", "BIGINT"), ("home_lineup", "VARCHAR"),
               ("away_lineup", "VARCHAR"), ("seg_idx", "INTEGER"), ("poss_idx", "INTEGER"), ("edited", "VARCHAR"), ("time_actual", "VARCHAR")],
    "possessions": [("gid", "VARCHAR"), ("poss_idx", "INTEGER"), ("period", "INTEGER"), ("off", "VARCHAR"), ("def", "VARCHAR"),
                    ("start_s", "DOUBLE"), ("end_s", "DOUBLE"), ("pts", "INTEGER"), ("pts_tech_def", "INTEGER"), ("fga", "INTEGER"),
                    ("fgm", "INTEGER"), ("fg3a", "INTEGER"), ("fta", "INTEGER"), ("ftm", "INTEGER"), ("oreb", "INTEGER"), ("tov", "INTEGER"),
                    ("outcome", "VARCHAR"), ("end_pid", "BIGINT"), ("end_kind", "VARCHAR"), ("start_event", "INTEGER"), ("end_event", "INTEGER"),
                    ("score_diff_start", "INTEGER"), ("off_lineup", "VARCHAR"), ("def_lineup", "VARCHAR")],
    "shots": [("gid", "VARCHAR"), ("action_number", "INTEGER"), ("period", "INTEGER"), ("clock_s", "DOUBLE"), ("elapsed_s", "DOUBLE"),
              ("team", "VARCHAR"), ("opp", "VARCHAR"), ("pid", "BIGINT"), ("is3", "BOOLEAN"), ("made", "BOOLEAN"), ("pts", "INTEGER"),
              ("x", "DOUBLE"), ("y", "DOUBLE"), ("dist", "DOUBLE"), ("angle", "DOUBLE"), ("zone", "VARCHAR"), ("zone11", "VARCHAR"),
              ("area", "VARCHAR"), ("area_detail", "VARCHAR"), ("sub_type", "VARCHAR"), ("descriptor", "VARCHAR"), ("qualifiers", "VARCHAR"),
              ("mech_class", "VARCHAR")]
             + [(f"m_{k}", "BOOLEAN") for k in ("dunk", "layup", "hook", "jump", "floater", "running", "pullup", "stepback", "turnaround",
                                                 "fadeaway", "driving", "cutting", "alley_oop", "tip", "putback", "bank", "reverse",
                                                 "fastbreak", "second_chance", "from_turnover", "assisted")]
             + [("assist_pid", "BIGINT"), ("block_pid", "BIGINT"), ("off_lineup", "VARCHAR"), ("def_lineup", "VARCHAR"), ("seg_idx", "INTEGER"),
                ("poss_idx", "INTEGER"), ("score_diff", "INTEGER"), ("and_one", "BOOLEAN"), ("shot_clock", "DOUBLE")],
    "ft_trips": [("gid", "VARCHAR"), ("trip_idx", "INTEGER"), ("period", "INTEGER"), ("elapsed_s", "DOUBLE"), ("team", "VARCHAR"),
                 ("pid", "BIGINT"), ("type", "VARCHAR"), ("n", "INTEGER"), ("made", "INTEGER"), ("poss_idx", "INTEGER"), ("seg_idx", "INTEGER"),
                 ("possession_ending", "BOOLEAN")],
    "ingest_log": [("at", "TIMESTAMPTZ"), ("gid", "VARCHAR"), ("action", "VARCHAR"), ("note", "VARCHAR")],
}
GAME_TABLES = [t for t in SCHEMAS if t != "ingest_log"]
INDEXES = [
    "CREATE INDEX IF NOT EXISTS ix_games_season ON games (season, stype, date)",
    "CREATE INDEX IF NOT EXISTS ix_pg_pid ON player_game (pid)",
    "CREATE INDEX IF NOT EXISTS ix_pg_team ON player_game (team)",
    "CREATE INDEX IF NOT EXISTS ix_shots_pid ON shots (pid)",
    "CREATE INDEX IF NOT EXISTS ix_poss_gid ON possessions (gid)",
    "CREATE INDEX IF NOT EXISTS ix_events_gid ON events (gid)",
]
ENGINE_VERSION = "recon-1.0.3"   # 1.0.3: one-action substitutions (`subsInPersonId`, early 2019-20 liveData) put the incoming player on court; other seasons reconstruct identically

_lock = threading.RLock()
_conn: duckdb.DuckDBPyConnection | None = None
_path: Path | None = None


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """Process-wide connection (DuckDB allows one writer per file). Use cursor() for per-thread reads."""
    global _conn, _path
    path = path or config.DB_PATH
    with _lock:
        if _conn is None or _path != path:
            path.parent.mkdir(parents=True, exist_ok=True)
            _conn = duckdb.connect(str(path))
            _conn.execute("SET threads TO 4")
            _path = path
            ensure_schema(_conn)
        return _conn


def cursor() -> duckdb.DuckDBPyConnection:
    return connect().cursor()


def ensure_schema(c: duckdb.DuckDBPyConnection) -> None:
    for t, cols in SCHEMAS.items():
        c.execute(f"CREATE TABLE IF NOT EXISTS {t} ({', '.join(f'\"{n}\" {ty}' for n, ty in cols)})")
    # additive migrations for stores created by earlier versions
    for t, cols in SCHEMAS.items():
        have = {r[1] for r in c.execute(f"PRAGMA table_info('{t}')").fetchall()}
        for n, ty in cols:
            if n not in have:
                c.execute(f'ALTER TABLE {t} ADD COLUMN "{n}" {ty}')
    for ix in INDEXES:
        c.execute(ix)
    c.execute("""CREATE OR REPLACE VIEW game_dates AS SELECT gid, season, stype, date, tip, home, away, final FROM games""")


def _arrow(table: str, rows: list[dict]) -> pa.Table:
    cols = SCHEMAS[table]
    data = {}
    for n, ty in cols:
        vals = [r.get(n) for r in rows]
        if ty == "DATE":
            vals = [dt.date.fromisoformat(v) if isinstance(v, str) and v else None for v in vals]
            data[n] = pa.array(vals, pa.date32())
        elif ty == "TIMESTAMPTZ":
            out = []
            for v in vals:
                if isinstance(v, str) and v:
                    try:
                        out.append(dt.datetime.fromisoformat(v.replace("Z", "+00:00")))
                    except ValueError:
                        out.append(None)
                elif isinstance(v, dt.datetime):
                    out.append(v)
                else:
                    out.append(None)
            data[n] = pa.array(out, pa.timestamp("us", tz="UTC"))
        elif ty in ("INTEGER", "BIGINT"):
            data[n] = pa.array([int(v) if v is not None and v is not False and v is not True else (int(v) if isinstance(v, bool) else None) for v in vals],
                               pa.int64())
        elif ty == "DOUBLE":
            data[n] = pa.array([float(v) if v is not None else None for v in vals], pa.float64())
        elif ty == "BOOLEAN":
            data[n] = pa.array([bool(v) if v is not None else None for v in vals], pa.bool_())
        else:
            data[n] = pa.array([str(v) if v is not None else None for v in vals], pa.string())
    return pa.table(data)


def upsert_results(results: list[dict], c: duckdb.DuckDBPyConnection | None = None) -> None:
    """Replace every table's rows for each game in `results` (output of reconstruct.game.build) in one transaction."""
    if not results:
        return
    c = c or connect()
    now = dt.datetime.now(dt.timezone.utc)
    gids = [r["game"]["gid"] for r in results]
    batches: dict[str, list[dict]] = {t: [] for t in GAME_TABLES}
    for r in results:
        g = dict(r["game"])
        prov = r.get("provenance") or {}
        g.update(source_box=prov.get("box"), source_pbp=prov.get("pbp"), fetched_at=prov.get("fetched_at"),
                 ingested_at=now, engine_version=r.get("engine_version") or ENGINE_VERSION)
        batches["games"].append(g)
        for t in ("team_game", "player_game", "segments", "events", "possessions", "shots", "ft_trips"):
            batches[t].extend(r.get(t) or [])
    with _lock:
        c.execute("BEGIN")
        try:
            gid_tbl = pa.table({"gid": pa.array(gids, pa.string())})
            c.register("_gids", gid_tbl)
            for t in GAME_TABLES:
                c.execute(f"DELETE FROM {t} WHERE gid IN (SELECT gid FROM _gids)")
            for t, rows in batches.items():
                if rows:
                    tbl = _arrow(t, rows)
                    c.register(f"_in_{t}", tbl)
                    cols = ", ".join(f'"{n}"' for n, _ in SCHEMAS[t])
                    c.execute(f"INSERT INTO {t} ({cols}) SELECT {cols} FROM _in_{t}")
                    c.unregister(f"_in_{t}")
            c.register("_log", pa.table({"at": pa.array([now] * len(gids), pa.timestamp("us", tz="UTC")),
                                         "gid": pa.array(gids, pa.string()), "action": pa.array(["upsert"] * len(gids), pa.string()),
                                         "note": pa.array([ENGINE_VERSION] * len(gids), pa.string())}))
            c.execute('INSERT INTO ingest_log ("at", gid, action, note) SELECT "at", gid, action, note FROM _log')
            c.unregister("_log")
            c.unregister("_gids")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise


def delete_games(gids: list[str], note: str, c: duckdb.DuckDBPyConnection | None = None) -> int:
    """Remove every table's rows for the given games in one transaction and log the purge (reason in `note`)."""
    if not gids:
        return 0
    c = c or connect()
    now = dt.datetime.now(dt.timezone.utc)
    with _lock:
        c.execute("BEGIN")
        try:
            c.register("_gids", pa.table({"gid": pa.array(gids, pa.string())}))
            for t in GAME_TABLES:
                c.execute(f"DELETE FROM {t} WHERE gid IN (SELECT gid FROM _gids)")
            c.register("_log", pa.table({"at": pa.array([now] * len(gids), pa.timestamp("us", tz="UTC")), "gid": pa.array(gids, pa.string()),
                                         "action": pa.array(["purge"] * len(gids), pa.string()), "note": pa.array([note[:200]] * len(gids), pa.string())}))
            c.execute('INSERT INTO ingest_log ("at", gid, action, note) SELECT "at", gid, action, note FROM _log')
            c.unregister("_log")
            c.unregister("_gids")
            c.execute("COMMIT")
        except Exception:
            c.execute("ROLLBACK")
            raise
    return len(gids)


def stored_gids(c: duckdb.DuckDBPyConnection | None = None) -> dict[str, str]:
    c = c or cursor()
    return {g: v for g, v in c.execute("SELECT gid, engine_version FROM games WHERE final").fetchall()}


def coverage(c: duckdb.DuckDBPyConnection | None = None) -> list[dict]:
    c = c or cursor()
    rows = c.execute("""SELECT season, stype, count(*) n, min(date) first_date, max(date) last_date, sum(inferred_gaps) gaps,
                               max(max_min_diff) max_min_diff, sum(CASE WHEN segments_not_5v5 > 0 THEN 1 ELSE 0 END) n_bad_seg,
                               count(DISTINCT CASE WHEN final THEN gid END) n_final
                        FROM games GROUP BY 1,2 ORDER BY 1,2""").fetchall()
    return [dict(zip(("season", "stype", "games", "first", "last", "inferred_gaps", "max_min_diff", "games_with_non_5v5", "final"), r)) for r in rows]


def q(sql: str, params: list | tuple | None = None, c: duckdb.DuckDBPyConnection | None = None) -> list[dict]:
    c = c or cursor()
    cur = c.execute(sql, params or [])
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]
