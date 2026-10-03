"""Read-only SSM observe of momento-nba-001.service. No submit. No control.

RUNNING != HEALTHY != EXECUTING. Unread is OBSERVATION_UNAVAILABLE, never $0.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import threading
import time
import zlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from roller.ls.host import WRITE_FORBIDDEN, instance_id, region

SERVICE = "momento-nba-001.service"
BINARY = "/usr/local/bin/momento-nba-001"
STATE_DIR = "/var/lib/momento/nba-001"
FIXTURE_ENV = "MOMENTO_NBA001_INSPECT_FIXTURE"
DISABLE_ENV = "MOMENTO_NBA001_OBSERVE"
CACHE_S = 8.0
HEARTBEAT_FRESH_S = 90

INSPECT_SHELL = r"""
set +e
python3 - <<'NBA001_INSPECT_PY'
import base64, hashlib, json, subprocess, zlib
from pathlib import Path

def run(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""

def sha(path):
    p = Path(path)
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None

props = {}
for line in run(["systemctl", "show", "momento-nba-001.service", "--no-pager",
                 "-p", "ActiveState,SubState,MainPID,NRestarts,ActiveEnterTimestamp,MemoryCurrent,MemoryMax,ExecMainStatus,LoadState"]).splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        props[k] = v
status_path = Path("/var/lib/momento/nba-001/status.json")
status_blob = None
if status_path.is_file():
    status_blob = base64.b64encode(zlib.compress(status_path.read_bytes(), 9)).decode()
journal = Path("/var/lib/momento/nba-001/journal.jsonl")
tail = []
if journal.is_file():
    with journal.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 12000))
        tail = fh.read().decode("utf-8", "replace").splitlines()[-25:]
tail_blob = base64.b64encode(zlib.compress("\n".join(tail).encode(), 9)).decode()

