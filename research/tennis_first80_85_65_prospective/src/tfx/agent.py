"""The tennis agent: discovery + live-state polling + heartbeat, one cooperative loop (no threads, nothing to race).

Runs beside the Rust ``momento-tape`` collector (which owns the WebSocket, the book / trade tape, sequence-gap detection,
resnapshot, reconnect and backoff). This agent owns the registry (what to subscribe) and the live-state tape (the in-play
gate). Both write append-only, crash-safe hash-chained tapes through the vendored ``TapeWriter``.

Failure policy: every pass is wrapped; an exception is counted, logged to ``alerts/alerts.jsonl`` and the loop continues
(a transient REST failure must never stop collection). A clean stop is SIGTERM / SIGINT or ``<root>/health/TENNIS_AGENT_STOP``.
``health/tennis_agent.json`` is rewritten atomically every ``HEARTBEAT_S`` and is what the coverage monitor reads.
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path

import tfx  # noqa: F401
import momento_archive.tape as T
from momento_archive.http_common import SharedTape

from . import config as C
from .discovery import TennisDiscovery, _append_jsonl, _atomic_write, fmt_utc
from .kalshi_pub import PublicClient
from .livestate import BookSnapshotter, LivePoller

HEARTBEAT_S = 5.0


class Agent:
    def __init__(self, root: str | Path, *, client: PublicClient | None = None, tape: SharedTape | None = None,
                 now_ns_fn=time.time_ns, sleep=time.sleep):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.now_ns = now_ns_fn
        self._sleep = sleep
        if tape is None:
            tape = SharedTape(T.TapeWriter(self.root, T.STREAM_REST))
        self.tape = tape
        self.client = client or PublicClient(tape=tape)
        self.disc = TennisDiscovery(self.root, self.client, now_ns_fn)
        self.poller = LivePoller(self.client, self.disc, now_ns_fn)
        self.snapshotter = BookSnapshotter(self.client, self.disc, self.poller, now_ns_fn)
        self.stop = False
        self.started_ns = now_ns_fn()
        self.last_discovery_ns = 0
        self.last_poll_ns = 0
        self.last_hb_ns = 0
        self.last_discovery: dict = {}
        self.n_exceptions = 0
        self.health_dir = self.root / "health"

    # ------------------------------------------------------------------ alerts / health
    def _alert(self, kind: str, detail: str) -> None:
        _append_jsonl(self.root / "alerts" / "alerts.jsonl", {"at": fmt_utc(self.now_ns()), "kind": kind, "detail": detail[:500]})

    def heartbeat(self, force: bool = False) -> None:
        now = self.now_ns()
        if not force and now - self.last_hb_ns < HEARTBEAT_S * C.NS_PER_S:
            return
        self.last_hb_ns = now
        active = self.disc.active(now)
        doc = {
            "pid": os.getpid(), "started_at": self.started_ns / 1e9, "now": now / 1e9,
            "tracked": len(self.disc.tracked), "active": len(active),
            "active_without_milestone": sum(1 for t in active if not t.spec.milestone_id),
            "last_discovery_age_s": (now - self.last_discovery_ns) / 1e9 if self.last_discovery_ns else None,
            "last_poll_ok_age_s": ((now - self.poller.last_ok_ns) / 1e9) if self.poller.last_ok_ns else None,
            "last_discovery": self.last_discovery, "poller": self.poller.counters, "snapshots": self.snapshotter.counters, "last_poll_error": self.poller.last_error,
            "fetcher": self.client.fetcher.counters, "exceptions": self.n_exceptions, "errors": self.disc.errors,
            "phase_counts": _count(self.poller.last_phase.values()),
        }
        _atomic_write(self.health_dir / "tennis_agent.json", json.dumps(doc, sort_keys=True, default=str).encode())

    # ------------------------------------------------------------------ loop
    def step(self) -> None:
        now = self.now_ns()
        if now - self.last_discovery_ns >= C.DISCOVERY_INTERVAL_S * C.NS_PER_S:
            try:
                self.last_discovery = self.disc.run_once()
            except Exception as exc:                       # noqa: BLE001 - never stop collecting on one bad pass
                self.n_exceptions += 1
                self._alert("DISCOVERY_EXCEPTION", repr(exc))
            self.last_discovery_ns = now
        if now - self.last_poll_ns >= C.LIVE_POLL_S * C.NS_PER_S:
            try:
                self.poller.run_cycle()
            except Exception as exc:                       # noqa: BLE001
                self.n_exceptions += 1
                self._alert("POLL_EXCEPTION", repr(exc))
            self.last_poll_ns = self.now_ns()
        try:
            self.snapshotter.run_step()
        except Exception as exc:                           # noqa: BLE001
            self.n_exceptions += 1
            self._alert("SNAPSHOT_EXCEPTION", repr(exc))
        age = (now - self.poller.last_ok_ns) / 1e9 if self.poller.last_ok_ns else None
        if age is not None and age > 120 and self.disc.active(now):
            self._alert("LIVE_STATE_STALE", f"no successful live_data poll for {age:.0f}s")
        try:
            self.tape.tick()
        except Exception as exc:                           # noqa: BLE001
            self.n_exceptions += 1
            self._alert("TAPE_TICK_EXCEPTION", repr(exc))
        self.heartbeat()

    def run(self) -> int:
        def _sig(_n, _f):
            self.stop = True
        signal.signal(signal.SIGTERM, _sig)
        signal.signal(signal.SIGINT, _sig)
        stop_file = self.health_dir / "TENNIS_AGENT_STOP"
        self.heartbeat(force=True)
        while not self.stop:
            if stop_file.exists():
                try:
                    stop_file.unlink()
                except OSError:
                    pass
                break
            self.step()
            self._sleep(1.0)
        self.heartbeat(force=True)
        try:
            self.tape.flush()
            self.tape.close()
        except Exception:                                  # noqa: BLE001
            pass
        return 0


def _count(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Tennis FIRST80 study agent (discovery + live-state poller). Read-only, no orders.")
    ap.add_argument("--root", default=os.environ.get("MOMENTO_TENNIS_ROOT", str(Path.home() / "MomentoArchive" / "tennis-2026-27")))
    args = ap.parse_args(argv)
    return Agent(args.root).run()


if __name__ == "__main__":
    sys.exit(main())
