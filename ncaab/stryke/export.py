"""Point-in-time Parquet export for the feature store (mirror of the NBA STRYKE export convention:
manifest-listed parts, sha256-checked before reading; the feature store never opens the DuckDB).

Writes <exports>/<snapshot_id>/{games,team_game,player_game,rosters,team_conference,availability,...,shots}.parquet
plus manifest.json, then atomically repoints <exports>/LATEST.json.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from .config import db_path, exports_dir
from .store.db import open_db

TABLES = ["games", "team_game", "player_game", "rosters", "teams", "conferences",
          "team_conference", "availability_signals", "identity_teams", "identity_players"]
# Parts built from a query instead of a whole table. shots: the field-goal attempts of the newest season (free
# throws excluded), verbatim from plays, for the public shot charts (momentosystems-web publish/stryke_ncaab_publish.py).
# Additive: no other consumer reads it. Coordinates are ESPN's: feet, basket at (25, 0), y toward half court.
QUERIES = {
    "shots": """SELECT season, game_id, seq, period, clock_seconds, team_id, athlete_id_1 AS athlete_id,
                       athlete_id_2 AS other_id, type_text, text, scoring AS made, score_value, coordinate_x, coordinate_y
                FROM plays
                WHERE shooting AND type_text <> 'MadeFreeThrow' AND coalesce(text, '') NOT ILIKE '%free throw%'
                  AND season = (SELECT max(season) FROM games)""",
}


def export(*, out_dir: Path | None = None, log=print) -> dict:
    out_root = Path(out_dir or exports_dir())
    snapshot_at_ns = time.time_ns()
    snap_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(snapshot_at_ns / 1e9))
    d = out_root / snap_id
    d.mkdir(parents=True, exist_ok=True)
    con = open_db(db_path(), read_only=True)
    parts = {}
    for t in TABLES:
        p = d / f"{t}.parquet"
        con.execute(f"COPY (SELECT * FROM {t}) TO '{p}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        parts[t] = {"path": str(p), "rows": con.execute(f"SELECT count(*) FROM {t}").fetchone()[0],
                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size}
    for t, sql in QUERIES.items():
        p = d / f"{t}.parquet"
        con.execute(f"COPY ({sql}) TO '{p}' (FORMAT PARQUET, COMPRESSION ZSTD)")
        parts[t] = {"path": str(p), "rows": con.execute(f"SELECT count(*) FROM ({sql})").fetchone()[0],
                    "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "bytes": p.stat().st_size}
    con.close()
    manifest = {"snapshot_id": snap_id, "snapshot_at_ns": snapshot_at_ns, "league": "ncaab-m",
                "parts": parts}
    (d / "manifest.json").write_text(json.dumps(manifest, indent=1, sort_keys=True))
    latest = out_root / "LATEST.json"
    tmp = latest.with_suffix(".tmp")
    tmp.write_text(json.dumps({"snapshot_id": snap_id, "manifest": str(d / 'manifest.json')}, sort_keys=True))
    tmp.replace(latest)
    log(f"export {snap_id}: " + ", ".join(f"{t}={v['rows']}" for t, v in parts.items()))
    return manifest
