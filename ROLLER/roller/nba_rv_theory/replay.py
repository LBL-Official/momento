"""Deterministic replay: feed the recorded raw event streams through a fresh Engine.

Given the same events, config and code version the engine produces identical surfaces, signals,
episode ids, shadow orders and exits. ``replay_day`` returns a digest of the deterministic output
streams so a recorded run and its replay can be compared byte-for-byte on the fields that matter.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
from typing import Iterable, Optional

from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.engine import Engine
from roller.nba_rv_theory.schemas import Event
from roller.nba_rv_theory.store import EventStore

RAW_STREAMS = ("raw_markets", "raw_conn", "raw_kalshi", "raw_espn", "raw_betonline", "ticks")
DETERMINISTIC_STREAMS = ("fair", "model", "signals", "episodes", "shadow_orders", "shadow_fills", "positions", "exits",
                         "counterfactual", "locks", "settlement", "rejects")
VOLATILE_KEYS = {"rec_idx"}


def _stream_events(store: EventStore, day: str, game: Optional[str], stream: str):
    """One stream's events in file order, which is wall-clock order within a stream; a restart boundary
    (plain file followed by its gzip continuation) is monotone too. Yields (wall_ns, seq_id, Event)."""
    for rec in store.iter_stream(day, game, stream):
        if "kind" in rec and "payload" in rec:
            ev = Event.from_record(rec)
            yield (ev.wall_ns, ev.seq_id, ev)


def iter_events(store: EventStore, day: str, games: Optional[Iterable[str]] = None):
    """All raw events of a day merged by (wall_ns, seq_id) WITHOUT materialising them (a live day is ~1 GB)."""
    import heapq
    iters = []
    for g in [None] + list(games if games is not None else store.games(day)):
        for stream in RAW_STREAMS:
            iters.append(_stream_events(store, day, g, stream))
    for _, _, ev in heapq.merge(*iters, key=lambda t: (t[0], t[1])):
        yield ev


def load_events(store: EventStore, day: str, games: Optional[Iterable[str]] = None) -> list[Event]:
    """Materialised variant for tests/small days; prefer ``iter_events`` for real days."""
    return list(iter_events(store, day, games))


def run_events(events: Iterable[Event], cfg: Config, out_root: Optional[str] = None) -> tuple[Engine, EventStore]:
    root = out_root or tempfile.mkdtemp(prefix="nbarv-replay-")
    store = EventStore(root)
    eng = Engine(cfg, store)
    for ev in events:
        eng.on_event(ev)
    store.maybe_flush(force=True)
    store.close()   # terminate gzip members before anything reads the output
    return eng, store


def _canon(rec: dict) -> str:
    return json.dumps({k: v for k, v in rec.items() if k not in VOLATILE_KEYS}, sort_keys=True, separators=(",", ":"), default=str)


def digest(store: EventStore, day: str, streams=DETERMINISTIC_STREAMS) -> dict:
    """Per-stream sha256 over canonicalised records (order preserved) and record counts."""
    out = {}
    for stream in streams:
        h = hashlib.sha256()
        n = 0
        for g in [None] + store.games(day):
            for rec in store.iter_stream(day, g, stream):
                h.update(_canon(rec).encode())
                h.update(b"\n")
                n += 1
        out[stream] = {"sha256": h.hexdigest(), "count": n}
    return out


def replay_day(src_root: str, day: str, cfg: Config, games: Optional[list] = None, out_root: Optional[str] = None) -> dict:
    src = EventStore(src_root, read_only=True)
    n = 0

    def counted():
        nonlocal n
        for ev in iter_events(src, day, games):
            n += 1
            yield ev
    eng, out = run_events(counted(), cfg, out_root)
    return {"day": day, "events": n, "recorded": digest(src, day), "replayed": digest(out, day),
            "out_root": str(out.root), "config_fingerprint": cfg.engine_fingerprint(), "model_version": eng.summary(0)["model_version"]}


def compare(a: dict, b: dict) -> dict:
    """Streams whose digests differ."""
    return {k: {"recorded": a[k], "replayed": b[k]} for k in a if a[k] != b.get(k)}
