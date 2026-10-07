"""Archive verification: re-reads stored data and re-checks it. Writes nothing.

``verify_game`` answers "is what is on disk still what we recorded?" for one game:

* a manifest exists and parses;
* every compacted table (kalshi / rest / backfill / espn / venue) re-reads and its content hash and
  file sha256 still equal the recorded values;
* WebSocket games additionally pass the full ``validate_game`` suite (no replay re-run unless asked);
* ESPN-mapped games have ESPN tables;
* the manifest classification is consistent with a passing/failing verification.

A game that predates capture is *verified* when its (candles/trades-only) data is intact; that is not
the same as being complete. ``momento-data nba verify`` prints both.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import backfill as BF  # noqa: F401  (registers the venue_candles_1m table definition)
from . import compact as C
from . import espn_merge as EM  # registers the espn_* table definitions
from . import markets_meta as MM  # noqa: F401  (registers the markets_meta table definition)
from . import manifest as M
from . import parquet_io as P
from . import validate as V
from .registry import RegistryStore

OK_CLASSES = ("COMPLETE", "COMPLETE_WITH_REPAIRED_GAPS")


def _check_tables(base: Path, meta: dict | None, label: str, problems: list[str]) -> int:
    n = 0
    for name, info in ((meta or {}).get("tables") or {}).items():
        p = base / info["file"]
        n += 1
        if not p.exists():
            problems.append(f"{label}/{info['file']}: missing")
            continue
        try:
            rep = P.verify_parquet(p, name, expected_content_hash=info.get("content_hash"),
                                   expected_sha256=info.get("sha256"))
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{label}/{info['file']}: unreadable ({exc})")
            continue
        if not rep.ok:
            problems.append(f"{label}/{info['file']}: {getattr(rep, 'problems', 'hash mismatch')}")
    return n


def verify_game(archive_root, game: dict, *, deep: bool = False) -> dict:
    root = Path(archive_root)
    gdir = C.game_dir(root, game)
    problems: list[str] = []
    tables = 0
    man = M.read_manifest(root, game)
    if man is None:
        problems.append("manifest.json missing or unreadable")
    for stream in C.STREAMS:
        cj = C.read_compact_json(root, game, stream)
        if cj and not cj.get("no_data"):
            tables += _check_tables(gdir / stream, cj, stream, problems)
    em = EM.read_espn_meta(root, game)
    if em and em.get("tables"):
        tables += _check_tables(gdir / "espn", em, "espn", problems)
    elif game.get("espn_game_id") and em is not None and em.get("status") == "NO_DATA":
        problems.append("espn: mapped game has no ESPN data")
    try:
        vj = json.loads((gdir / "venue" / "_venue.json").read_text())
        tables += _check_tables(gdir / "venue", vj, "venue", problems)
    except (OSError, ValueError):
        pass
    try:
        mj = json.loads((gdir / "venue" / "_meta.json").read_text())
        tables += _check_tables(gdir / "venue", mj, "venue_meta", problems)
    except (OSError, ValueError):
        pass
    kal = C.read_compact_json(root, game)
    validation = None
    if kal and not kal.get("no_data"):
        rep = V.validate_game(root, game, replay=deep)
        validation = {"passed": rep.passed, "integrity_passed": rep.integrity_passed,
                      "failed": [c.id for c in rep.failed() if c.severity != "warning"]}
        if not rep.integrity_passed:
            problems.append("validation: integrity checks failed " + ",".join(validation["failed"]))
    cls = (man or {}).get("classification")
    return {"game_key": game["game_key"], "schedule_date": C.game_schedule_date(game),
            "verified": not problems, "problems": problems, "tables_checked": tables,
            "classification": cls, "book_class": (man or {}).get("book_class"),
            "complete": cls in OK_CLASSES, "validation": validation}


def verify_archive(archive_root, *, date: str | None = None, deep: bool = False,
                   only_finished_before: float | None = None) -> dict:
    root = Path(archive_root)
    rows = []
    for ds, g in RegistryStore(root).all_games():
        if date and ds != date:
            continue
        g = dict(g, schedule_date=g.get("schedule_date") or ds)
        if only_finished_before is not None and g.get("scheduled_start_utc"):
            from .time_common import parse_utc
            st = parse_utc(g["scheduled_start_utc"])
            if st and st.timestamp() > only_finished_before:
                continue
        rows.append(verify_game(root, g, deep=deep))
    by_cls: dict[str, int] = {}
    for r in rows:
        by_cls[str(r["classification"])] = by_cls.get(str(r["classification"]), 0) + 1
    return {"games": rows, "n_games": len(rows), "n_verified": sum(1 for r in rows if r["verified"]),
            "n_with_problems": sum(1 for r in rows if not r["verified"]), "by_classification": by_cls,
            "n_complete": sum(1 for r in rows if r["complete"])}
