"""REST capture for registered games: public, unsigned, rate-budgeted, tape-recorded.

For every game in its subscribe window this records raw Kalshi REST responses on the ``rest``
tape (``HTTP_RESP`` with request-start / response-receive timestamps):

* ``/markets/{ticker}/orderbook`` snapshots: an independent look at the book that the
  WebSocket-reconstructed book can be reconciled against, and a coarse book record on its own
  when the WebSocket collector is not running;
* ``/markets/{ticker}`` status polls (status, last price, settlement result);
* once per game: event/market/series metadata when the window opens, and a **final sweep**
  (orderbook, market, trades over the whole game window, 1-minute candles) once the game is over.

Budget: one token bucket (``rest_capture_rps``, default 1.5 req/s, below the shared 2 req/s
cap) is shared by every request; the sampling interval stretches automatically on big slates.
Nothing here signs a request, reads a credential or sends an order. It never raises out of its
loop: failures become ``HTTP_RESP`` records with status 0 and are counted.
"""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .config import ArchiveConfig
from .kalshi_public import KalshiPublic, series_of
from .registry import RegistryStore
from .time_common import parse_utc

LIVE_AFTER_START_H = 4.0
STATE_FILE = "rest_capture_state.json"


def _iso(ns_or_s: float) -> str:
    return datetime.fromtimestamp(ns_or_s, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class RestCapture:
    def __init__(self, config: ArchiveConfig, client: KalshiPublic, *,
                 games_loader: Callable[[], list[dict]] | None = None,
                 clock: Callable[[], float] = time.time,
                 state_path: Path | None = None):
        self.cfg = config
        self.client = client
        self._games_loader = games_loader or (lambda: RegistryStore(config.root).all_games())
        self._clock = clock
        self._state_path = state_path or (config.root / "cache" / STATE_FILE)
        self._lock = threading.Lock()
        self._next_due: dict[tuple, float] = {}
        self._done: dict[str, dict] = self._load_state()
        self.counters = {"requests": 0, "ok": 0, "errors": 0, "book": 0, "market": 0,
                         "meta": 0, "sweeps": 0, "loop_exceptions": 0}
        self.last_error: str | None = None
        self.last_ok: float | None = None
        self.mode = "IDLE"

    # ------------------------------------------------------------------ state
    def _load_state(self) -> dict:
        try:
            return json.loads(self._state_path.read_text())
        except (OSError, ValueError):
            return {}

    def _save_state(self) -> None:
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._state_path.with_name(self._state_path.name + f".tmp.{os.getpid()}")
        tmp.write_text(json.dumps(self._done, sort_keys=True))
        os.replace(tmp, self._state_path)

    def _mark(self, game_key: str, flag: str) -> None:
        self._done.setdefault(game_key, {})[flag] = self._clock()
        self._save_state()

    def _is_done(self, game_key: str, flag: str) -> bool:
        return flag in self._done.get(game_key, {})

    # ------------------------------------------------------------------ phases
    def phase(self, g: dict, now: float) -> str | None:
        """pre | live | post | None (outside the subscribe window or cancelled)."""
        if g.get("state") == "cancelled":
            return None
        frm, until = parse_utc(g.get("subscribe_from_utc")), parse_utc(g.get("subscribe_until_utc"))
        start = parse_utc(g.get("scheduled_start_utc"))
        if not (frm and until and start):
            return None
        t = now
        if t < frm.timestamp() or t > until.timestamp():
            return None
        if g.get("state") == "final":
            return "post"
        if t < start.timestamp():
            return "pre"
        if t < start.timestamp() + LIVE_AFTER_START_H * 3600:
            return "live"
        return "post"

    def interval_s(self, phase: str, kind: str, n_markets: int) -> float:
        c = self.cfg
        base = {("pre", "book"): c.rest_book_pre_s, ("live", "book"): c.rest_book_live_s,
                ("post", "book"): c.rest_book_post_s}.get((phase, kind))
        if kind == "market":
            base = c.rest_market_s if phase != "post" else c.rest_book_post_s
        # stretch so the steady-state load stays within ~60% of the budget
        floor = n_markets / max(0.1, 0.6 * c.rest_capture_rps)
        return max(float(base), floor)

    # ------------------------------------------------------------------ one decision step
    def due_items(self, now: float) -> list[tuple]:
        games = [g for g in self._safe_games() if self.phase(g, now)]
        n_markets = sum(len(g.get("tickers", [])) for g in games)
        # priority class first (one-time metadata, then final sweeps, then periodic polls), then
        # the most overdue poll first
        items: list[tuple[tuple[int, float], tuple]] = []
        for g in games:
            key = g["game_key"]
            if not self._is_done(key, "meta_start"):
                items.append(((0, 0.0), ("meta_start", key, None, g)))
            for tk in g.get("tickers", []):
                for kind in ("book", "market"):
                    due = self._next_due.get((key, kind, tk), 0.0)
                    if due <= now:
                        items.append(((2, due), (kind, key, tk, g)))
            if self._is_final(g, now) and not self._is_done(key, "final_sweep"):
                items.append(((1, 0.0), ("final_sweep", key, None, g)))
        items.sort(key=lambda x: x[0])
        self.mode = "ACTIVE" if games else "IDLE"
        return [it for _, it in items]

    def _is_final(self, g: dict, now: float) -> bool:
        until = parse_utc(g.get("subscribe_until_utc"))
        start = parse_utc(g.get("scheduled_start_utc"))
        if g.get("state") == "final":
            return True
        # not final by ESPN yet: sweep when the window is about to close
        return bool(until and now >= until.timestamp() - 600) or bool(
            start and now >= start.timestamp() + 6 * 3600)

    def _safe_games(self) -> list[dict]:
        try:
            return list(self._games_loader())
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"registry: {exc!r}"
            return []

    # ------------------------------------------------------------------ execution
    def step(self, now: float | None = None, *, max_requests: int = 4) -> dict:
        """Run up to ``max_requests`` due requests. Never raises."""
        now = self._clock() if now is None else now
        executed: list[str] = []
        try:
            games = [g for g in self._safe_games() if self.phase(g, now)]
            n_markets = sum(len(g.get("tickers", [])) for g in games)
            for kind, key, tk, g in self.due_items(now)[:max_requests]:
                ph = self.phase(g, now) or "post"
                if kind == "meta_start":
                    ok = self._meta(g)
                    if ok:
                        self._mark(key, "meta_start")
                elif kind == "final_sweep":
                    ok = self._final_sweep(g, now)
                    if ok:
                        self._mark(key, "final_sweep")
                elif kind == "book":
                    ok = self._get(lambda: self.client.orderbook(tk, depth=0), "book")
                    self._next_due[(key, "book", tk)] = now + self.interval_s(ph, "book", n_markets)
                else:
                    ok = self._get(lambda: self.client.market(tk), "market")
                    self._next_due[(key, "market", tk)] = now + self.interval_s(ph, "market", n_markets)
                executed.append(f"{kind}:{tk or key}:{'ok' if ok else 'err'}")
        except Exception as exc:  # noqa: BLE001 - the loop must survive anything
            self.counters["loop_exceptions"] += 1
            self.last_error = f"step: {exc!r}"
        return {"mode": self.mode, "executed": executed}

    def _get(self, call: Callable[[], dict], kind: str) -> bool:
        self.counters["requests"] += 1
        try:
            call()
        except Exception as exc:  # noqa: BLE001
            # the client already recorded the failed attempt on the tape (status 0 / HTTP status)
            self.counters["errors"] += 1
            self.last_error = f"{kind}: {exc!r}"[:300]
            return False
        self.counters["ok"] += 1
        self.counters[kind] = self.counters.get(kind, 0) + 1
        self.last_ok = self._clock()
        return True

    def _meta(self, g: dict) -> bool:
        ok = True
        ok &= self._get(lambda: self.client.event(g["kalshi_event"]), "meta")
        for tk in g.get("tickers", []):
            ok &= self._get(lambda tk=tk: self.client.market(tk), "meta")
        if not self._is_done("__series__", f"series_{self._day()}"):
            if self._get(lambda: self.client.series(g.get("kalshi_series") or series_of(g["tickers"][0])), "meta"):
                self._mark("__series__", f"series_{self._day()}")
        return ok

    def _day(self) -> str:
        return datetime.fromtimestamp(self._clock(), timezone.utc).strftime("%Y-%m-%d")

    def _final_sweep(self, g: dict, now: float) -> bool:
        """Final orderbook + market + all trades + 1m candles for the game window."""
        start = parse_utc(g.get("scheduled_start_utc"))
        start_ts = int(start.timestamp()) - 2 * 3600 if start else int(now) - 12 * 3600
        end_ts = int(now)
        ok = True
        for tk in g.get("tickers", []):
            ok &= self._get(lambda tk=tk: self.client.orderbook(tk, depth=0), "book")
            ok &= self._get(lambda tk=tk: self.client.market(tk), "market")
            self.counters["requests"] += 2
            try:
                tr = self.client.fetch_trades_for_market(tk, start_ts, end_ts)
                ca = self.client.fetch_candles_for_market(tk, start_ts, end_ts, period=1)
                ok &= bool(tr.complete and ca.complete)
                if not (tr.complete and ca.complete):
                    self.last_error = f"sweep incomplete {tk}: {(tr.errors + ca.errors)[:2]}"
            except Exception as exc:  # noqa: BLE001
                self.counters["errors"] += 1
                self.last_error = f"sweep {tk}: {exc!r}"[:300]
                ok = False
        self.counters["sweeps"] += 1
        return ok

    # ------------------------------------------------------------------ loop / health
    def run(self, stop_event: threading.Event, *, idle_s: float = 5.0) -> None:
        while not stop_event.is_set():
            res = self.step()
            if not res["executed"]:
                stop_event.wait(idle_s if self.mode == "IDLE" else 1.0)

    def health(self) -> dict:
        return {"mode": self.mode, "counters": dict(self.counters), "last_error": self.last_error,
                "last_ok": self.last_ok, "games_done": {k: sorted(v) for k, v in self._done.items()
                                                       if not k.startswith("__")}}