def tail_lines(path, n, nbytes=20000):
    p = Path(path)
    if not p.is_file():
        return []
    with p.open("rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - nbytes))
        return fh.read().decode("utf-8", "replace").splitlines()[-n:]

def v1_view():
    d = Path("/var/lib/momento/nba-001")
    p = d / "v1_control_room.json"
    if not p.is_file():
        return None
    try:
        room = json.loads(p.read_text())
    except Exception:
        return {"unreadable": True}
    for k in ("p5", "epochs", "discovery", "authority", "drevo", "positman"):
        room.pop(k, None)
    wsj = room.get("ws_shadow")
    if isinstance(wsj, dict) and isinstance(wsj.get("recent_events"), list):
        wsj["recent_events"] = [str(x)[:180] for x in wsj["recent_events"][-10:]]
    games = []
    for g in room.get("games", []):
        f = g.get("first78") or {}
        games.append({
            "event_id": g.get("event_id"),
            "espn": (g.get("espn") if isinstance(g.get("espn"), dict) else None),
            "a": g.get("kalshi_book_a"), "b": g.get("kalshi_book_b"),
            "espn_age": g.get("espn_last_success_age_ms"), "espn_err": g.get("espn_last_error"),
            "kalshi_age": g.get("kalshi_last_success_age_ms"), "kalshi_err": g.get("kalshi_last_error"),
            "history": f.get("history_status"), "eligible": f.get("eligible"),
            "reason": f.get("reason"), "touch": f.get("first_touch"), "trade": g.get("trade"),
        })
    room["games"] = games
    return room

def jlines(path, n):
    out = []
    for line in tail_lines(path, n):
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out

def slim_row(r):
    return json.dumps(r)[:600]

v1 = v1_view()
logs = {
    "journal": [l[:300] for l in run(["journalctl", "-u", "momento-nba-001.service", "-n", "40", "--no-pager", "-o", "short-iso"]).splitlines()[-40:]],
    "actions": [slim_row(r) for r in jlines("/var/lib/momento/nba-001/execution.jsonl", 25)],
    "development": [slim_row(r) for r in jlines("/var/lib/momento/nba-001/development.jsonl", 15)],
    "transitions": [slim_row(r) for r in jlines("/var/lib/momento/nba-001/game_transitions.jsonl", 15)],
    "recon": [slim_row(r) for r in jlines("/var/lib/momento/nba-001/portfolio.jsonl", 3)],
}
auth_state = None
ap = Path("/etc/momento/nba-001/authorization.json")
if ap.is_file():
    try:
        a = json.loads(ap.read_text())
        auth_state = {k: a.get(k) for k in ("armed", "runtime_authorized", "orchestra_authorized", "authorized_by", "authorized_at", "expires_at", "note")}
    except Exception:
        auth_state = {"unreadable": True}
disarm_flag = Path("/etc/momento/nba-001/DISARM").exists()

def pack(v1_obj, logs_obj):
    return base64.b64encode(zlib.compress(json.dumps({"room": v1_obj, "logs": logs_obj, "authorization_file": auth_state, "kill_switch": disarm_flag}).encode(), 9)).decode()

# SSM returns at most ~24k characters: shed log volume until the answer fits.
v1_blob = pack(v1, logs)
n = 40
while len(v1_blob) > 14500 and n > 2:
    n = n // 2
    logs = {k: v[-n:] for k, v in logs.items()}
    v1_blob = pack(v1, logs)
print(json.dumps({
    "v1_z": v1_blob,
    "ok": True,
    "unit": props,
    "unit_file_exists": Path("/etc/systemd/system/momento-nba-001.service").is_file(),
    "binary_sha256": sha("/usr/local/bin/momento-nba-001"),
    "config_sha256": sha("/etc/momento/nba-001.toml"),
    "contract_sha256": sha("/etc/momento/nba-001/execution_contract.json"),
    "status_z": status_blob,
    "journal_tail_z": tail_blob,
    "momento_live_active": run(["systemctl", "is-active", "momento-live.service"]),
    "host_mem_available_kb": next((int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemAvailable")), None),
}))
NBA001_INSPECT_PY
"""

TAPE_SHELL = r"""
set +e
python3 - <<'NBA001_TAPE_PY'
import base64, json, zlib
from pathlib import Path
since = __SINCE__
p = Path("/var/lib/momento/nba-001/poll_tape.json")
out = {"ok": False}
if p.is_file():
    try:
        d = json.loads(p.read_text())
        rows = [r for r in d.get("rows", []) if r.get("seq", 0) > since]
        # SSM returns at most ~24k characters: keep the newest rows that fit.
        while True:
            blob = base64.b64encode(zlib.compress(json.dumps(rows).encode(), 9)).decode()
            if len(blob) < 17000 or len(rows) <= 10:
                break
            rows = rows[len(rows) // 4:]
        out = {"ok": True, "written_ms": d.get("written_ms"), "rows_z": blob, "n": len(rows)}
    except Exception as exc:
        out = {"ok": False, "reason": "tape unreadable"}
print(json.dumps(out))
NBA001_TAPE_PY
"""

_lock = threading.Lock()
_tape_lock = threading.Lock()
_tape_cache: dict[str, Any] = {"at": 0.0, "since": -1, "value": None}
_cache: dict[str, Any] = {"at": 0.0, "value": None}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unread(reason: str) -> dict[str, Any]:
    return {"ok": False, "status": "OBSERVATION_UNAVAILABLE", "reason": reason, "observed_at": _now()}


def inspect_script() -> str:
    if WRITE_FORBIDDEN.search(INSPECT_SHELL):
        raise PermissionError("nba-001 inspect refuses host-mutating commands")
    return INSPECT_SHELL


def _aws(args: list[str], timeout: int) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["aws", *args], check=False, capture_output=True, text=True, timeout=timeout)


def _ssm_inspect() -> dict[str, Any]:
    return _ssm_run(inspect_script(), "nba-001 read-only status observe")


def _ssm_run(script: str, comment: str) -> dict[str, Any]:
    ident = instance_id()
    if not ident.startswith("i-"):
        return unread("instance id invalid")
    try:
        send = _aws(
            [
                "ssm", "send-command", "--instance-ids", ident,
                "--document-name", "AWS-RunShellScript",
                "--comment", comment,
                "--parameters", json.dumps({"commands": [script]}),
                "--region", region(), "--output", "json",
            ],
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return unread("aws cli unavailable")
    if send.returncode != 0:
        return unread("ssm send-command failed")
    try:
        command_id = json.loads(send.stdout)["Command"]["CommandId"]
    except (json.JSONDecodeError, KeyError, TypeError):
        return unread("ssm send-command unreadable")
    for _ in range(40):
        time.sleep(0.4)
        try:
            inv = _aws(
                ["ssm", "get-command-invocation", "--command-id", str(command_id),
                 "--instance-id", ident, "--region", region(), "--output", "json"],
                timeout=15,
            )
        except subprocess.TimeoutExpired:
            continue
        if inv.returncode != 0:
            continue
        try:
            body = json.loads(inv.stdout)
        except json.JSONDecodeError:
            continue
        state = str(body.get("Status") or "")
        if state in {"Pending", "InProgress", "Delayed"}:
            continue
        if state != "Success":
            return unread(f"ssm invocation {state or 'failed'}")
        try:
            parsed = json.loads(str(body.get("StandardOutputContent") or "").strip())
        except json.JSONDecodeError:
            return unread("ssm inspect unreadable")
        return parsed if isinstance(parsed, dict) else unread("ssm inspect invalid")
    return unread("ssm inspect timeout")


def obj_or_empty(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _unz(blob: Any) -> str | None:
    if not isinstance(blob, str) or not blob:
        return None
    try:
        return zlib.decompress(base64.b64decode(blob)).decode("utf-8", "replace")
    except (ValueError, zlib.error):
        return None


def raw_inspect(*, refresh: bool = False) -> dict[str, Any]:
    fixture = (os.environ.get(FIXTURE_ENV) or "").strip()
    if fixture:
        try:
            value = json.loads(Path(fixture).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return unread("inspect fixture unreadable")
        return value if isinstance(value, dict) else unread("inspect fixture invalid")
    if (os.environ.get(DISABLE_ENV) or "").strip().lower() == "off":
        return unread("observe disabled")
    with _lock:
        if not refresh and _cache["value"] is not None and time.time() - _cache["at"] < CACHE_S:
            return _cache["value"]
        value = _ssm_inspect()
        _cache.update(at=time.time(), value=value)
        return value


def observe(*, refresh: bool = False) -> dict[str, Any]:
    raw = raw_inspect(refresh=refresh)
    if not raw.get("ok"):
        return {
            "runtime": "OBSERVATION_UNAVAILABLE",
            "reason": raw.get("reason"),
            "observed_at": raw.get("observed_at") or _now(),
            "heartbeat": "UNAVAILABLE",
            "running": "UNAVAILABLE",
            "healthy": "UNAVAILABLE",
            "executing": False,
            "status": None,
        }
    unit = raw.get("unit") if isinstance(raw.get("unit"), dict) else {}
    if not raw.get("unit_file_exists") or unit.get("LoadState") == "not-found":
        return {
            "runtime": "NOT_DEPLOYED",
            "observed_at": _now(),
            "heartbeat": "UNAVAILABLE",
            "running": False,
            "healthy": False,
            "executing": False,
            "status": None,
            "momento_live_active": raw.get("momento_live_active"),
        }
    status: dict[str, Any] | None = None
    text = _unz(raw.get("status_z"))
    if text:
        try:
            parsed = json.loads(text)
            status = parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            status = None
    journal_tail = []
    for line in (_unz(raw.get("journal_tail_z")) or "").splitlines():
        try:
            journal_tail.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    v1 = None
    v1_text = _unz(raw.get("v1_z"))
    if v1_text:
        try:
            parsed_v1 = json.loads(v1_text)
            v1 = parsed_v1 if isinstance(parsed_v1, dict) else None
        except json.JSONDecodeError:
            v1 = None
    room = obj_or_empty(v1.get("room")) if v1 else {}
    running = unit.get("ActiveState") == "active" and unit.get("SubState") == "running"
    heartbeat_at = status.get("heartbeat_at") if status else None
    age = int(time.time()) - int(heartbeat_at) if isinstance(heartbeat_at, int) else None
    fresh = age is not None and age <= HEARTBEAT_FRESH_S
    binary_match = bool(status) and status.get("binary_sha256") == raw.get("binary_sha256")
    return {
        "runtime": "DEPLOYED",
        "observed_at": _now(),
        "service": SERVICE,
        "unit": unit,
        "running": running,
        "heartbeat_at": heartbeat_at,
        "heartbeat_age_s": age,
        "heartbeat": "FRESH" if fresh else ("STALE" if age is not None else "UNAVAILABLE"),
        "healthy": bool(running and fresh and binary_match),
        "binary_sha256_on_disk": raw.get("binary_sha256"),
        "binary_matches_process": binary_match,
        "config_sha256": raw.get("config_sha256"),
        "contract_sha256_on_disk": raw.get("contract_sha256"),
        "executing": room.get("executing") is True,
        "armed": room.get("armed") is True,
        "v1": v1,
        "momento_live_active": raw.get("momento_live_active"),
        "host_mem_available_kb": raw.get("host_mem_available_kb"),
        "status": status,
        "journal_tail": journal_tail,
    }


def observe_tape(since: int = 0) -> dict[str, Any]:
    """New poll-tape rows (ESPN polls, Kalshi polls, model outputs) with seq > since. Read-only."""
    since = max(0, int(since))
    fixture = (os.environ.get(FIXTURE_ENV) or "").strip()
    if fixture or (os.environ.get(DISABLE_ENV) or "").strip().lower() == "off":
        return {"ok": False, "rows": [], "observed_at": _now(), "reason": "tape needs a live observe"}
    with _tape_lock:
        if _tape_cache["value"] is not None and _tape_cache["since"] == since and time.time() - _tape_cache["at"] < 0.8:
            return _tape_cache["value"]
        script = TAPE_SHELL.replace("__SINCE__", str(since))
        if WRITE_FORBIDDEN.search(script):
            raise PermissionError("nba-001 tape refuses host-mutating commands")
        raw = _ssm_run(script, "nba-001 read-only poll tape")
        rows: list[Any] = []
        text = _unz(raw.get("rows_z")) if raw.get("ok") else None
        if text:
            try:
                rows = json.loads(text)
            except json.JSONDecodeError:
                rows = []
        value = {
            "ok": bool(raw.get("ok")),
            "reason": raw.get("reason"),
            "observed_at": _now(),
            "written_ms": raw.get("written_ms"),
            "rows": rows if isinstance(rows, list) else [],
        }
        _tape_cache.update(at=time.time(), since=since, value=value)
        return value
