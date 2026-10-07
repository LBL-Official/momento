"""Shared offline helpers for the discovery / mapping / registry / ESPN tests (not a test module)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from momento_archive import tape as T
from momento_archive.config import ArchiveConfig
from momento_archive.http_common import SharedTape

FIX = Path(__file__).parent / "fixtures"
UA = "MomentoArchive/0.1 (research data retention)"


def load(name: str):
    return json.loads((FIX / name).read_text())


def raw(name: str) -> bytes:
    return (FIX / name).read_bytes()


def ns(y, mo, d, h=0, mi=0, s=0) -> int:
    return int(datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc).timestamp() * 1_000_000_000)


class Clock:
    """Deterministic (wall_ns, mono_ns) clock usable as a TapeWriter clock and for sleeping."""

    def __init__(self, wall_ns: int = ns(2026, 10, 6, 23, 10)):
        self.w, self.m = wall_ns, 1_000

    def __call__(self):
        return self.w, self.m

    def advance(self, seconds: float) -> None:
        d = max(1, round(seconds * 1e9)) if seconds > 0 else 0   # never a zero-length sleep (would spin)
        self.w += d
        self.m += d

    @property
    def seconds(self) -> float:
        return self.w / 1e9

    def mono(self) -> float:
        return self.m / 1e9

    def sleep(self, s: float) -> None:
        self.advance(s)


def make_cfg(tmp_path, **kw) -> ArchiveConfig:
    base = dict(archive_root=Path(tmp_path), espn_max_rps=1000.0, kalshi_rest_rps=5.0)
    base.update(kw)
    return ArchiveConfig(**base)


def espn_tape(tmp_path, clock: Clock) -> SharedTape:
    return SharedTape(T.TapeWriter(tmp_path, T.STREAM_ESPN, clock=clock, block_interval_s=0.0))


def resp(body: bytes | str | dict, status: int = 200, headers: dict | None = None):
    if isinstance(body, dict):
        body = json.dumps(body)
    if isinstance(body, str):
        body = body.encode()
    return status, dict(headers or {"Date": "Tue, 06 Oct 2026 23:10:00 GMT"}), body


def read_http(stream_dir) -> list[tuple[dict, bytes, T.Record]]:
    out = []
    for p in T.list_segments(stream_dir, include_open=True):
        for rec in T.read_segment(p).records:
            if rec.kind == T.KIND_HTTP_RESP:
                meta, body = T.parse_http_resp(rec.payload)
                out.append((meta, body, rec))
    return out
