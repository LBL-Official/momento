"""Unsigned public Kalshi REST (discovery + market metadata). Rate-limited to <= 2 req/s because
the public cap is shared with the other research collectors on the same egress. No account or
order endpoints exist here (see safety.py)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Optional

USER_AGENT = "momento-nba-rv-theory/0.1 (research; shadow-only)"


class KalshiPublic:
    def __init__(self, base_url: str, min_interval_s: float = 0.6, timeout_s: float = 20.0) -> None:
        self.base = base_url.rstrip("/")
        self.min_interval_s = min_interval_s
        self.timeout_s = timeout_s
        self._last = 0.0
        self.calls = 0
        self.errors = 0

    def _get(self, path: str) -> dict:
        wait = self.min_interval_s - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(self.base + path, headers={"user-agent": USER_AGENT, "accept": "application/json"})
        self._last = time.monotonic()
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
            self.errors += 1
            raise

    def open_events(self, series: str, limit: int = 200) -> list[dict]:
        out = []
        cursor = None
        for _ in range(10):
            path = f"/events?series_ticker={series}&status=open&limit={limit}&with_nested_markets=true"
            if cursor:
                path += f"&cursor={cursor}"
            data = self._get(path)
            out.extend(data.get("events") or [])
            cursor = data.get("cursor")
            if not cursor:
                break
        return out

    def event(self, event_ticker: str) -> dict:
        return self._get(f"/events/{event_ticker}?with_nested_markets=true")

    def market(self, ticker: str) -> dict:
        return (self._get(f"/markets/{ticker}") or {}).get("market") or {}

    def orderbook(self, ticker: str, depth: int = 10) -> dict:
        return self._get(f"/markets/{ticker}/orderbook?depth={depth}")
