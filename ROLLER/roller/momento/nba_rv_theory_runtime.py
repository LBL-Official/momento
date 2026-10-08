"""Read-only SSM observe of momento-nba-rv-theory.service (nba-rv-theory-001, SHADOW ONLY).

Same conventions as roller.momento.nba_001_runtime: the inspect script is checked against
WRITE_FORBIDDEN before it is sent, an unreadable host is OBSERVATION_UNAVAILABLE (never $0),
and nothing here can start/stop/restart the service or submit anything.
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
from typing import Any

from roller.ls.host import WRITE_FORBIDDEN

SERVICE = "momento-nba-rv-theory.service"
STATE_DIR = "/var/lib/momento/nba-rv-theory"
DEFAULT_INSTANCE = "i-0959befcd2afcd7f3"   # momento-nba-rv-theory (t4g.small, us-east-1a), NOT the momento-paper nano
INSTANCE_ENV = "MOMENTO_NBARV_INSTANCE_ID"
REGION_ENV = "MOMENTO_NBARV_REGION"
DISABLE_ENV = "MOMENTO_NBARV_OBSERVE"
FIXTURE_ENV = "MOMENTO_NBARV_INSPECT_FIXTURE"
CACHE_S = 8.0
HEARTBEAT_FRESH_S = 60

INSPECT_SHELL = r"""
set +e
python3 - <<'NBARV_INSPECT_PY'
import base64, json, subprocess, zlib
from pathlib import Path

def run(args):
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:
        return ""

props = {}
for line in run(["systemctl", "show", "momento-nba-rv-theory.service", "--no-pager",
                 "-p", "ActiveState,SubState,MainPID,NRestarts,ActiveEnterTimestamp,MemoryCurrent,MemoryMax,ExecMainStatus,LoadState"]).splitlines():
    if "=" in line:
        k, v = line.split("=", 1)
        props[k] = v
status_path = Path("/var/lib/momento/nba-rv-theory/status.json")
status_z = None
if status_path.is_file():
    raw = status_path.read_bytes()
    status_z = base64.b64encode(zlib.compress(raw, 9)).decode()
journal = [l[:300] for l in run(["journalctl", "-u", "momento-nba-rv-theory.service", "-n", "30", "--no-pager", "-o", "short-iso"]).splitlines()[-30:]]
journal_z = base64.b64encode(zlib.compress("\n".join(journal).encode(), 9)).decode()
git_sha = Path("/opt/momento-nba-rv-theory/app/GIT_SHA").read_text().strip() if Path("/opt/momento-nba-rv-theory/app/GIT_SHA").is_file() else None
build_id = Path("/opt/momento-nba-rv-theory/app/BUILD_ID").read_text().strip() if Path("/opt/momento-nba-rv-theory/app/BUILD_ID").is_file() else None
rs = Path("/var/lib/momento/nba-rv-theory/report_summary.json")
report_z = base64.b64encode(zlib.compress(rs.read_bytes(), 9)).decode() if rs.is_file() else None
store = Path("/var/lib/momento/nba-rv-theory/store")
days = sorted(p.name for p in store.iterdir() if p.is_dir()) if store.is_dir() else []
du = run(["du", "-sk", str(store)]).split("\t")[0] if store.is_dir() else None
print(json.dumps({"ok": True, "unit": props, "status_z": status_z, "journal_z": journal_z, "git_sha": git_sha, "build_id": build_id, "report_z": report_z,
                  "store_days": days[-5:], "store_kb": du,
                  "host_mem_available_kb": next((int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith("MemAvailable")), None)}))
