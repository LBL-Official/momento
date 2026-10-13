"""Connectivity + sleep watchdog for the runner.

The runner ticks about once a second. tick(now) returns one of:
    "ok"            online, nothing special
    "went_offline"  the probe just failed (log once, stop polling)
    "offline"       still offline (re-probed every recheck_s, nothing polled)
    "back_online"   the probe succeeds again after an outage -> catch up
    "resumed"       the loop clock jumped (Mac slept / process stopped) and the network is up -> catch up
The probe runs only when something is suspicious: a source hit a network error (suspect()), the clock jumped, or
we are offline. A healthy loop never probes.
"""
from __future__ import annotations

import socket
from typing import Callable

PROBE_HOSTS = (("site.api.espn.com", 443), ("public.api.bsky.app", 443), ("1.1.1.1", 443))


def probe(hosts=PROBE_HOSTS, timeout: float = 3.0) -> bool:
    """True when any probe host accepts a TCP connection (DNS included for the named ones)."""
    for h, port in hosts:
        try:
            with socket.create_connection((h, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def is_network_error(e: BaseException) -> bool:
    """A failure that means 'no network' rather than 'that server said no' (HTTP errors are the latter)."""
    import urllib.error
    if isinstance(e, urllib.error.HTTPError):
        return False
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, socket.gaierror, socket.timeout, OSError))


class Connectivity:
    def __init__(self, check: Callable[[], bool] = probe, recheck_s: float = 15.0, sleep_gap_s: float = 20.0):
        self.check = check
        self.recheck_s = recheck_s
        self.sleep_gap_s = sleep_gap_s
        self.online = True
        self.offline_since: float | None = None
        self.last_outage_s: float | None = None
        self.next_check = 0.0
        self.last_tick: float | None = None
        self._suspect = False
        self._resumed = False
        self.last_gap_s: float | None = None

    def suspect(self) -> None:
        self._suspect = True

    def tick(self, now: float) -> str:
        if self.last_tick is not None and now - self.last_tick > self.sleep_gap_s:
            self._resumed = True
            self.last_gap_s = now - self.last_tick
        self.last_tick = now
        if not self.online:
            if now < self.next_check:
                return "offline"
            if self.check():
                self.online = True
                self.last_outage_s = now - (self.offline_since or now)
                self.offline_since = None
                self._suspect = self._resumed = False
                return "back_online"
            self.next_check = now + self.recheck_s
            return "offline"
        if self._suspect or self._resumed:
            resumed = self._resumed
            self._suspect = self._resumed = False
            if self.check():
                return "resumed" if resumed else "ok"
            self.online = False
            self.offline_since = now
            self.next_check = now + self.recheck_s
            return "went_offline"
        return "ok"
