"""Storage accounting, disk thresholds and measured projections.

Nothing here deletes anything. Thresholds only raise alerts and gate OPTIONAL Tier-2
derived work (``halt_optional``). Tier 0 (tapes, registry, manifests) is never touched.
"""

from __future__ import annotations

import json
import shutil
import struct
from dataclasses import dataclass
from pathlib import Path

from . import tape as T

GB = 1024 ** 3


@dataclass(frozen=True)
class DiskThresholds:
    warn_free_gb: float = 40.0
    critical_free_gb: float = 15.0
    halt_optional_free_gb: float = 25.0


@dataclass(frozen=True)
class DiskStatus:
    free_bytes: int
    total_bytes: int
    level: str            # OK | WARN | CRITICAL
    halt_optional: bool   # True => do not start new optional Tier-2 derived data


def disk_status(path: str | Path, th: DiskThresholds = DiskThresholds(), *,
                usage=shutil.disk_usage) -> DiskStatus:
    u = usage(str(path))
    free_gb = u.free / GB
    if free_gb < th.critical_free_gb:
        level = "CRITICAL"
    elif free_gb < th.warn_free_gb:
        level = "WARN"
    else:
        level = "OK"
    return DiskStatus(u.free, u.total, level, free_gb < th.halt_optional_free_gb)


def segment_sizes(path: str | Path) -> dict:
    """Compressed and uncompressed bytes of a segment by reading only block headers."""
    data = Path(path).read_bytes()
    pos, comp, uncomp, blocks = T.HEADER_LEN, 0, 0, 0
    while pos + 8 <= len(data):
        c, u = struct.unpack_from("<II", data, pos)
        if pos + 8 + c > len(data):
            break
        comp += c
        uncomp += u
        blocks += 1
        pos += 8 + c
    return {"file_bytes": len(data), "compressed_bytes": comp, "uncompressed_bytes": uncomp,
            "blocks": blocks}


def stream_report(root: str | Path, stream: str) -> dict:
    segs = list(Path(root, "tape", stream).glob("*/seg_*.mkt*"))
    per_day: dict[str, dict] = {}
    for p in segs:
        s = segment_sizes(p)
        d = per_day.setdefault(p.parent.name, {"file_bytes": 0, "compressed_bytes": 0,
                                               "uncompressed_bytes": 0, "segments": 0})
        for k in ("file_bytes", "compressed_bytes", "uncompressed_bytes"):
            d[k] += s[k]
        d["segments"] += 1
    total = {k: sum(d[k] for d in per_day.values())
             for k in ("file_bytes", "compressed_bytes", "uncompressed_bytes", "segments")}
    total["ratio"] = (total["uncompressed_bytes"] / total["compressed_bytes"]
                      if total["compressed_bytes"] else None)
    return {"stream": stream, "per_day": per_day, "total": total}


def dir_bytes(path: str | Path) -> int:
    p = Path(path)
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.exists() else 0


def game_storage(game_dir: str | Path, *, tape_share_bytes: dict | None = None) -> dict:
    """Bytes for one compacted game: per-table parquet, ESPN, derived, and the attributed
    tape share (raw tape is shared per day; the share is attributed by record count)."""
    g = Path(game_dir)
    out: dict = {"tables": {}, "espn_bytes": 0, "derived_bytes": 0, "other_bytes": 0}
    for f in sorted(g.rglob("*")):
        if not f.is_file():
            continue
        size = f.stat().st_size
        rel = f.relative_to(g).parts
        if rel[0] == "kalshi" and f.suffix == ".parquet":
            out["tables"][f.stem] = out["tables"].get(f.stem, 0) + size
        elif rel[0] == "espn":
            out["espn_bytes"] += size
        elif rel[0] == "derived":
            out["derived_bytes"] += size
        else:
            out["other_bytes"] += size
    out["table_bytes"] = sum(out["tables"].values())
    ts = tape_share_bytes or {}
    out["tape_compressed_bytes_attributed"] = int(ts.get("compressed", 0))
    out["tape_uncompressed_bytes_attributed"] = int(ts.get("uncompressed", 0))
    tc, tu = out["tape_compressed_bytes_attributed"], out["tape_uncompressed_bytes_attributed"]
    out["tape_compression_ratio"] = (tu / tc) if tc else None
    out["total_bytes"] = (out["table_bytes"] + out["espn_bytes"] + out["derived_bytes"]
                          + out["other_bytes"] + tc)
    return out


def tape_share_for_game(root: str | Path, game_tickers: list[str]) -> dict:
    """Attribute sealed-segment bytes to a game by its share of WS records (SEAL market_index)."""
    comp = uncomp = 0.0
    for p in Path(root, "tape", "kalshi").glob("*/seg_*.mkt"):
        try:
            seg = T.read_segment(p)
        except T.TapeError:
            continue
        seal = seg.seal
        if not seal:
            continue
        idx = seal.get("market_index", {})
        total = sum(v["n"] for v in idx.values())
        mine = sum(idx.get(t, {}).get("n", 0) for t in game_tickers)
        if total and mine:
            s = segment_sizes(p)
            comp += s["compressed_bytes"] * mine / total
            uncomp += s["uncompressed_bytes"] * mine / total
    return {"compressed": comp, "uncompressed": uncomp}


def project(per_game_bytes: list[int], *, games_per_week: float | None,
            games_per_season: dict[str, int | None], avg_by_sport: dict[str, float] | None = None
            ) -> dict:
    """Project storage from MEASURED bytes only. Returns None for anything not measurable.

    ``avg_by_sport`` lets a sport use its own measured average (e.g. NCAAB measured on its
    first night); a sport without a measured average and without games is reported UNKNOWN.
    """
    n = len(per_game_bytes)
    avg = (sum(per_game_bytes) / n) if n else None
    out: dict = {"measured_games": n, "avg_bytes_per_game": avg, "by_sport": {}}
    for sport, games in games_per_season.items():
        a = (avg_by_sport or {}).get(sport, avg if sport == "NBA" else None)
        if a is None or games is None:
            out["by_sport"][sport] = {"status": "UNKNOWN", "reason": "no measured average or game count"}
        else:
            out["by_sport"][sport] = {"status": "MEASURED_BASIS", "avg_bytes_per_game": a,
                                      "games": games, "season_gb": a * games / GB}
    known = [v["season_gb"] for v in out["by_sport"].values() if v.get("status") == "MEASURED_BASIS"]
    out["season_gb_known_sports"] = sum(known) if known else None
    if avg is not None and games_per_week is not None:
        out["gb_per_week"] = avg * games_per_week / GB
        out["gb_per_month"] = avg * games_per_week * (30.4375 / 7) / GB
    else:
        out["gb_per_week"] = out["gb_per_month"] = None
    return out


def write_report(path: str | Path, report: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    tmp.replace(p)
