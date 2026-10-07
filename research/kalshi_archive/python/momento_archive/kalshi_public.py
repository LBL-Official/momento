"""Unsigned Kalshi PUBLIC market-data REST client (research / data retention only).

* Only public, unauthenticated endpoints: ``/events``, ``/markets`` (+ orderbook, trades,
  candlesticks), ``/series``, ``/historical/*``, ``/exchange``. Anything under ``/portfolio``
  (or any other prefix) is refused before a request is built. No signing code exists here, no
  credentials are read, nothing is ever submitted.
* ``<= kalshi_rest_rps`` (default 2/s, token bucket), retry/backoff on transport errors, 429
  and 5xx honouring ``Retry-After``, per-request timeout, honest User-Agent.
* Every call can be recorded as an ``HTTP_RESP`` tape record (stream ``rest``) with request
  start / response receive timestamps. The agent leaves recording off for discovery (the Rust
  collector records its own market metadata) and enables it for backfill fetches.

Paths mirror ``crates/kalshi/src/public_data.rs``; the live/historical split and 4900-bar
window mirror ``crates/research-data/src/warehouse/ingest.rs``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator
from urllib.parse import urlencode

from .config import ArchiveConfig
from .http_common import HttpFetcher, HttpResult, SharedTape, Transport
from .time_common import parse_utc

ALLOWED_PREFIXES = ("/events", "/markets", "/series", "/historical", "/exchange")
MAX_CANDLES_PER_REQUEST = 4900          # the API rejects > 5000 bars
TRADES_PAGE = 1000


class KalshiHttpError(Exception):
    def __init__(self, status: int, error: str | None, url: str, body: bytes = b""):
        super().__init__(f"Kalshi public HTTP {status} {error or ''} {url} {body[:160]!r}".strip())
        self.status, self.error, self.url, self.body = status, error, url, body


@dataclass
class MarketFetch:
    """Result of a per-market candle/trade fetch."""
    rows: list[dict] = field(default_factory=list)
    endpoint: str = "live"                  # live | historical | mixed
    n_requests: int = 0
    errors: list[str] = field(default_factory=list)
    complete: bool = True
    cutoff_ts: int | None = None


def series_of(ticker: str) -> str:
    """``KXNBAGAME-26OCT03MIATOR-MIA`` -> ``KXNBAGAME``."""
    return ticker.split("-", 1)[0]


def cutoff_unix(cutoff: dict | None, key: str = "market_settled_ts") -> int | None:
    """Parse a ``/historical/cutoff`` field (RFC 3339 string or number) to Unix seconds."""
    if not isinstance(cutoff, dict):
        return None
    v = cutoff.get(key)
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    dt = parse_utc(v) if isinstance(v, str) else None
    return int(dt.timestamp()) if dt else None


class KalshiPublic:
    def __init__(self, config: ArchiveConfig | None = None, *, transport: Transport | None = None,
                 tape: SharedTape | None = None, rps: float | None = None,
                 sleep: Callable[[float], None] = time.sleep, mono: Callable[[], float] = time.monotonic,
                 base_url: str | None = None):
        cfg = config or ArchiveConfig()
        self.config = cfg
        self.base = (base_url or cfg.kalshi_base_url).rstrip("/")
        self.fetcher = HttpFetcher(
            source="kalshi_rest", user_agent=cfg.user_agent, transport=transport,
            rps=rps if rps is not None else cfg.kalshi_rest_rps, burst=1.0, timeout_s=cfg.http_timeout_s,
            max_attempts=cfg.http_max_attempts, backoff_base_s=cfg.http_backoff_base_s,
            backoff_cap_s=cfg.http_backoff_cap_s, sleep=sleep, mono=mono, tape=tape)
        self._cutoff: dict | None = None

    # ---------------------------------------------------------------- core
    def url(self, path: str, params: dict | None = None) -> str:
        if not path.startswith("/") or not path.startswith(ALLOWED_PREFIXES):
            raise ValueError(f"refusing non-public path {path!r}")
        if "portfolio" in path:
            raise ValueError("refusing authenticated /portfolio path")
        q = {k: v for k, v in (params or {}).items() if v is not None}
        return f"{self.base}{path}" + (f"?{urlencode(q)}" if q else "")

    def request(self, path: str, params: dict | None = None, *, record: bool = True,
                max_attempts: int | None = None) -> HttpResult:
        return self.fetcher.get(self.url(path, params), record=record, max_attempts=max_attempts)

    def get_json(self, path: str, params: dict | None = None, **kw) -> dict:
        res = self.request(path, params, **kw)
        if not res.ok:
            raise KalshiHttpError(res.status, res.error, res.url, res.body)
        obj = res.json()
        if not isinstance(obj, dict):
            raise KalshiHttpError(res.status, "NON_OBJECT_JSON", res.url, res.body)
        return obj

    # ---------------------------------------------------------------- events / markets / series
    def events(self, series: str | None = None, *, status: str | None = None, nested: bool = True,
               limit: int = 200, cursor: str | None = None, **extra) -> dict:
        return self.get_json("/events", {"series_ticker": series, "status": status,
                                         "with_nested_markets": "true" if nested else None,
                                         "limit": limit, "cursor": cursor or None, **extra})

    def iter_events(self, series: str, status: str, *, nested: bool = True, limit: int = 200,
                    max_pages: int = 10) -> Iterator[list[dict]]:
        """Yield pages of events (newest first for settled). Stops at ``max_pages``."""
        cursor = None
        for _ in range(max_pages):
            page = self.events(series, status=status, nested=nested, limit=limit, cursor=cursor)
            yield page.get("events") or []
            cursor = page.get("cursor") or None
            if not cursor:
                return

    def open_events(self, series: str, *, nested: bool = True, max_pages: int = 10) -> list[dict]:
        return [e for page in self.iter_events(series, "open", nested=nested, max_pages=max_pages) for e in page]

    def event(self, event_ticker: str, *, nested: bool = True) -> dict:
        return self.get_json(f"/events/{event_ticker}", {"with_nested_markets": "true" if nested else None})

    def markets(self, **params) -> dict:
        return self.get_json("/markets", params)

    def series(self, series_ticker: str) -> dict:
        return self.get_json(f"/series/{series_ticker}")

    def market(self, ticker: str) -> dict:
        return self.get_json(f"/markets/{ticker}")

    def orderbook(self, ticker: str, depth: int | None = None) -> dict:
        return self.get_json(f"/markets/{ticker}/orderbook", {"depth": depth})

    def exchange_status(self) -> dict:
        return self.get_json("/exchange/status")

    # ---------------------------------------------------------------- trades / candles
    def trades(self, ticker: str, *, min_ts: int | None = None, max_ts: int | None = None,
               cursor: str | None = None, limit: int = TRADES_PAGE, historical: bool = False) -> dict:
        path = "/historical/trades" if historical else "/markets/trades"
        return self.get_json(path, {"ticker": ticker, "min_ts": min_ts, "max_ts": max_ts, "limit": limit,
                                    "cursor": cursor or None})

    def iter_trades(self, ticker: str, min_ts: int | None, max_ts: int | None, *, historical: bool = False,
                    max_pages: int = 5000) -> Iterator[list[dict]]:
        cursor = None
        for _ in range(max_pages):
            page = self.trades(ticker, min_ts=min_ts, max_ts=max_ts, cursor=cursor, historical=historical)
            yield page.get("trades") or []
            cursor = page.get("cursor") or None
            if not cursor:
                return
        raise KalshiHttpError(0, f"trades pagination exceeded {max_pages} pages", ticker)

    def candlesticks(self, series_ticker: str, ticker: str, start_ts: int, end_ts: int, period: int = 1, *,
                     historical: bool = False) -> dict:
        params = {"start_ts": start_ts, "end_ts": end_ts, "period_interval": period}
        if historical:
            return self.get_json(f"/historical/markets/{ticker}/candlesticks", params)
        return self.get_json(f"/series/{series_ticker}/markets/{ticker}/candlesticks", params)

    def historical_cutoff(self, *, refresh: bool = False) -> dict:
        if self._cutoff is None or refresh:
            self._cutoff = self.get_json("/historical/cutoff")
        return self._cutoff

    # ---------------------------------------------------------------- live vs historical fetch
    def _cutoff_or_none(self, errors: list[str]) -> dict | None:
        try:
            return self.historical_cutoff()
        except (KalshiHttpError, ValueError) as exc:
            errors.append(f"cutoff: {exc}")
            return None

    def fetch_candles_for_market(self, ticker: str, start_ts: int, end_ts: int, *, period: int = 1,
                                 series: str | None = None, settled_ts: int | None = None) -> MarketFetch:
        """1-minute (``period``) candles for ``[start_ts, end_ts]``.

        Live vs historical is decided like ingest.rs: historical when
        ``(settled_ts or end_ts) < cutoff.market_settled_ts``. Windows are split into
        <= 4900 bars; duplicate bars at window boundaries (inclusive ends) are dropped by
        ``end_period_ts``.
        """
        out = MarketFetch()
        if end_ts <= start_ts:
            return out
        cutoff = self._cutoff_or_none(out.errors)
        out.cutoff_ts = cutoff_unix(cutoff)
        historical = out.cutoff_ts is not None and (settled_ts if settled_ts is not None else end_ts) < out.cutoff_ts
        out.endpoint = "historical" if historical else "live"
        series = series or series_of(ticker)
        step = max(1, period) * 60 * MAX_CANDLES_PER_REQUEST
        seen: dict[int, dict] = {}
        a = start_ts
        while a < end_ts:
            b = min(end_ts, a + step)
            try:
                body = self.candlesticks(series, ticker, a, b, period, historical=historical)
                out.n_requests += 1
                for c in body.get("candlesticks") or []:
                    seen.setdefault(c.get("end_period_ts"), c)
            except (KalshiHttpError, ValueError) as exc:
                out.n_requests += 1
                out.errors.append(f"candles [{a},{b}]: {exc}")
                out.complete = False
            a = b if b > a else end_ts
        out.rows = [seen[k] for k in sorted(k for k in seen if k is not None)]
        return out

    def fetch_trades_for_market(self, ticker: str, start_ts: int, end_ts: int, *,
                                settled_ts: int | None = None) -> MarketFetch:
        """All trades for ``[start_ts, end_ts]``, deduped by ``trade_id``, oldest first.

        Trades created before ``cutoff.trades_created_ts`` are served by ``/historical/trades``,
        later ones by ``/markets/trades``; a window straddling the cutoff queries both. When the
        cutoff is unavailable the decision falls back to ``market_settled_ts`` as in ingest.rs.
        """
        out = MarketFetch()
        cutoff = self._cutoff_or_none(out.errors)
        c_trades = cutoff_unix(cutoff, "trades_created_ts")
        c_settled = cutoff_unix(cutoff, "market_settled_ts")
        out.cutoff_ts = c_trades if c_trades is not None else c_settled
        segments: list[tuple[int, int, bool]]
        if c_trades is None:
            hist = c_settled is not None and (settled_ts if settled_ts is not None else end_ts) < c_settled
            segments = [(start_ts, end_ts, hist)]
        elif end_ts < c_trades:
            segments = [(start_ts, end_ts, True)]
        elif start_ts >= c_trades:
            segments = [(start_ts, end_ts, False)]
        else:
            segments = [(start_ts, c_trades, True), (c_trades, end_ts, False)]
        kinds = {h for _, _, h in segments}
        out.endpoint = "mixed" if len(kinds) > 1 else ("historical" if True in kinds else "live")
        seen: dict[str, dict] = {}
        for a, b, hist in segments:
            try:
                for page in self.iter_trades(ticker, a, b, historical=hist):
                    out.n_requests += 1
                    for t in page:
                        seen.setdefault(t.get("trade_id") or f"{t.get('created_time')}|{len(seen)}", t)
            except (KalshiHttpError, ValueError) as exc:
                out.errors.append(f"trades [{a},{b}] hist={hist}: {exc}")
                out.complete = False
        out.rows = sorted(seen.values(), key=lambda t: (t.get("created_time") or "", t.get("trade_id") or ""))
        return out


def dedupe_key_events(events: list[dict]) -> list[dict]:
    seen: dict[str, dict] = {}
    for e in events:
        seen.setdefault(e.get("event_ticker"), e)
    return list(seen.values())
