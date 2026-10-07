"""Durable alerts. File-backed only: no SNS/email is invented (the repo's SNS sink is
unconfigured). ``alerts/alerts.jsonl`` is an append-only history of open/resolve
transitions; ``alerts/active.json`` is the current set, rewritten atomically.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

# The kinds the archive raises (spec section 39 plus the operational ones).
KINDS = (
    "ARCHIVER_DEAD", "COLLECTOR_DEAD", "AGENT_DEAD", "GAME_NOT_SUBSCRIBED", "BOOK_GAP",
    "CAPTURE_STOPPED_DURING_LIVE_GAME", "DISK_WARN", "DISK_CRITICAL", "COMPACTION_FAILED",
    "MANIFEST_INCOMPLETE", "SETTLEMENT_MISSING", "ESPN_UNMAPPED", "REGISTRY_UNREADABLE",
    "DISCOVERY_STALE", "COLLECTOR_DEGRADED", "HOST_SLEEP_GAP", "DROPPED_BACKPRESSURE",
    "VALIDATION_FAILED", "BACKFILL_FAILED",
)
SEVERITIES = ("INFO", "WARN", "CRITICAL")


@dataclass(frozen=True)
class Alert:
    kind: str
    key: str
    severity: str
    message: str
    detail: dict
    first_seen: float
    last_seen: float
    count: int


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


class AlertStore:
    def __init__(self, root: str | Path, *, clock=time.time):
        self.dir = Path(root) / "alerts"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.history = self.dir / "alerts.jsonl"
        self.active_path = self.dir / "active.json"
        self._clock = clock
        self._active: dict[str, dict] = {}
        self._load()

    # state ----------------------------------------------------------------
    def _load(self) -> None:
        try:
            data = json.loads(self.active_path.read_text())
            self._active = {f"{a['kind']}|{a['key']}": a for a in data.get("alerts", [])}
        except (OSError, ValueError, KeyError):
            self._active = {}

    def _flush_active(self) -> None:
        body = {"updated_at": self._clock(), "alerts": sorted(
            self._active.values(), key=lambda a: (a["kind"], a["key"]))}
        _atomic_write(self.active_path, (json.dumps(body, indent=2, sort_keys=True) + "\n").encode())

    def _append_history(self, event: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.history, "ab") as fh:
            fh.write((json.dumps(event, sort_keys=True) + "\n").encode())
            fh.flush()
            os.fsync(fh.fileno())

    # api ------------------------------------------------------------------
    def raise_alert(self, kind: str, key: str, message: str, *, severity: str = "WARN",
                    detail: dict | None = None) -> bool:
        """Open (or refresh) an alert. Returns True when this is a NEW or escalated alert."""
        if kind not in KINDS:
            raise ValueError(f"unknown alert kind {kind}")
        if severity not in SEVERITIES:
            raise ValueError(f"unknown severity {severity}")
        now = self._clock()
        ident = f"{kind}|{key}"
        cur = self._active.get(ident)
        if cur is None:
            rec = {"kind": kind, "key": key, "severity": severity, "message": message,
                   "detail": detail or {}, "first_seen": now, "last_seen": now, "count": 1}
            self._active[ident] = rec
            self._append_history({"ts": now, "event": "OPEN", **rec})
            self._flush_active()
            return True
        escalated = SEVERITIES.index(severity) > SEVERITIES.index(cur["severity"])
        cur.update(last_seen=now, count=cur["count"] + 1, message=message,
                   detail=detail or cur["detail"])
        if escalated:
            cur["severity"] = severity
            self._append_history({"ts": now, "event": "ESCALATE", **cur})
        self._flush_active()
        return escalated

    def resolve(self, kind: str, key: str, note: str = "") -> bool:
        ident = f"{kind}|{key}"
        cur = self._active.pop(ident, None)
        if cur is None:
            return False
        self._append_history({"ts": self._clock(), "event": "RESOLVE", "kind": kind,
                              "key": key, "note": note, "opened": cur["first_seen"]})
        self._flush_active()
        return True

    def active(self, kind: str | None = None) -> list[dict]:
        out = list(self._active.values())
        return [a for a in out if kind is None or a["kind"] == kind]

    def sync(self, kind: str, desired: dict[str, tuple[str, str, dict | None]]) -> None:
        """Make the set of open alerts of ``kind`` equal ``desired`` (key -> (severity, message, detail))."""
        for key, (sev, msg, detail) in desired.items():
            self.raise_alert(kind, key, msg, severity=sev, detail=detail)
        for a in list(self.active(kind)):
            if a["key"] not in desired:
                self.resolve(kind, a["key"], "condition cleared")
