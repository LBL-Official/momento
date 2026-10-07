"""Periodic, idempotent archive jobs (run by the agent every ``jobs_interval_s``, or by hand).

``python -m momento_archive.jobs --root <archive root> [--config <archive.toml>] [--once]``

Per run, in order:

1. disk thresholds -> alerts; ``HALT_NEW_OPTIONAL_DERIVED_DATA`` gates Tier-2 derived work only
   (raw tapes and compaction are never skipped for disk reasons, and nothing is ever deleted);
2. optional history registration + backfill of finished games that have no WebSocket book;
3. per finished game: compact every tape stream, merge ESPN, normalize venue candles, validate,
   write the manifest, derive candles (and shadow research when available);
4. season index, storage report, alert sync, heartbeat ``health/jobs.json``.

A per-game ``_jobs.json`` fingerprint of all inputs makes an unchanged game a no-op, so running the
jobs twice never duplicates rows or rewrites files. One failing game never stops the others.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import logging
import os
import sys
import time
import traceback
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import alerts as AL
from . import backfill as BF
from . import compact as C
from . import derive as D
from . import espn_merge as EM
from . import health as H
from . import manifest as M
from . import markets_meta as MM
from . import season_index as SI
from . import storage as ST
from . import validate as V
from .config import ArchiveConfig, load_config
from .parquet_io import atomic_write_json, canonical_json, read_parquet
from .registry import RegistryStore
from .time_common import parse_utc

log = logging.getLogger("momento_archive.jobs")
JOBS_VERSION = "jobs-v1.0.0"
FINISHED_AFTER_START_H = 3.0
BACKFILL_AFTER_START_H = 6.0
BACKFILL_MAX_PER_RUN = 8
HISTORY_DAYS = 14
OK_CLASSES = ("COMPLETE", "COMPLETE_WITH_REPAIRED_GAPS")


def _utc_now(clock) -> datetime:
    return datetime.fromtimestamp(clock(), timezone.utc)


def finished(g: dict, now: float) -> bool:
    if g.get("state") == "cancelled":
        return False
    if g.get("state") == "final":
        return True
    start = parse_utc(g.get("scheduled_start_utc"))
    return bool(start and now >= start.timestamp() + FINISHED_AFTER_START_H * 3600)


def _stream_has_tape(root: Path, stream: str) -> bool:
    d = root / "tape" / stream
    return d.exists() and any(d.glob("*/seg_*.mkt*"))


def _game_fingerprint(root: Path, g: dict, parts: dict) -> str:
    body = {"jobs": JOBS_VERSION, "game": {k: g.get(k) for k in (
        "game_key", "sport", "tickers", "espn_game_id", "scheduled_start_utc", "state", "season",
        "mapping_authority", "mapping_confidence", "away_code", "home_code", "kalshi_event")},
        "parts": parts}
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


def _venue_for_compare(table):
    """Backfill venue candles -> the column names derive.candle_compare expects."""
    if "volume_h" in table.column_names and "volume_hundredths" not in table.column_names:
        table = table.append_column("volume_hundredths", table["volume_h"])
    return table


def process_game(cfg: ArchiveConfig, g: dict, *, halt_optional: bool, replay_check: bool = True,
                 force: bool = False) -> dict:
    """Compact -> merge ESPN -> candles -> validate/manifest -> derive for one finished game."""
    root = cfg.root
    res: dict = {"game_key": g["game_key"], "steps": {}, "errors": []}
    gdir = C.game_dir(root, g)
    parts: dict = {}
    for stream in C.STREAMS:
        if not _stream_has_tape(root, stream):
            continue
        try:
            cr = C.compact_game(root, g, stream=stream, force=force)
            res["steps"][f"compact_{stream}"] = cr.status
            parts[f"compact_{stream}"] = cr.inputs_fingerprint
            if cr.errors:
                res["errors"] += [f"{stream}: {e}" for e in cr.errors[:3]]
        except Exception as exc:  # noqa: BLE001
            res["errors"].append(f"compact {stream}: {exc!r}"[:300])
            res["steps"][f"compact_{stream}"] = "FAILED"
    try:
        em = EM.compact_espn_game(root, g, force=force)
        res["steps"]["espn"] = em["status"]
        parts["espn"] = em.get("inputs_fingerprint")
    except Exception as exc:  # noqa: BLE001
        em = None
        res["errors"].append(f"espn: {exc!r}"[:300])
        res["steps"]["espn"] = "FAILED"
    try:
        nc = BF.normalize_candles(root, g)
        res["steps"]["venue_candles"] = nc["status"]
        parts["venue_candles"] = nc.get("inputs_fingerprint")
    except Exception as exc:  # noqa: BLE001
        res["errors"].append(f"candles: {exc!r}"[:300])
    try:
        mm = MM.normalize_meta(root, g)
        res["steps"]["markets_meta"] = mm["status"]
        parts["markets_meta"] = mm.get("inputs_fingerprint")
    except Exception as exc:  # noqa: BLE001
        res["errors"].append(f"markets_meta: {exc!r}"[:300])
    fp = _game_fingerprint(root, g, parts)
    jpath = gdir / "_jobs.json"
    prev = None
    try:
        prev = json.loads(jpath.read_text())
    except (OSError, ValueError):
        pass
    man_exists = M.read_manifest(root, g) is not None
    if prev and prev.get("fingerprint") == fp and man_exists and not force:
        res["steps"]["manifest"] = "UNCHANGED"
        res["classification"] = (M.read_manifest(root, g) or {}).get("classification")
        return res
    try:
        kal_cj = C.read_compact_json(root, g)
        do_replay = replay_check and bool(kal_cj and not kal_cj.get("no_data"))
        man = M.build_manifest(root, g, replay_check=do_replay)
        espn_meta = EM.read_espn_meta(root, g)
        man = EM.merge_into_manifest(root, g, espn_meta) or man
        res["steps"]["manifest"] = "WRITTEN"
        res["classification"] = man.get("classification")
        res["book_class"] = man.get("book_class")
    except Exception as exc:  # noqa: BLE001
        res["errors"].append(f"manifest: {exc!r}"[:300])
        res["steps"]["manifest"] = "FAILED"
        log.error("manifest failed for %s: %s", g["game_key"], traceback.format_exc())
        return res
    if not halt_optional:
        try:
            kal_cj = C.read_compact_json(root, g)
            if kal_cj and not kal_cj.get("no_data"):
                venue = None
                vp = BF.venue_dir(root, g) / "venue_candles_1m.parquet"
                if vp.exists():
                    venue = _venue_for_compare(read_parquet(vp))
                D.derive_game(root, g, venue_candles=venue)
                res["steps"]["derive"] = "OK"
        except Exception as exc:  # noqa: BLE001
            res["errors"].append(f"derive: {exc!r}"[:300])
            res["steps"]["derive"] = "FAILED"
        try:
            from . import shadow as SH   # research-only and optional: any failure to load degrades, never aborts
        except Exception as exc:  # noqa: BLE001 - ImportError, or a broken/half-written module
            SH = None
            if not isinstance(exc, ImportError):
                res["errors"].append(f"shadow module failed to load: {exc!r}"[:200])
        if SH is not None:
            try:
                espn_rows = EM.read_state_rows(root, g) if hasattr(EM, "read_state_rows") else []
                SH.run_game_shadow(root, g, espn_rows)
                res["steps"]["shadow"] = "OK"
            except Exception as exc:  # noqa: BLE001
                res["errors"].append(f"shadow: {exc!r}"[:300])
                res["steps"]["shadow"] = "FAILED"
    else:
        res["steps"]["derive"] = "HALTED_DISK"
    atomic_write_json(jpath, {"fingerprint": fp, "jobs_version": JOBS_VERSION,
                              "generated_at": _utc_now(time.time).strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "errors": res["errors"]})
    return res


def register_history(cfg: ArchiveConfig, *, days: int = HISTORY_DAYS, now: float | None = None,
                     transport_kalshi=None, transport_espn=None) -> dict:
    """Run discovery over the last ``days`` days so finished games are in the registry (they can
    then be backfilled). Idempotent; uses unrecorded public fetches like the agent's discovery."""
    from .discovery import default_fetchers, discover
    from .espn import EspnClient
    from .kalshi_public import KalshiPublic
    wide = replace(cfg, discovery_days_back=days, kalshi_settled_max_pages=max(cfg.kalshi_settled_max_pages, 10))
    espn = EspnClient(wide, transport=transport_espn)
    kal = KalshiPublic(wide, transport=transport_kalshi)
    store = RegistryStore(cfg.root)
    dt = datetime.fromtimestamp(time.time() if now is None else now, timezone.utc)
    return discover(wide, None, default_fetchers(wide, espn, kal), store=store, now=dt)


