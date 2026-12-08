"""Payload cache (cache.duckdb): every computed Advanced Stats payload, compressed, keyed by (player, scope, filters,
FEATURE_VERSION) and stamped with the derived-store DATA VERSION it was computed from.

Validity is keyed on data, not a clock: fresh while the data version matches; STALE (still servable, revalidated in
the background) for STALE_MAX_S after the data moved; else a miss. The default (unfiltered) view of a rotation player is
precomputed by service.precompute, so a first open is a cache read. Filtered views are bounded (MAX_CTX newest kept).
Single writer: the API process (precompute runs inside it); one in-process lock serialises writes.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import zlib

import duckdb

from .db import cache_path

STALE_MAX_S = float(os.environ.get("NCAAB_STALE_MAX_S", 48 * 3600))
MAX_CTX = int(os.environ.get("NCAAB_MAX_CTX_BUNDLES", 60000))
_lock = threading.RLock()
_state = {"con": None, "path": None}


def _con() -> duckdb.DuckDBPyConnection:
    p = cache_path()
    with _lock:
        if _state["con"] is None or _state["path"] != p:
            p.parent.mkdir(parents=True, exist_ok=True)
            c = duckdb.connect(str(p))
            c.execute("SET memory_limit='400MB'")
            c.execute("SET threads=1")
            c.execute("""CREATE TABLE IF NOT EXISTS bundles (key VARCHAR PRIMARY KEY, pid BIGINT, season VARCHAR, as_of VARCHAR, ctx VARCHAR, version VARCHAR,
                         data_version VARCHAR, payload BLOB, bytes INTEGER, raw_bytes INTEGER, computed_at TIMESTAMP, seconds DOUBLE)""")
            _state.update(con=c, path=p)
        return _state["con"]


def bundle_key(pid: int, scope, ctx_key: str, version: str) -> str:
    return f"{pid}|{scope.season}|{scope.stype}|{scope.as_of.isoformat() if scope.as_of else ''}|{scope.mode}|{scope.last_n or ''}|{ctx_key}|{version}|q={scope.quality or ''}"


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def lookup(key: str, dv: str, light: bool = False):
    """(payload | None, state, info): state fresh | stale | miss. light=True skips decompression (precompute freshness checks)."""
    with _lock:
        r = _con().execute("SELECT payload, data_version, computed_at FROM bundles WHERE key = ?" if not light else
                           "SELECT NULL, data_version, computed_at FROM bundles WHERE key = ?", [key]).fetchone()
    if not r:
        return None, "miss", {}
    info = {"computed_at": r[2].isoformat() + "Z" if r[2] else None, "data_version": r[1]}
    if r[1] == dv:
        return (None if light else json.loads(zlib.decompress(r[0]))), "fresh", info
    age = (_now() - r[2]).total_seconds() if r[2] else 1e12
    if age <= STALE_MAX_S:
        return (None if light else json.loads(zlib.decompress(r[0]))), "stale", info
    return None, "miss", info


def put(key: str, pid: int, scope, ctx_key: str, payload: dict, seconds: float, dv: str) -> None:
    raw = json.dumps(payload, default=str, separators=(",", ":")).encode()
    blob = zlib.compress(raw, 6)
    with _lock:
        c = _con()
        c.execute("DELETE FROM bundles WHERE key = ?", [key])
        c.execute("INSERT INTO bundles VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", [key, pid, scope.season, scope.as_of.isoformat() if scope.as_of else None, ctx_key,
                                                                              payload.get("version"), dv, blob, len(blob), len(raw), _now(), seconds])
        if ctx_key:
            trim()


def trim() -> int:
    with _lock:
        c = _con()
        n = c.execute("SELECT count(*) FROM bundles WHERE ctx <> ''").fetchone()[0]
        if n <= MAX_CTX:
            return 0
        c.execute("DELETE FROM bundles WHERE key IN (SELECT key FROM bundles WHERE ctx <> '' ORDER BY computed_at LIMIT ?)", [n - MAX_CTX])
        return n - MAX_CTX


def stats() -> dict:
    with _lock:
        r = _con().execute("""SELECT count(*), coalesce(sum(bytes),0), coalesce(sum(raw_bytes),0), coalesce(sum((ctx <> '')::int),0), avg(seconds), max(seconds),
                                     count(DISTINCT data_version) FROM bundles""").fetchone()
    p = cache_path()
    return {"bundles": r[0], "compressed_bytes": int(r[1]), "raw_bytes": int(r[2]), "filtered": int(r[3]), "mean_compute_s": r[4], "max_compute_s": r[5],
            "data_versions": r[6], "file_bytes": p.stat().st_size if p.exists() else 0}


def invalidate(season: str | None = None) -> int:
    with _lock:
        c = _con()
        n = c.execute("SELECT count(*) FROM bundles" + (" WHERE season = ?" if season else ""), [season] if season else []).fetchone()[0]
        c.execute("DELETE FROM bundles" + (" WHERE season = ?" if season else ""), [season] if season else [])
        return int(n)
