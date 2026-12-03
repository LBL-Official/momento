"""Coarse shot-location (zone) attempt shares per game and team from STRYKE-NCAAB plays (the NCAAB stand-in for the NBA 48x48 shot heatmaps).
ESPN college coordinates: x 0..50 (width), y 0..94 (length); each shot is folded onto the nearest basket: depth = min(y, 94-y), lateral = |x-25|.
5 depth bands x 3 lateral bands = 15 zones. Only 2026-27 plays are read. DuckDB read-only, memory capped."""
from __future__ import annotations

from pathlib import Path

import numpy as np

NZ = 15
_ZC: dict = {}


def load_zones(db: Path, season: str) -> dict:
    """{gid: {team_id: np.array(NZ) of attempt COUNTS}} (games without usable coordinates are absent -> that game has no heatmap)."""
    import duckdb
    p = Path(db)
    key = (str(p), p.stat().st_mtime_ns, season)
    if key in _ZC:
        return _ZC[key]
    con = duckdb.connect(str(p), read_only=True)
    try:
        con.execute("SET memory_limit='1GB'"); con.execute("SET threads=2")
        rows = con.execute("""
          SELECT game_id, team_id,
                 (CASE WHEN d < 6 THEN 0 WHEN d < 12 THEN 1 WHEN d < 19 THEN 2 WHEN d < 26 THEN 3 ELSE 4 END) * 3 +
                 (CASE WHEN l < 6 THEN 0 WHEN l < 14 THEN 1 ELSE 2 END) AS zone, count(*) AS n
          FROM (SELECT game_id, team_id, least(coordinate_y, 94 - coordinate_y) AS d, abs(coordinate_x - 25) AS l FROM plays
                WHERE season = ? AND shooting AND team_id IS NOT NULL AND coordinate_x >= 0 AND coordinate_x <= 50 AND coordinate_y >= 0 AND coordinate_y <= 94
                  AND type_text IN ('JumpShot','LayUpShot','DunkShot','TipShot')) GROUP BY 1, 2, 3""", [season]).fetchall()
    finally:
        con.close()
    out: dict = {}
    for gid, tid, z, n in rows:
        out.setdefault(str(gid), {}).setdefault(str(tid), np.zeros(NZ))[int(z)] += n
    _ZC[key] = out
    return out
