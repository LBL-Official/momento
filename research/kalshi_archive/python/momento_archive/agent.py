"""The archive agent: discovery + ESPN capture + heartbeat + periodic jobs.

``python -m momento_archive.agent --root ~/MomentoArchive/2026-27 --config .../archive.toml``

Threads (all daemon-free, joined on shutdown):

* discovery: ``discover()`` immediately and every ``discovery_interval_s``
* espn: ``EspnCapture.run`` (scoreboard cadence 5/60/600 s, summary per live game)
* heartbeat: ``health/agent.json`` every ``heartbeat_s`` (atomic; epoch-second ``now`` and
  ``started_at`` plus ``pid``, the format ``momento_archive.health`` reads)
* jobs: ``nice -n 10 python -m momento_archive.jobs`` every ``jobs_interval_s`` (only when that
  module exists; never overlapping)

SIGTERM/SIGINT set the stop event; capture stops, the ESPN tape is flushed and sealed, a final
heartbeat is written. Transient errors (network, ESPN/Kalshi 5xx, a bad response) are counted
and retried; they never end the process. Research only: nothing here submits an order.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import __version__
from . import tape as T
from .config import ArchiveConfig, load_config
from .discovery import Fetchers, default_fetchers, discover
from .espn import EspnClient
from .espn_capture import EspnCapture
from .http_common import SharedTape, Transport
from .kalshi_public import KalshiPublic
from .registry import RegistryStore
from .rest_capture import RestCapture
from .storage import DiskThresholds, disk_status
from .time_common import UTC, et_date

log = logging.getLogger("momento_archive.agent")

SUMMARY_LIST_CAP = 50


def _atomic_json(path: Path, obj: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}")
    with open(tmp, "wb") as fh:
        fh.write((json.dumps(obj, indent=2, sort_keys=True, default=str) + "\n").encode())
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _compact_summary(s: dict) -> dict:
    out = {}
    for k, v in s.items():
        if isinstance(v, list) and len(v) > SUMMARY_LIST_CAP:
            out[k] = v[:SUMMARY_LIST_CAP] + [f"... +{len(v) - SUMMARY_LIST_CAP} more"]
        else:
            out[k] = v
    return out


class Agent:
    def __init__(self, config: ArchiveConfig, *, transport: Transport | None = None,
                 espn_transport: Transport | None = None, kalshi_transport: Transport | None = None,
                 fetchers: Fetchers | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep, tape_factory: Callable[[], SharedTape] | None = None,
                 jobs_cmd: list[str] | None = None, tape_lock_retries: int = 5, tape_lock_wait_s: float = 2.0):
        self.cfg = config
        self.root = config.root
        self._clock = clock
        self.started_at = clock()
        self.pid = os.getpid()
        self.stop = threading.Event()
        self.store = RegistryStore(self.root, clock=clock)
        self._tape_factory = tape_factory or (lambda: SharedTape(T.TapeWriter(self.root, T.STREAM_ESPN)))
        self._tape_lock_retries = tape_lock_retries
        self._tape_lock_wait_s = tape_lock_wait_s
        self.tape: SharedTape | None = None
        self._espn_transport = espn_transport or transport
        self._kalshi_transport = kalshi_transport or transport
        self._fetchers_override = fetchers
        self._jobs_cmd = jobs_cmd
        self._sleep = sleep
        self.threads: list[threading.Thread] = []
        self.lock = threading.RLock()
        self.discovery = {"runs": 0, "failures": 0, "last_attempt": None, "last_ok": None, "last_error": None,
                          "summary": None}
        self.jobs = {"enabled": False, "spawns": 0, "last_spawn": None, "last_exit": None, "last_rc": None,
                     "running": False}
        self._jobs_proc: subprocess.Popen | None = None
        self.capture: EspnCapture | None = None
        self.espn: EspnClient | None = None
        self.kalshi: KalshiPublic | None = None
        self.rest: RestCapture | None = None
        self.rest_tape: SharedTape | None = None
        self.rest_client: KalshiPublic | None = None
        self._rest_tape_factory = lambda: SharedTape(T.TapeWriter(self.root, T.STREAM_REST))
        self.heartbeats = 0
        self.thresholds = DiskThresholds(config.warn_free_gb, config.critical_free_gb, config.halt_optional_free_gb)

    # ---------------------------------------------------------------- setup
    def _now(self) -> datetime:
        return datetime.fromtimestamp(self._clock(), UTC)

    def _wait(self, seconds: float) -> None:
        """Backoff/rate-limit sleep that returns as soon as the agent is asked to stop."""
        if self._sleep is not time.sleep:
            self._sleep(seconds)             # a test-injected sleep
        else:
            self.stop.wait(seconds)

    def _open_tape(self, factory=None) -> SharedTape:
        last: Exception | None = None
        factory = factory or self._tape_factory
        for i in range(self._tape_lock_retries):
            try:
                return factory()
            except T.TapeError as exc:          # previous incarnation still holds the lock: wait, retry
                last = exc
                log.warning("tape lock busy (%s); retry %d", exc, i + 1)
                if self.stop.wait(self._tape_lock_wait_s):
                    break
        raise last or T.TapeError("tape unavailable")

    def build(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in ("registry/games", "health", "alerts", "logs"):
            (self.root / sub).mkdir(parents=True, exist_ok=True)
        self.tape = self._open_tape()
        self.espn = EspnClient(self.cfg, transport=self._espn_transport, tape=self.tape, sleep=self._wait)
        self.kalshi = KalshiPublic(self.cfg, transport=self._kalshi_transport, tape=None, sleep=self._wait)
        base = self._fetchers_override or default_fetchers(self.cfg, self.espn, self.kalshi)

        def guard(fn):
            def wrapped(*a, **k):
                if self.stop.is_set():
                    raise InterruptedError("agent stopping")
                return fn(*a, **k)
            return wrapped

        self.fetchers = Fetchers(guard(base.espn_scoreboard), guard(base.kalshi_events))

        def games():
            return self.store.all_games(center=et_date(self._now()), days=2)

        self.capture = EspnCapture(self.cfg, self.espn, games, tape=self.tape, clock=self._clock,
                                   disk_ok=self._disk_ok)
        if self.cfg.rest_capture_enabled:
            self.rest_tape = self._open_tape(self._rest_tape_factory)
            rest_cfg = replace(self.cfg, kalshi_rest_rps=self.cfg.rest_capture_rps)
            self.rest_client = KalshiPublic(rest_cfg, transport=self._kalshi_transport, tape=self.rest_tape,
                                            sleep=self._wait)
            self.rest = RestCapture(self.cfg, self.rest_client, games_loader=lambda: [g for _, g in games()],
                                    clock=self._clock)
        self.jobs["enabled"] = self._jobs_cmd is not None or importlib.util.find_spec("momento_archive.jobs") is not None

    def _disk_ok(self) -> bool:
        try:
            return disk_status(self.root, self.thresholds).level != "CRITICAL"
        except OSError:
            return True

    # ---------------------------------------------------------------- loops
    def _discovery_loop(self) -> None:
        while not self.stop.is_set():
            t0 = self._clock()
            with self.lock:
                self.discovery["runs"] += 1
                self.discovery["last_attempt"] = t0
            try:
                summary = discover(self.cfg, None, self.fetchers, store=self.store, now=self._now())
                with self.lock:
                    self.discovery["summary"] = _compact_summary(summary)
                    self.discovery["last_error"] = "; ".join(summary["errors"])[:500] or None
                    if summary["errors"]:
                        self.discovery["failures"] += 1
                    if not summary["errors"] or summary.get("registered"):
                        self.discovery["last_ok"] = self._clock()
            except Exception as exc:   # noqa: BLE001 - discovery must never end the agent
                log.error("discovery failed: %s\n%s", exc, traceback.format_exc())
                with self.lock:
                    self.discovery["failures"] += 1
                    self.discovery["last_error"] = f"{type(exc).__name__}: {exc}"[:500]
            if self.capture is not None:
                self.capture.invalidate_registry()      # pick up new/changed games without waiting
            self.stop.wait(self.cfg.discovery_interval_s)

    def _capture_loop(self) -> None:
        assert self.capture is not None
        self.capture.run(self.stop)

    def _rest_loop(self) -> None:
        assert self.rest is not None
        self.rest.run(self.stop)

    def _heartbeat_loop(self) -> None:
        last_rotate = 0.0
        while not self.stop.is_set():
            self.write_heartbeat()
            if self._clock() - last_rotate > 3600:           # launchd never rotates its log files
                last_rotate = self._clock()
                try:
                    from .logrotate import rotate_logs
                    rotate_logs([self.root.parent / "logs", self.root / "logs"])
                except Exception as exc:  # noqa: BLE001 - housekeeping must never end the agent
                    log.warning("log rotation failed: %s", exc)
            self.stop.wait(self.cfg.heartbeat_s)

    def _jobs_loop(self) -> None:
        if not self.jobs["enabled"]:
            log.info("momento_archive.jobs not present; periodic jobs skipped")
            return
        while not self.stop.wait(min(30.0, self.cfg.jobs_interval_s) if self.jobs["spawns"] == 0 else self.cfg.jobs_interval_s):
            self.spawn_jobs()

    def jobs_command(self) -> list[str]:
        if self._jobs_cmd is not None:
            return list(self._jobs_cmd)
        cmd = [sys.executable, "-m", "momento_archive.jobs", "--root", str(self.root)]
        if self.cfg.config_path is not None:
            cmd += ["--config", str(self.cfg.config_path)]
        nice = "/usr/bin/nice"
        return ([nice, "-n", "10"] + cmd) if os.path.exists(nice) else cmd

    def spawn_jobs(self) -> bool:
        """Spawn one jobs run unless the previous one is still running. Returns True if spawned."""
        with self.lock:
            p = self._jobs_proc
            if p is not None and p.poll() is None:
                return False
            if p is not None:
                self.jobs["last_exit"], self.jobs["last_rc"] = self._clock(), p.returncode
        try:
            logf = open(self.root / "logs" / "jobs.log", "ab")
            env = dict(os.environ, MOMENTO_ARCHIVE_ROOT=str(self.root))
            proc = subprocess.Popen(self.jobs_command(), stdout=logf, stderr=subprocess.STDOUT, env=env,
                                    start_new_session=True)
            logf.close()
        except OSError as exc:
            log.error("jobs spawn failed: %s", exc)
            with self.lock:
                self.jobs["last_error"] = f"{type(exc).__name__}: {exc}"[:300]
            return False
        with self.lock:
            self._jobs_proc = proc
            self.jobs["spawns"] += 1
            self.jobs["last_spawn"] = self._clock()
            self.jobs["running"] = True
        return True

    # ---------------------------------------------------------------- health
    def heartbeat(self) -> dict:
        now = self._clock()
        games_registered, unmapped = 0, []
        try:
            for _, g in self.store.all_games(center=et_date(self._now()), days=2):
                games_registered += 1
                if g.get("espn_game_id") is None and g.get("state") not in ("final", "cancelled"):
                    unmapped.append(g["game_key"])
        except Exception:   # noqa: BLE001
            pass
        try:
            ds = disk_status(self.root, self.thresholds)
            disk = {"disk_free_bytes": ds.free_bytes, "disk_level": ds.level, "halt_optional": ds.halt_optional}
        except OSError:
            disk = {"disk_free_bytes": None, "disk_level": None, "halt_optional": None}
        with self.lock:
            disc = dict(self.discovery)
            jobs = dict(self.jobs)
            jobs["running"] = bool(self._jobs_proc and self._jobs_proc.poll() is None)
        age = None if disc["last_ok"] is None else max(0.0, now - disc["last_ok"])
        espn_h = self.capture.health() if self.capture else {}
        return {
            "pid": self.pid, "started_at": self.started_at, "now": now, "version": __version__,
            "root": str(self.root), "season": self.cfg.season, "stopping": self.stop.is_set(),
            "discovery": {**disc, "age_s": age, "interval_s": self.cfg.discovery_interval_s},
            "espn": espn_h,
            "rest": self.rest.health() if self.rest else {"mode": "DISABLED"},
            "http": {"espn": dict(self.espn.fetcher.counters) if self.espn else {},
                     "kalshi": dict(self.kalshi.fetcher.counters) if self.kalshi else {},
                     "kalshi_rest_capture": dict(self.rest_client.fetcher.counters) if self.rest_client else {}},
            "jobs": jobs, "games_registered": games_registered, "unmapped": unmapped[:SUMMARY_LIST_CAP],
            "unreadable_registry_files": dict(self.store.unreadable), **disk,
            "threads": {t.name: t.is_alive() for t in self.threads},
        }

    def write_heartbeat(self) -> None:
        try:
            _atomic_json(self.cfg.health_dir / "agent.json", self.heartbeat())
            self.heartbeats += 1
        except Exception as exc:   # noqa: BLE001
            log.error("heartbeat failed: %s", exc)

    # ---------------------------------------------------------------- lifecycle
    def start(self) -> None:
        self.build()
        self.write_heartbeat()
        loops = [("discovery", self._discovery_loop), ("espn", self._capture_loop),
                 ("heartbeat", self._heartbeat_loop), ("jobs", self._jobs_loop)]
        if self.rest is not None:
            loops.append(("rest", self._rest_loop))
        for name, fn in loops:
            t = threading.Thread(target=fn, name=name)
            t.start()
            self.threads.append(t)

    def shutdown(self, timeout_s: float = 20.0) -> None:
        self.stop.set()
        deadline = time.monotonic() + timeout_s
        for t in self.threads:
            t.join(max(0.1, deadline - time.monotonic()))
            if t.is_alive():
                log.warning("thread %s still running at shutdown (blocked in a request); sealing the tape anyway", t.name)
        p = self._jobs_proc
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()
        for tp in (self.tape, self.rest_tape):
            if tp is None:
                continue
            try:
                tp.flush()
                tp.close()          # SEAL + atomic rename
            except Exception as exc:   # noqa: BLE001
                log.error("tape close failed: %s", exc)
        self.write_heartbeat()


def run_agent(config: ArchiveConfig, stop_event: threading.Event | None = None, *, agent_out: list | None = None,
              **kwargs) -> int:
    """Run until ``stop_event`` is set; returns 0 after a clean shutdown.

    ``kwargs`` are forwarded to ``Agent`` (``transport``, ``fetchers``, ``clock`` ... for tests).
    ``agent_out`` (a list) receives the Agent instance once built, for inspection.
    """
    agent = Agent(config, **kwargs)
    ext = stop_event or threading.Event()
    agent.stop = ext
    agent.start()
    if agent_out is not None:
        agent_out.append(agent)
    try:
        while not ext.is_set():
            ext.wait(0.2)
    finally:
        agent.shutdown()
    return 0


def discover_once(config: ArchiveConfig, *, transport: Transport | None = None, now: datetime | None = None) -> dict:
    """One discovery pass (ESPN scoreboards + Kalshi public events -> registry), no capture, no tape.

    Writes the registry like the agent does; useful as a dry run and for a manual refresh.
    """
    config.root.mkdir(parents=True, exist_ok=True)
    espn = EspnClient(config, transport=transport)
    kalshi = KalshiPublic(config, transport=transport)
    return discover(config, None, default_fetchers(config, espn, kalshi), store=RegistryStore(config.root), now=now)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="momento_archive.agent", description=__doc__.split("\n")[0])
    ap.add_argument("--root", help="archive root (default: $MOMENTO_ARCHIVE_ROOT or ~/MomentoArchive/2026-27)")
    ap.add_argument("--config", help="archive.toml (default: $MOMENTO_ARCHIVE_CONFIG or built-in defaults)")
    ap.add_argument("--discover-once", action="store_true",
                    help="run one discovery pass, print its summary as JSON and exit (no capture)")
    ap.add_argument("--log-level", default="INFO")
    args = ap.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", stream=sys.stderr)
    try:
        cfg = load_config(args.config, root=args.root)
    except FileNotFoundError as exc:      # a launchd KeepAlive crash loop helps nobody: run on defaults, loudly
        log.warning("%s; continuing with built-in defaults", exc)
        cfg = load_config(None, root=args.root)
    if args.discover_once:
        summary = discover_once(cfg)
        print(json.dumps(summary, indent=2, default=str))
        return 0 if summary["ok"] else 1
    stop = threading.Event()

    def _sig(signum, _frame):
        log.info("signal %s: shutting down", signum)
        stop.set()

    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    log.info("momento archive agent starting: root=%s sports=%s", cfg.root, ",".join(cfg.sports))
    return run_agent(cfg, stop)


if __name__ == "__main__":
    sys.exit(main())
