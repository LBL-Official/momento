"""Live-state poller: ``/live_data/batch`` for every active match, every ``LIVE_POLL_S``, recorded verbatim on the tape.

Each response lands in the ``rest`` stream as an ``HTTP_RESP`` record carrying the request-start and response-receive
wall clocks (the record's own timestamp is the RECEIVE time, so a stalled request can never masquerade as fresh).
The engine's in-play gate (``phase.py``) reads exactly these records; the poller itself only decides which matches to ask
about and feeds the phase back to discovery (to end a finished match's subscription window).
"""
from __future__ import annotations

from . import config as C
from . import phase as PH
from .discovery import TennisDiscovery
from .kalshi_pub import PublicClient


class LivePoller:
    def __init__(self, client: PublicClient, discovery: TennisDiscovery, now_ns_fn):
        self.client = client
        self.disc = discovery
        self.now_ns = now_ns_fn
        self.counters = {"cycles": 0, "requests": 0, "ok": 0, "errors": 0, "matches_polled": 0, "unparsed": 0}
        self.last_ok_ns: int | None = None
        self.last_error: str | None = None
        self.last_phase: dict[str, str] = {}
        self._m2e: dict[str, str] = {}

    def due(self, now: int) -> list[str]:
        ids = []
        self._m2e = {}
        for tr in self.disc.active(now):
            mid = tr.spec.milestone_id
            if not mid:
                continue
            self._m2e[mid] = tr.spec.event_ticker
            if tr.state == "final" and tr.finished_at_ns is not None and now - tr.finished_at_ns > 120 * C.NS_PER_S:
                continue                      # a few polls after FINISHED are enough; the market lifecycle follows on the WS
            ids.append(mid)
        return sorted(ids)

    def run_cycle(self) -> dict:
        now = self.now_ns()
        ids = self.due(now)
        self.counters["cycles"] += 1
        out = {"ids": len(ids), "ok": 0, "errors": 0}
        for i in range(0, len(ids), C.LIVE_BATCH_SIZE):
            chunk = ids[i:i + C.LIVE_BATCH_SIZE]
            self.counters["requests"] += 1
            res = self.client.live_data_batch(chunk)
            if not res.ok:
                self.counters["errors"] += 1
                out["errors"] += 1
                self.last_error = f"HTTP {res.status} {res.error}"
                continue
            self.counters["ok"] += 1
            out["ok"] += 1
            self.last_ok_ns = self.now_ns()
            items = PH.parse_live_data_body(res.body)
            if len(items) != len(chunk):
                self.counters["unparsed"] += abs(len(chunk) - len(items))
            for it in items:
                d = it["details"]
                st = PH.state_of(str(d.get("status") or ""), str(d.get("widget_status") or ""))
                et = self._m2e.get(it["milestone_id"])
                if et:
                    self.last_phase[et] = st
                    self.disc.mark_phase(et, st, self.last_ok_ns)
            self.counters["matches_polled"] += len(items)
        return out


class BookSnapshotter:
    """Periodic REST ``/markets/{ticker}/orderbook`` for every ticker of every active match, recorded verbatim on the tape.

    The collector snapshots a market only when it (re)subscribes or recovers; a long subscription is deltas only. These
    independent full snapshots are recovery points and the reconciliation reference (``match_engine._eval_checks``): they never
    feed a fill. Cadence per ticker: ``REST_SNAPSHOT_LIVE_S`` while the live feed says LIVE / INTERRUPT, else
    ``REST_SNAPSHOT_PRE_S``; first requests are staggered by a stable hash so load never bursts; at most
    ``REST_SNAPSHOT_MAX_PER_STEP`` requests per agent step."""

    def __init__(self, client: PublicClient, discovery: TennisDiscovery, poller: LivePoller, now_ns_fn):
        self.client = client
        self.disc = discovery
        self.poller = poller
        self.now_ns = now_ns_fn
        self.next_due: dict[str, int] = {}
        self.counters = {"requests": 0, "ok": 0, "errors": 0}

    @staticmethod
    def _stagger(ticker: str, period_s: float) -> float:
        import zlib
        return (zlib.crc32(ticker.encode()) % 10_000) / 10_000.0 * period_s

    def interval_s(self, event_ticker: str) -> float:
        return C.REST_SNAPSHOT_LIVE_S if self.poller.last_phase.get(event_ticker) in (PH.LIVE, PH.INTERRUPT) else C.REST_SNAPSHOT_PRE_S

    def due(self, now: int) -> list[str]:
        out = []
        for tr in self.disc.active(now):
            if tr.state == "final" and tr.finished_at_ns is not None and now - tr.finished_at_ns > 120 * C.NS_PER_S:
                continue
            period = self.interval_s(tr.spec.event_ticker)
            for tk in tr.spec.tickers:
                due = self.next_due.get(tk)
                if due is None:
                    due = now + int(self._stagger(tk, period) * C.NS_PER_S)
                    self.next_due[tk] = due
                if now >= due:
                    out.append((due, tk, period))
        out.sort()
        return out

    def run_step(self) -> dict:
        now = self.now_ns()
        done = 0
        for due, tk, period in self.due(now)[:C.REST_SNAPSHOT_MAX_PER_STEP]:
            self.counters["requests"] += 1
            res = self.client.get(f"/markets/{tk}/orderbook", record=True)
            self.counters["ok" if res.ok else "errors"] += 1
            self.next_due[tk] = self.now_ns() + int(period * C.NS_PER_S)
            done += 1
        return {"requested": done}