NBARV_INSPECT_PY
"""

_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "value": None}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def unread(reason: str) -> dict[str, Any]:
    return {"ok": False, "status": "OBSERVATION_UNAVAILABLE", "reason": reason, "observed_at": _now(), "service": SERVICE}


def inspect_script() -> str:
    if WRITE_FORBIDDEN.search(INSPECT_SHELL):
        raise RuntimeError("nba-rv-theory inspect script contains a forbidden write pattern")
    return INSPECT_SHELL


def _instance() -> str:
    return os.environ.get(INSTANCE_ENV) or DEFAULT_INSTANCE


def _region() -> str:
    return os.environ.get(REGION_ENV) or "us-east-1"


def _ssm_inspect() -> dict[str, Any]:
    fixture = os.environ.get(FIXTURE_ENV)
    if fixture:
        with open(fixture, "r", encoding="utf-8") as fh:
            return json.load(fh)
    if os.environ.get(DISABLE_ENV, "1") == "0":
        return unread("OBSERVE_DISABLED")
    script = inspect_script()
    params = json.dumps({"commands": [script]})
    try:
        cid = subprocess.run(
            ["aws", "ssm", "send-command", "--region", _region(), "--instance-ids", _instance(), "--document-name", "AWS-RunShellScript",
             "--comment", "nba-rv-theory read-only status observe", "--parameters", params, "--timeout-seconds", "60",
             "--query", "Command.CommandId", "--output", "text"],
            capture_output=True, text=True, timeout=30, check=True).stdout.strip()
    except (subprocess.SubprocessError, FileNotFoundError) as exc:
        return unread(f"SSM_SEND_FAILED:{type(exc).__name__}")
    for _ in range(40):
        time.sleep(0.4)
        try:
            out = subprocess.run(
                ["aws", "ssm", "get-command-invocation", "--region", _region(), "--command-id", cid, "--instance-id", _instance(),
                 "--query", "[Status,StandardOutputContent]", "--output", "json"],
                capture_output=True, text=True, timeout=30).stdout
            status, stdout = json.loads(out)
        except (subprocess.SubprocessError, ValueError, TypeError):
            continue
        if status in ("Success", "Failed", "Cancelled", "TimedOut"):
            if status != "Success":
                return unread(f"SSM_{status.upper()}")
            try:
                return json.loads(stdout.strip().splitlines()[-1])
            except (ValueError, IndexError):
                return unread("INSPECT_UNPARSEABLE")
    return unread("SSM_TIMEOUT")


def _inflate(blob: str | None):
    if not blob:
        return None
    try:
        return json.loads(zlib.decompress(base64.b64decode(blob)).decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def observe(force: bool = False) -> dict[str, Any]:
    """Cached read-only observation. ``RUNNING != HEALTHY != EXECUTING`` (and EXECUTING is impossible here)."""
    with _lock:
        if not force and _cache["value"] is not None and time.monotonic() - _cache["at"] < CACHE_S:
            return _cache["value"]
        raw = _ssm_inspect()
        if not raw.get("ok"):
            value = {**raw, "observed_at": _now()}
        else:
            status = _inflate(raw.get("status_z"))
            journal = None
            try:
                journal = zlib.decompress(base64.b64decode(raw["journal_z"])).decode("utf-8").splitlines() if raw.get("journal_z") else None
            except Exception:  # noqa: BLE001
                journal = None
            hb_age = None
            if status and status.get("heartbeat_at"):
                try:
                    hb = datetime.fromisoformat(status["heartbeat_at"])
                    hb_age = (datetime.now(timezone.utc) - hb).total_seconds()
                except ValueError:
                    hb_age = None
            unit = raw.get("unit") or {}
            running = unit.get("ActiveState") == "active"
            healthy = running and hb_age is not None and hb_age < HEARTBEAT_FRESH_S and bool(status) and status.get("mode") == "SHADOW"
            value = {"ok": True, "status": "OBSERVED", "observed_at": _now(), "service": SERVICE, "instance_id": _instance(),
                     "running": running, "healthy": healthy, "executing": False, "heartbeat_age_s": hb_age,
                     "unit": unit, "git_sha": raw.get("git_sha"), "build_id": raw.get("build_id"), "store_days": raw.get("store_days"),
                     "store_kb": raw.get("store_kb"), "host_mem_available_kb": raw.get("host_mem_available_kb"),
                     "status_json": status, "journal": journal, "report_summary": _inflate(raw.get("report_z"))}
        _cache["at"] = time.monotonic()
        _cache["value"] = value
        return value
