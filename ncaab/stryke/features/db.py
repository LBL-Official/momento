"""Read access to the derived store (derived.duckdb) and the payload cache (cache.duckdb).

derived.duckdb is rebuilt by ``derive.build`` (copy-on-write + atomic rename, so a reader never sees a half-built
file); readers keep one read-only connection per file version (path + mtime) and use cursors per thread, bounded
by memory_limit. cache.duckdb has a single writer (the API process / the precompute job) guarded by an in-process lock.
"""
from __future__ import annotations

import os
import threading
from pathlib import Path

import duckdb

from .derive import derived_path, features_dir

MEM_LIMIT = os.environ.get("NCAAB_FEATURES_MEM", "900MB")
_lock = threading.RLock()
_conn = {"key": None, "con": None}


def _key(p: Path):
    st = p.stat()
    return (str(p), st.st_mtime_ns, st.st_size)


def connect() -> duckdb.DuckDBPyConnection:
    p = derived_path()
    if not p.exists():
        raise FileNotFoundError(f"derived store not built: {p} (run: ncaab-stryke features-build)")
    k = _key(p)
    with _lock:
        if _conn["key"] != k:
            if _conn["con"] is not None:
                try:
                    _conn["con"].close()
                except Exception:  # noqa: BLE001
                    pass
            con = duckdb.connect(str(p), read_only=True)
            con.execute(f"SET memory_limit='{MEM_LIMIT}'")
            con.execute("SET threads=2")
            _conn.update(key=k, con=con)
        return _conn["con"]


def q(sql: str, params: list | None = None) -> list[dict]:
    cur = connect().cursor()
    try:
        c = cur.execute(sql, params or [])
        cols = [d[0] for d in c.description]
        return [dict(zip(cols, r)) for r in c.fetchall()]
    finally:
        cur.close()


def derived_version() -> str:
    """Content version of the derived store (see derive.data_version)."""
    from .derive import data_version
    cur = connect().cursor()
    try:
        return data_version(cur)
    finally:
        cur.close()


def cache_path() -> Path:
    return features_dir() / "cache.duckdb"
