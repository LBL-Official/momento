"""DuckDB store: SINGLE WRITER, enforced with an exclusive flock.

Every writing entry point takes ``writer_lock()``; a second writer fails immediately instead of corrupting
the database (hard rule: never a second writer on any DuckDB). Readers open ``read_only=True``. Pattern
provenance: forked from the NBA STRYKE single-writer convention (stryke/backend/stryke/store); reimplemented.
"""

from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

import duckdb

from ..config import db_path
from .schema import SCHEMA


@contextmanager
def writer_lock(path: Path | None = None):
    path = Path(path or db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.parent / ".writer.lock"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"another writer holds {lock}; refusing a second DuckDB writer")
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def open_db(path: Path | None = None, *, read_only: bool = True) -> duckdb.DuckDBPyConnection:
    path = Path(path or db_path())
    if read_only:
        con = duckdb.connect(str(path), read_only=True)
        return con
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(path))
    # stay inside the service cgroup caps (MemoryMax 1280M): never let duckdb size itself off host RAM
    con.execute("SET memory_limit='640MB'")
    con.execute("SET threads=2")
    for stmt in SCHEMA:
        con.execute(stmt)
    return con
