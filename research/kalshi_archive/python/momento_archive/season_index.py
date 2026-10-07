"""Season index: one row per game, rebuilt from the registry and the per-game manifests.

``index/season_index.parquet`` and ``.csv`` answer "which games are missing?" without opening any
game directory. The index is derived (Tier 2) and fully regenerable; it holds no raw data.
"""

from __future__ import annotations

import csv
import io
import json
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from . import compact as C
from . import manifest as M
from .registry import RegistryStore

OK_CLASSES = ("COMPLETE", "COMPLETE_WITH_REPAIRED_GAPS")

COLUMNS = [
    ("schedule_date", pa.string()), ("sport", pa.string()), ("season", pa.string()),
    ("season_phase", pa.string()), ("away", pa.string()), ("home", pa.string()),
    ("game_key", pa.string()), ("espn_game_id", pa.string()), ("kalshi_event", pa.string()),
    ("tickers", pa.string()), ("scheduled_start_utc", pa.string()), ("state", pa.string()),
    ("capture_status", pa.string()), ("book_class", pa.string()), ("book_class_reason", pa.string()),
    ("espn_class", pa.string()), ("espn_state_coverage", pa.float64()), ("espn_play_count", pa.int64()),
    ("settlement_present", pa.bool_()), ("trade_count", pa.int64()), ("snapshot_count", pa.int64()),
    ("delta_count", pa.int64()), ("sequence_gap_count", pa.int64()), ("venue_candle_count", pa.int64()),
    ("rest_book_samples_in_game", pa.int64()), ("archive_bytes", pa.int64()),
    ("replay_hash", pa.string()), ("manifest_path", pa.string()), ("missing", pa.bool_()),
    ("missing_reason", pa.string()),
]


def _row(root: Path, g: dict) -> dict:
    man = M.read_manifest(root, g)
    mp = M.manifest_path(root, g)
    cls = (man or {}).get("classification")
    reasons = (man or {}).get("classification_reasons") or []
    missing = man is None or cls not in OK_CLASSES
    if man is None:
        why = "NO_MANIFEST"
    elif cls in OK_CLASSES:
        why = ""
    else:
        why = ",".join(reasons[:4]) or str(cls)
    return {
        "schedule_date": C.game_schedule_date(g), "sport": g.get("sport"), "season": g.get("season"),
        "season_phase": g.get("season_phase"), "away": g.get("away_code"), "home": g.get("home_code"),
        "game_key": g["game_key"], "espn_game_id": g.get("espn_game_id"),
        "kalshi_event": g.get("kalshi_event") or g["game_key"], "tickers": ",".join(C.game_tickers(g)),
        "scheduled_start_utc": g.get("scheduled_start_utc"), "state": g.get("state"),
        "capture_status": cls or "NOT_PROCESSED", "book_class": (man or {}).get("book_class"),
        "book_class_reason": (man or {}).get("book_class_reason"),
        "espn_class": (man or {}).get("espn_class"), "espn_state_coverage": (man or {}).get("espn_state_coverage"),
        "espn_play_count": (man or {}).get("espn_play_count"),
        "settlement_present": (man or {}).get("settlement_present"),
        "trade_count": (man or {}).get("trade_count"), "snapshot_count": (man or {}).get("snapshot_count"),
        "delta_count": (man or {}).get("delta_count"), "sequence_gap_count": (man or {}).get("sequence_gap_count"),
        "venue_candle_count": (man or {}).get("venue_candle_count"),
        "rest_book_samples_in_game": (man or {}).get("rest_book_samples_in_game"),
        "archive_bytes": (man or {}).get("archive_bytes"), "replay_hash": (man or {}).get("replay_hash"),
        "manifest_path": str(mp) if man else None, "missing": missing, "missing_reason": why,
    }


def build_rows(root: str | Path) -> list[dict]:
    root = Path(root)
    rows = [_row(root, dict(g, schedule_date=g.get("schedule_date") or ds))
            for ds, g in RegistryStore(root).all_games()]
    rows.sort(key=lambda r: (r["schedule_date"], r["scheduled_start_utc"] or "", r["game_key"]))
    return rows


def _atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def write_index(root: str | Path, rows: list[dict] | None = None) -> dict:
    root = Path(root)
    rows = build_rows(root) if rows is None else rows
    schema = pa.schema([pa.field(n, t) for n, t in COLUMNS])
    table = pa.Table.from_pylist(rows, schema=schema) if rows else schema.empty_table()
    buf = pa.BufferOutputStream()
    pq.write_table(table, buf, compression="zstd", compression_level=3, store_schema=False)
    _atomic(root / "index" / "season_index.parquet", buf.getvalue().to_pybytes())
    sio = io.StringIO()
    w = csv.writer(sio, lineterminator="\n")
    w.writerow([n for n, _ in COLUMNS])
    for r in rows:
        w.writerow(["" if r[n] is None else r[n] for n, _ in COLUMNS])
    _atomic(root / "index" / "season_index.csv", sio.getvalue().encode())
    by_class: dict[str, int] = {}
    for r in rows:
        by_class[r["capture_status"]] = by_class.get(r["capture_status"], 0) + 1
    return {"games": len(rows), "missing": sum(1 for r in rows if r["missing"]), "by_class": by_class}


def missing_games(root: str | Path) -> list[dict]:
    return [r for r in build_rows(root) if r["missing"]]
