"""Append-only event warehouse: ``<root>/<YYYY-MM-DD>/<game_key or _global>/<stream>.jsonl``.

Raw events are written BEFORE any transformation (``raw_*`` streams) and never rewritten. Files
are opened in append mode only; nothing in this package deletes or truncates them. Each line is
``{"rec_idx": n, "wall_ns": ..., ...}`` with ``rec_idx`` monotone per (date, game, stream).
Parquet projections are produced offline on the research host (``derive.py``), never here.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

STREAMS_RAW = ("raw_kalshi", "raw_betonline", "raw_espn", "raw_markets", "raw_conn", "ticks")
STREAMS_DERIVED = ("norm_market", "norm_external", "norm_state", "prior", "model", "fair", "signals", "episodes",
                   "shadow_orders", "shadow_fills", "positions", "exits", "counterfactual", "locks", "settlement",
                   "health", "rejects")


def day_of(wall_ns: int) -> str:
    return datetime.fromtimestamp(wall_ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%d")


class _Stream:
    __slots__ = ("path", "fh", "rec_idx", "dirty")

    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self.rec_idx = _count_lines(path) if path.exists() else 0
        self.fh = open(path, "a", encoding="utf-8")
        self.dirty = False


def _count_lines(path: Path) -> int:
    n = 0
    with open(path, "rb") as fh:
        for _ in fh:
            n += 1
    return n


class EventStore:
    def __init__(self, root: str, flush_interval_s: float = 0.25, read_only: bool = False) -> None:
        self.root = Path(root)
        self.read_only = read_only
        if not read_only:
            self.root.mkdir(parents=True, exist_ok=True)
        self._streams: dict[tuple[str, str, str], _Stream] = {}
        self._last_flush = time.monotonic()
        self.flush_interval_s = flush_interval_s
        self.written = 0
        self.bytes = 0

    def _stream(self, day: str, game: Optional[str], stream: str) -> _Stream:
        key = (day, game or "_global", stream)
        s = self._streams.get(key)
        if s is None:
            s = _Stream(self.root / day / (game or "_global") / f"{stream}.jsonl")
            self._streams[key] = s
        return s

    def append(self, stream: str, record: dict, wall_ns: int, game_key: Optional[str] = None) -> int:
        if self.read_only:
            return -1
        s = self._stream(day_of(wall_ns), game_key, stream)
        record = {"rec_idx": s.rec_idx, "wall_ns": wall_ns, **record}
        line = json.dumps(record, separators=(",", ":"), default=_default)
        s.fh.write(line)
        s.fh.write("\n")
        s.rec_idx += 1
        s.dirty = True
        self.written += 1
        self.bytes += len(line) + 1
        return s.rec_idx - 1

    def maybe_flush(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_flush < self.flush_interval_s:
            return
        for s in self._streams.values():
            if s.dirty:
                s.fh.flush()
                s.dirty = False
        self._last_flush = now

    def close_idle(self, max_open: int = 400) -> None:
        """Close file handles for streams of past days to bound open descriptors."""
        if len(self._streams) <= max_open:
            return
        today = day_of(time.time_ns())
        for key in list(self._streams):
            if key[0] != today:
                self._streams[key].fh.close()
                del self._streams[key]

    def close(self) -> None:
        for s in self._streams.values():
            s.fh.flush()
            s.fh.close()
        self._streams.clear()

    # ---- reading (replay / research) --------------------------------------------------------------
    def iter_stream(self, day: str, game: Optional[str], stream: str):
        path = self.root / day / (game or "_global") / f"{stream}.jsonl"
        opener = open
        if not path.exists():
            gz = path.with_suffix(".jsonl.gz")
            if not gz.exists():
                return
            import gzip
            path, opener = gz, gzip.open
        with opener(path, "rt", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    yield json.loads(line)

    def games(self, day: str) -> list[str]:
        d = self.root / day
        if not d.is_dir():
            return []
        return sorted(p.name for p in d.iterdir() if p.is_dir() and p.name != "_global")

    def days(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and len(p.name) == 10)


def _default(o):
    if hasattr(o, "__dataclass_fields__"):
        from dataclasses import asdict
        return asdict(o)
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    if isinstance(o, Path):
        return str(o)
    return str(o)
