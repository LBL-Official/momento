"""Local cache of official NBA headshots (PNG, transparent background) and team logos (SVG)."""
from __future__ import annotations

import time
from pathlib import Path

from .. import config
from .http import SourceError, get_bytes

MISS_TTL = 6 * 3600


def _fetch_cached(path: Path, url: str, timeout: float = 15) -> Path | None:
    if path.exists() and path.stat().st_size > 0:
        return path
    miss = path.with_suffix(path.suffix + ".miss")
    if miss.exists() and time.time() - miss.stat().st_mtime < MISS_TTL:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        body = get_bytes(url, timeout=timeout, retries=1)
    except SourceError:
        miss.touch()
        return None
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_bytes(body)
    tmp.replace(path)
    return path


def headshot(pid: int) -> Path | None:
    return _fetch_cached(config.IMG / "headshots" / f"{pid}.png", config.HEADSHOT.format(pid=pid))


def logo(team_id: int) -> Path | None:
    return _fetch_cached(config.IMG / "logos" / f"{team_id}.svg", config.LOGO.format(team_id=team_id))
