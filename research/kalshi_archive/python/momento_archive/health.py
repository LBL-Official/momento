"""One-call operational health: answers the section-38 questions without any manual
database spelunking. Reads only heartbeat files, registry files, manifests and tape
directory sizes; never talks to the network.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import storage

COLLECTOR_STALE_S = 30.0
AGENT_STALE_S = 120.0
JOBS_STALE_FACTOR = 3.0   # of the jobs interval
OK_CLASSES = {"COMPLETE", "COMPLETE_WITH_REPAIRED_GAPS"}


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _parse_utc(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def _epoch(v) -> float | None:
    """Heartbeat timestamps are epoch seconds (spec) but ISO-8601 strings are tolerated."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    dt = _parse_utc(v) if isinstance(v, str) else None
    return dt.timestamp() if dt else None


def registry_games(root: Path) -> list[dict]:
    out: list[dict] = []
    for p in sorted((root / "registry" / "games").glob("*.json")):
        data = _read_json(p)
        if not data:
            continue
        for g in data.get("games", []):
            g = dict(g)
            g.setdefault("schedule_date", data.get("schedule_date"))
            out.append(g)
    return out


def manifest_path(root: Path, game: dict) -> Path:
    return (root / "games" / game.get("sport", "NBA") / str(game.get("schedule_date"))
            / game["game_key"] / "manifest.json")


def collect_status(root: str | Path, *, now: float | None = None, jobs_interval_s: float = 600.0,
                   thresholds: storage.DiskThresholds = storage.DiskThresholds(),
                   pid_check=pid_alive) -> dict:
    root = Path(root)
    now = time.time() if now is None else now
    now_dt = datetime.fromtimestamp(now, timezone.utc)
    col = _read_json(root / "health" / "collector.json") or {}
    agent = _read_json(root / "health" / "agent.json") or {}
    jobs = _read_json(root / "health" / "jobs.json") or {}

    def age(h: dict, key: str = "now") -> float | None:
        ts = _epoch(h.get(key))
        return None if ts is None else max(0.0, now - ts)

    col_age, agent_age = age(col), age(agent)
    collector_ok = bool(col) and pid_check(col.get("pid")) and col_age is not None and col_age < COLLECTOR_STALE_S
    agent_ok = bool(agent) and pid_check(agent.get("pid")) and agent_age is not None and agent_age < AGENT_STALE_S
    jobs_last_ok = _epoch(jobs.get("last_ok"))
    jobs_ok = jobs_last_ok is not None and (now - jobs_last_ok) < JOBS_STALE_FACTOR * jobs_interval_s

    games = registry_games(root)
    current, incomplete, failed, missing_manifest, unrecoverable = [], [], [], [], []
    for g in games:
        start = _parse_utc(g.get("scheduled_start_utc"))
        frm, until = _parse_utc(g.get("subscribe_from_utc")), _parse_utc(g.get("subscribe_until_utc"))
        if g.get("state") == "cancelled":
            continue
        if frm and until and frm <= now_dt <= until:
            current.append(g["game_key"])
        mp = manifest_path(root, g)
        manifest = _read_json(mp)
        past = until is not None and now_dt > until
        if manifest:
            cls = manifest.get("classification")
            if cls == "FAILED":
                failed.append(g["game_key"])
            elif cls == "HISTORICAL_UNAVAILABLE":
                unrecoverable.append(g["game_key"])         # terminal: depth predates capture, not "incomplete"
            elif cls not in OK_CLASSES and past:
                incomplete.append(g["game_key"])
        elif past or (start and now_dt > start + timedelta(hours=8)):
            incomplete.append(g["game_key"])
            missing_manifest.append(g["game_key"])

    today = now_dt.strftime("%Y-%m-%d")
    today_bytes = 0
    for stream in ("kalshi", "espn", "rest"):
        d = root / "tape" / stream / today
        if d.exists():
            today_bytes += sum(f.stat().st_size for f in d.glob("seg_*.mkt*"))

    disk = storage.disk_status(root if root.exists() else root.parent, thresholds)
    status = {
        "ARCHIVER_RUNNING": collector_ok and agent_ok,
        "COLLECTOR_RUNNING": collector_ok,
        "AGENT_RUNNING": agent_ok,
        "JOBS_RUNNING_RECENTLY": jobs_ok,
        "CURRENT_GAMES": current,
        "MARKETS_SUBSCRIBED": col.get("subscribed_markets"),
        "MARKETS_HEALTHY": col.get("markets_healthy"),
        "MARKETS_DEGRADED": col.get("markets_degraded"),
        "LAST_EVENT_AGE": col.get("last_event_age_s"),
        "DISK_FREE": disk.free_bytes,
        "DISK_LEVEL": disk.level,
        "HALT_OPTIONAL_DERIVED": disk.halt_optional,
        "TODAY_ARCHIVE_BYTES": today_bytes,
        "INCOMPLETE_GAMES": sorted(set(incomplete)),
        "FAILED_GAMES": sorted(set(failed)),
        "UNRECOVERABLE_GAMES": sorted(set(unrecoverable)),
        "LAST_SUCCESSFUL_COMPACTION": _epoch(jobs.get("last_compaction_ok")),
        "COLLECTOR_HEARTBEAT_AGE_S": col_age,
        "AGENT_HEARTBEAT_AGE_S": agent_age,
        "DROPS_TOTAL": col.get("drops_total"),
        "WS_CONNECTED": col.get("ws_connected"),
        "CONN_GEN": col.get("conn_gen"),
        "POWER": col.get("power"),
        "UNMAPPED_GAMES": [g["game_key"] for g in games if not g.get("espn_game_id")
                           and g.get("state") != "cancelled"],
        "GAMES_REGISTERED": len(games),
    }
    # A live game that is inside its window while the collector is dead is the critical case.
    status["CAPTURE_STOPPED_DURING_LIVE_GAME"] = bool(current) and not collector_ok
    return status


def render_status(st: dict) -> str:
    lines = []
    for k in ("ARCHIVER_RUNNING", "COLLECTOR_RUNNING", "AGENT_RUNNING", "JOBS_RUNNING_RECENTLY",
              "CURRENT_GAMES", "MARKETS_SUBSCRIBED", "MARKETS_HEALTHY", "MARKETS_DEGRADED",
              "LAST_EVENT_AGE", "DISK_FREE", "DISK_LEVEL", "TODAY_ARCHIVE_BYTES",
              "INCOMPLETE_GAMES", "FAILED_GAMES", "UNRECOVERABLE_GAMES", "LAST_SUCCESSFUL_COMPACTION",
              "CAPTURE_STOPPED_DURING_LIVE_GAME", "UNMAPPED_GAMES", "DROPS_TOTAL", "POWER"):
        v = st.get(k)
        if k == "DISK_FREE" and isinstance(v, int):
            v = f"{v / storage.GB:.1f} GiB"
        if k == "TODAY_ARCHIVE_BYTES" and isinstance(v, int):
            v = f"{v / 1024 / 1024:.1f} MiB"
        if k == "LAST_SUCCESSFUL_COMPACTION" and isinstance(v, (int, float)):
            v = datetime.fromtimestamp(v, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if isinstance(v, list):
            v = ",".join(v) if v else "none"
        lines.append(f"{k} = {v}")
    return "\n".join(lines)