def pending_backfill(cfg: ArchiveConfig, now: float) -> list[dict]:
    """Finished games with no WebSocket book that have not been backfilled yet."""
    root = cfg.root
    state = BF._load_state(root / "cache" / BF.STATE_FILE)
    out = []
    for ds, g in RegistryStore(root).all_games():
        g = dict(g, schedule_date=g.get("schedule_date") or ds)
        start = parse_utc(g.get("scheduled_start_utc"))
        if g.get("state") == "cancelled" or not start or now < start.timestamp() + BACKFILL_AFTER_START_H * 3600:
            continue
        if state.get(g["game_key"], {}).get("done"):
            continue
        out.append(g)
    out.sort(key=lambda g: g.get("scheduled_start_utc") or "")
    return out


def sync_alerts(cfg: ArchiveConfig, store: AL.AlertStore, status: dict, results: list[dict],
                disk: ST.DiskStatus, now: float) -> None:
    store.sync("DISK_WARN", {"disk": ("WARN", f"free {disk.free_bytes / ST.GB:.1f} GiB", None)}
               if disk.level == "WARN" else {})
    store.sync("DISK_CRITICAL", {"disk": ("CRITICAL", f"free {disk.free_bytes / ST.GB:.1f} GiB; optional derived "
                                         "data halted, raw capture continues", None)} if disk.level == "CRITICAL" else {})
    store.sync("COLLECTOR_DEAD", {"collector": ("CRITICAL" if status["CAPTURE_STOPPED_DURING_LIVE_GAME"] else "WARN",
                                                "collector heartbeat missing or stale", None)}
               if not status["COLLECTOR_RUNNING"] and status["CURRENT_GAMES"] else {})
    store.sync("CAPTURE_STOPPED_DURING_LIVE_GAME",
               {"live": ("CRITICAL", "live game(s) in window without a running collector: "
                         + ",".join(status["CURRENT_GAMES"]), None)} if status["CAPTURE_STOPPED_DURING_LIVE_GAME"] else {})
    store.sync("AGENT_DEAD", {"agent": ("CRITICAL", "agent heartbeat stale", None)} if not status["AGENT_RUNNING"] else {})
    store.sync("ESPN_UNMAPPED", {k: ("WARN", "no explicit ESPN id mapped", None) for k in status["UNMAPPED_GAMES"]})
    compaction = {r["game_key"]: ("WARN", "; ".join(r["errors"])[:300], None) for r in results if r["errors"]}
    store.sync("COMPACTION_FAILED", compaction)
    incomplete, missing_settle, failed = {}, {}, {}
    for r in results:
        man = M.read_manifest(cfg.root, {"game_key": r["game_key"], "sport": r.get("sport", "NBA"),
                                         "schedule_date": r.get("schedule_date")}) if r.get("schedule_date") else None
        if man is None:
            continue
        cls = man.get("classification")
        if cls == "FAILED":
            failed[r["game_key"]] = ("CRITICAL", "validation failed: " + ",".join(man.get("classification_reasons", [])[:3]), None)
        elif cls not in OK_CLASSES and cls != "HISTORICAL_UNAVAILABLE":
            incomplete[r["game_key"]] = ("WARN", f"{cls}: " + ",".join(man.get("classification_reasons", [])[:4]), None)
        if not man.get("settlement_present") and cls != "HISTORICAL_UNAVAILABLE":
            missing_settle[r["game_key"]] = ("WARN", "settlement missing", None)
    store.sync("VALIDATION_FAILED", failed)
    store.sync("MANIFEST_INCOMPLETE", incomplete)
    store.sync("SETTLEMENT_MISSING", missing_settle)


