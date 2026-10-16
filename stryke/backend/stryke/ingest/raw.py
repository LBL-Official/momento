"""Raw-first store. A game's boxscore and play-by-play are kept exactly as fetched (gzip JSON) before anything is
derived from them. STRYKE's own raw dir is written; the sibling research/nba_rotations archive (same layout) is
read when it already has the game, so nothing is fetched twice."""
from __future__ import annotations

import datetime as dt
import gzip
import json
from pathlib import Path

from .. import config
from ..sources import livedata
from ..sources.http import SourceError


def _candidates(gid: str, kind: str) -> list[Path]:
    season = config.season_of(gid)
    return [config.RAW / season / f"{gid}_{kind}.json.gz"] + [p / season / f"{gid}_{kind}.json.gz" for p in config.SIBLING_RAW]


def find_raw(gid: str, kind: str) -> Path | None:
    for p in _candidates(gid, kind):
        if p.exists():
            return p
    return None


def read_raw(gid: str, kind: str):
    p = find_raw(gid, kind)
    if p is None:
        return None
    return json.loads(gzip.decompress(p.read_bytes()))


def save_raw(gid: str, box: dict | None, actions: list | None) -> None:
    d = config.RAW / config.season_of(gid)
    d.mkdir(parents=True, exist_ok=True)
    for kind, obj in (("box", box), ("pbp", actions)):
        if obj is not None:
            tmp = d / f"{gid}_{kind}.json.gz.tmp"
            tmp.write_bytes(gzip.compress(json.dumps(obj).encode()))
            tmp.replace(d / f"{gid}_{kind}.json.gz")


def load_game(gid: str, fetch: bool = True, want_final: bool = True) -> tuple[dict | None, list | None, dict]:
    """(box, actions, provenance). Local raw first; fetches (and saves) when missing. Raises SourceError when the
    game is not available locally and cannot be fetched: a failed request is never an empty game."""
    box, acts = read_raw(gid, "box"), read_raw(gid, "pbp")
    prov = {"box": str(find_raw(gid, "box")) if box is not None else None,
            "pbp": str(find_raw(gid, "pbp")) if acts is not None else None, "fetched_at": None}
    if box is not None and acts is not None and (not want_final or box.get("gameStatus") == 3):
        return box, acts, prov
    if not fetch:
        raise SourceError(f"{gid}: not in local raw store and fetch disabled")
    box = livedata.boxscore(gid)
    acts = livedata.playbyplay(gid)
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    if box.get("gameStatus") == 3 or not want_final:
        save_raw(gid, box, acts)
        prov = {"box": f"{livedata.SOURCE_NAME}:boxscore_{gid}", "pbp": f"{livedata.SOURCE_NAME}:playbyplay_{gid}", "fetched_at": now}
    return box, acts, prov


def local_gids(season: str | None = None) -> set[str]:
    out: set[str] = set()
    for root in [config.RAW] + config.SIBLING_RAW:
        if not root.exists():
            continue
        for sd in root.iterdir():
            if not sd.is_dir() or (season and sd.name != season):
                continue
            for p in sd.glob("*_pbp.json.gz"):
                gid = p.name.split("_")[0]
                if (sd / f"{gid}_box.json.gz").exists():
                    out.add(gid)
    return out


def read_raw_named(gid: str, kind: str):
    """Raw file of a non-liveData source (e.g. ESPN summary) stored under raw/<season>/<gid>_<kind>.json.gz."""
    for root in [config.RAW] + config.SIBLING_RAW:
        p = root / _season_dir(gid) / f"{gid}_{kind}.json.gz"
        if p.exists():
            return json.loads(gzip.decompress(p.read_bytes()))
    return None


def save_raw_named(gid: str, kind: str, obj) -> None:
    d = config.RAW / _season_dir(gid)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / f"{gid}_{kind}.json.gz.tmp"
    tmp.write_bytes(gzip.compress(json.dumps(obj).encode()))
    tmp.replace(d / f"{gid}_{kind}.json.gz")


def _season_dir(gid: str) -> str:
    return config.season_of(gid)
