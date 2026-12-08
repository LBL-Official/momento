"""Runtime liveness: heartbeat file, RSS, systemd watchdog (stdlib only, no new dependency).

The runtime process writes `<data>/live_health.json` at the end of every live cycle (and on every other progress point: a supervisor cycle, one pregame model) and,
when started by systemd with WatchdogSec=, pings the watchdog from a small thread ONLY while the main loop made progress within `progress_s`; a hung or starved loop stops
the pings and systemd restarts the unit (Restart=always). The API (a different process) reads the file: `read()` -> last_cycle_ts, cycle_age_s, stale (> 180 s), rss_mb.
Research only; touches no bot.
"""
from __future__ import annotations

import json
import os
import socket
import threading
import time
from pathlib import Path

STALE_S = 180.0
FILE = "live_health.json"


def rss_mb(pid: int | None = None) -> float | None:
    """Resident set size in MB: /proc/<pid>/statm on Linux (hz-1), psutil / ps elsewhere (Mac). None when unknown."""
    pid = pid or os.getpid()
    try:
        with open(f"/proc/{pid}/statm") as f:
            return round(int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6, 1)
    except (OSError, ValueError, IndexError):
        pass
    try:
        import psutil
        return round(psutil.Process(pid).memory_info().rss / 1e6, 1)
    except Exception:       # noqa: BLE001
        pass
    try:
        import subprocess
        return round(int(subprocess.check_output(["ps", "-o", "rss=", "-p", str(pid)], text=True).strip()) / 1e3, 1)
    except Exception:       # noqa: BLE001
        return None


def sd_notify(msg: str) -> bool:
    """Send `msg` (e.g. 'WATCHDOG=1', 'READY=1') to systemd's NOTIFY_SOCKET. False when not under systemd."""
    path = os.environ.get("NOTIFY_SOCKET")
    if not path:
        return False
    if path.startswith("@"):
        path = "\0" + path[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.connect(path)
            s.sendall(msg.encode())
        return True
    except OSError:
        return False


class Heartbeat:
    def __init__(self, data_dir, *, progress_s: float | None = None, clock=time.time):
        self.path = Path(data_dir) / FILE
        self.clock = clock
        self.progress_s = float(progress_s if progress_s is not None else os.environ.get("NCAAB_WATCHDOG_PROGRESS_S", "60"))
        self.last = clock()
        self.stats: dict = {}
        self._thread = None
        self._stop = threading.Event()
        self.pings = 0

    def beat(self, **stats) -> None:
        """Record progress (and optionally the cycle stats); writes the file atomically (best effort)."""
        self.last = self.clock()
        if stats:
            self.stats = stats
        doc = {"last_cycle_ts": self.last, "last_cycle_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.last)), "pid": os.getpid(), "rss_mb": rss_mb(), **self.stats}
        try:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(doc, default=str))
            os.replace(tmp, self.path)
        except OSError:
            pass

    def fresh(self) -> bool:
        return self.clock() - self.last <= self.progress_s

    def start_watchdog(self) -> bool:
        """Ping systemd (WATCHDOG=1) every WatchdogSec/3 while `fresh()`. No-op (False) when the unit has no WatchdogSec / not under systemd."""
        usec = os.environ.get("WATCHDOG_USEC")
        if not usec or not os.environ.get("NOTIFY_SOCKET") or self._thread is not None:
            return False
        every = max(0.05, int(usec) / 1e6 / 3.0)
        sd_notify("READY=1")

        def loop():
            while not self._stop.wait(every):
                if self.fresh():
                    if sd_notify("WATCHDOG=1"):
                        self.pings += 1
        self._thread = threading.Thread(target=loop, name="ncaab-watchdog", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()


def read(data_dir, *, stale_s: float = STALE_S, now: float | None = None) -> dict:
    """What /api/health reports about the runtime loop: last_cycle_ts (epoch s), cycle_age_s, stale, rss_mb (of the runtime process). Missing file -> stale=None (unknown)."""
    p = Path(data_dir) / FILE
    now = time.time() if now is None else now
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return {"last_cycle_ts": None, "cycle_age_s": None, "stale": None, "rss_mb": None, "note": f"no {FILE} (runtime has not written a heartbeat)"}
    ts = float(d.get("last_cycle_ts") or 0)
    age = round(now - ts, 1)
    pid = d.get("pid")
    live_rss = rss_mb(int(pid)) if pid else None
    return {"last_cycle_ts": ts, "last_cycle_utc": d.get("last_cycle_utc"), "cycle_age_s": age, "stale": age > stale_s, "stale_after_s": stale_s,
            "rss_mb": live_rss if live_rss is not None else d.get("rss_mb"), "runtime_pid": pid, "last_cycle": {k: v for k, v in d.items() if k not in ("last_cycle_ts", "last_cycle_utc", "pid", "rss_mb")}}
