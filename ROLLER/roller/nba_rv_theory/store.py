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
# High-volume streams are gzip-appended at write time (multi-member gzip; readers accept .jsonl.gz).
# Measured 2026-10-07: ~1.6 GB/100 min uncompressed with 250 live markets; gzip is ~10x.
COMPRESSED_STREAMS = frozenset({"ws_frames", "raw_kalshi", "fair", "norm_market", "ticks"})
STREAMS_DERIVED = ("norm_market", "norm_external", "norm_state", "prior", "model", "fair", "signals", "episodes",
                   "shadow_orders", "shadow_fills", "positions", "exits", "counterfactual", "locks", "settlement",
                   "health", "rejects")


def day_of(wall_ns: int) -> str:
    return datetime.fromtimestamp(wall_ns / 1e9, tz=timezone.utc).strftime("%Y-%m-%d")


class _Stream:
    __slots__ = ("path", "fh", "rec_idx", "dirty", "gz", "last_write_mono")

    def __init__(self, path: Path, gz: bool = False, known_idx: Optional[int] = None) -> None:
        import gzip
        self.gz = gz
        self.last_write_mono = time.monotonic()
        self.path = path.with_suffix(".jsonl.gz") if gz else path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if known_idx is not None and self.path.exists():
            # reopened by this process: the file tail is intact (we closed it) and the index is known
            self.rec_idx = known_idx
        elif gz and self.path.exists():
            # A gzip stream whose tail is unreadable (process killed mid-write) is never appended to:
            # the bytes stay as they are and writing continues in a fresh numbered segment.
            ok, n = _gz_readable(self.path)
            if not ok:
                self.path = _next_segment(self.path)
                n = 0
            self.rec_idx = n
        else:
            self.rec_idx = _count_lines(self.path) if self.path.exists() else 0
        self.fh = gzip.open(self.path, "at", encoding="utf-8", compresslevel=6) if gz else open(self.path, "a", encoding="utf-8")
        self.dirty = False


def _gz_readable(path: Path) -> tuple[bool, int]:
    """(tail readable to the end-of-stream marker, line count)."""
    import gzip
    n = 0
    try:
        with gzip.open(path, "rb") as fh:
            for _ in fh:
                n += 1
        return True, n
    except Exception:  # noqa: BLE001 - EOFError, zlib.error, OSError: all mean "do not append here"
        return False, n


def _next_segment(path: Path) -> Path:
    """stream.jsonl.gz -> stream.seg0001.jsonl.gz, stream.seg0002.jsonl.gz, ..."""
    base = path.name[: -len(".jsonl.gz")]
    k = 1
    while True:
        cand = path.with_name(f"{base}.seg{k:04d}.jsonl.gz")
        if not cand.exists():
            return cand
        ok, _ = _gz_readable(cand)
        if ok:
            # the latest readable segment is appended to; an unreadable one is skipped
            nxt = path.with_name(f"{base}.seg{k + 1:04d}.jsonl.gz")
            if not nxt.exists():
                return cand
        k += 1


def _count_lines(path: Path) -> int:
    import gzip
    n = 0
    opener = gzip.open if path.suffix == ".gz" else open
    try:
        with opener(path, "rb") as fh:
            for _ in fh:
                n += 1
    except Exception:  # noqa: BLE001
        pass
    return n


class EventStore:
    def __init__(self, root: str, flush_interval_s: float = 0.25, read_only: bool = False) -> None:
        self.root = Path(root)
        self.read_only = read_only
        if not read_only:
            self.root.mkdir(parents=True, exist_ok=True)
        self._streams: dict[tuple[str, str, str], _Stream] = {}
        self._closed_idx: dict[tuple[str, str, str], tuple[Path, int]] = {}   # streams closed by this process
        self._last_flush = time.monotonic()
        self.flush_interval_s = flush_interval_s
        self.written = 0
        self.bytes = 0
        self.errors = 0
        self._error_keys: set = set()

    def _stream(self, day: str, game: Optional[str], stream: str) -> _Stream:
        key = (day, game or "_global", stream)
        s = self._streams.get(key)
        if s is None:
            known = self._closed_idx.pop(key, None)
            s = _Stream(self.root / day / (game or "_global") / f"{stream}.jsonl", gz=stream in COMPRESSED_STREAMS,
                        known_idx=None if known is None else known[1])
            if known is not None:
                s.path = known[0]
            self._streams[key] = s
        s.last_write_mono = time.monotonic()
        return s

    def append(self, stream: str, record: dict, wall_ns: int, game_key: Optional[str] = None) -> int:
        if self.read_only:
            return -1
        try:
            s = self._stream(day_of(wall_ns), game_key, stream)
            record = {"rec_idx": s.rec_idx, "wall_ns": wall_ns, **record}
            line = json.dumps(record, separators=(",", ":"), default=_default)
            s.fh.write(line)
            s.fh.write("\n")
        except Exception as exc:  # noqa: BLE001 - capture must degrade, never take the engine or the feeds down
            self.errors += 1
            key = f"{stream}:{type(exc).__name__}"
            if key not in self._error_keys:
                self._error_keys.add(key)
                import sys
                print(f"STORE_ERROR stream={stream} game={game_key} {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return -1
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

    def close_idle(self, idle_s: float = 300.0, max_open: int = 120) -> None:
        """Close handles (and their compressor buffers) of streams idle for ``idle_s`` or of past days, and
        the least recently written ones beyond ``max_open``. Reopening is cheap: the index is remembered,
        so the file is not rescanned. A closed gzip member is complete; the next write starts a new member."""
        now = time.monotonic()
        today = day_of(time.time_ns())
        victims = [k for k, s in self._streams.items() if k[0] != today or now - s.last_write_mono > idle_s]
        if len(self._streams) - len(victims) > max_open:
            rest = sorted((k for k in self._streams if k not in victims), key=lambda k: self._streams[k].last_write_mono)
            victims += rest[: len(self._streams) - len(victims) - max_open]
        for key in victims:
            s = self._streams.pop(key)
            try:
                s.fh.close()
            except Exception:  # noqa: BLE001
                pass
            self._closed_idx[key] = (s.path, s.rec_idx)

    def close(self) -> None:
        for s in self._streams.values():
            s.fh.flush()
            s.fh.close()
        self._streams.clear()

    # ---- reading (replay / research) --------------------------------------------------------------
    def iter_stream(self, day: str, game: Optional[str], stream: str):
        """Records of one stream. When both a plain and a gzip file exist (a restart switched the
        stream to compression), the plain file is read first, then the gzip continuation.
        A gzip member that is still being written (or was cut by a crash) ends without its
        end-of-stream marker: everything decoded up to that point is valid and is returned."""
        import gzip
        d = self.root / day / (game or "_global")
        base = d / f"{stream}.jsonl"
        paths = [(base, open), (base.with_suffix(".jsonl.gz"), gzip.open)]
        paths += [(p, gzip.open) for p in sorted(d.glob(f"{stream}.seg*.jsonl.gz"))]
        for path, opener in paths:
            if not path.exists():
                continue
            try:
                with opener(path, "rt", encoding="utf-8") as fh:
                    for line in fh:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            yield json.loads(line)
                        except json.JSONDecodeError:
                            continue
            except Exception:  # noqa: BLE001 - EOFError / zlib.error on a cut tail: keep what was decoded
                continue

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