def run_jobs(cfg: ArchiveConfig, *, now: float | None = None, games: list[dict] | None = None,
             do_backfill: bool = True, history: bool = True, replay_check: bool = True,
             force: bool = False, transports: dict | None = None) -> dict:
    root = cfg.root
    (root / "health").mkdir(parents=True, exist_ok=True)
    lock = open(root / "health" / "jobs.lock", "ab")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return {"status": "BUSY"}
    t0 = time.time()
    now = t0 if now is None else now
    transports = transports or {}
    summary: dict = {"status": "OK", "started": t0, "games": [], "backfill": None, "history": None, "errors": []}
    try:
        th = ST.DiskThresholds(cfg.warn_free_gb, cfg.critical_free_gb, cfg.halt_optional_free_gb)
        disk = ST.disk_status(root, th)
        summary["disk_level"], summary["halt_optional"] = disk.level, disk.halt_optional
        # --- history registration + backfill (bounded per run; rate limited to rest_capture_rps)
        state_dir = root / "cache"
        if history and do_backfill:
            hp = state_dir / "history_registered.json"
            try:
                last = json.loads(hp.read_text()).get("at", 0)
            except (OSError, ValueError):
                last = 0
            if now - last > 24 * 3600:
                try:
                    summary["history"] = register_history(cfg, now=now, transport_kalshi=transports.get("kalshi"),
                                                          transport_espn=transports.get("espn"))
                    state_dir.mkdir(parents=True, exist_ok=True)
                    hp.write_text(json.dumps({"at": now}))
                except Exception as exc:  # noqa: BLE001
                    summary["errors"].append(f"history: {exc!r}"[:300])
        if do_backfill:
            todo = pending_backfill(cfg, now)[:BACKFILL_MAX_PER_RUN]
            if todo:
                try:
                    summary["backfill"] = BF.backfill_games(cfg, todo, kalshi_transport=transports.get("kalshi"),
                                                            espn_transport=transports.get("espn"),
                                                            clock=lambda: now)
                except Exception as exc:  # noqa: BLE001
                    summary["errors"].append(f"backfill: {exc!r}"[:300])
        # --- per-game processing
        pool = games
        if pool is None:
            pool = [dict(g, schedule_date=g.get("schedule_date") or ds) for ds, g in RegistryStore(root).all_games()]
        results = []
        for g in sorted((x for x in pool if finished(x, now)), key=lambda x: x.get("scheduled_start_utc") or ""):
            r = process_game(cfg, g, halt_optional=disk.halt_optional, replay_check=replay_check, force=force)
            r["schedule_date"], r["sport"] = g.get("schedule_date"), g.get("sport")
            results.append(r)
        summary["games"] = results
        compaction_ok = any(v == "OK" or v in ("WRITTEN", "UNCHANGED", "REWRITTEN") for r in results
                            for k, v in r["steps"].items() if k.startswith("compact_"))
        # --- index, storage, alerts
        summary["index"] = SI.write_index(root)
        sizes = {st: ST.stream_report(root, st)["total"] for st in ("kalshi", "espn", "rest", "backfill")}
        ST.write_report(root / "index" / "storage_latest.json", {"generated_at": now, "streams": sizes,
                                                                  "disk_free_bytes": disk.free_bytes})
        status = H.collect_status(root, now=now, jobs_interval_s=cfg.jobs_interval_s, thresholds=th)
        sync_alerts(cfg, AL.AlertStore(root), status, results, disk, now)
        summary["alerts_open"] = len(AL.AlertStore(root).active())
        errs = [e for r in results for e in r["errors"]]
        summary["errors"] += errs[:50]
        summary["finished"] = time.time()
        hb = {"pid": os.getpid(), "now": summary["finished"], "last_ok": summary["finished"],
              "last_compaction_ok": summary["finished"] if compaction_ok else None,
              "duration_s": summary["finished"] - t0, "games_processed": len(results),
              "errors": len(summary["errors"]), "version": JOBS_VERSION}
        prev = {}
        try:
            prev = json.loads((root / "health" / "jobs.json").read_text())
        except (OSError, ValueError):
            pass
        if not compaction_ok and prev.get("last_compaction_ok"):
            hb["last_compaction_ok"] = prev["last_compaction_ok"]
        atomic_write_json(root / "health" / "jobs.json", hb)
    except Exception as exc:  # noqa: BLE001 - the jobs process must report, not crash silently
        summary["status"] = "FAILED"
        summary["errors"].append(f"{type(exc).__name__}: {exc}"[:500])
        log.error("jobs failed: %s", traceback.format_exc())
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()
    return summary


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="momento_archive.jobs")
    ap.add_argument("--root")
    ap.add_argument("--config")
    ap.add_argument("--no-backfill", action="store_true")
    ap.add_argument("--force", action="store_true", help="recompute even if inputs are unchanged")
    ap.add_argument("--once", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config(args.config, root=args.root)
    summary = run_jobs(cfg, do_backfill=not args.no_backfill, force=args.force)
    brief = {k: v for k, v in summary.items() if k != "games"}
    brief["games"] = {r["game_key"]: (r.get("classification"), r["errors"][:1]) for r in summary.get("games", [])}
    print(json.dumps(brief, indent=2, default=str))
    return 0 if summary["status"] in ("OK", "BUSY") else 1


if __name__ == "__main__":
    sys.exit(main())
