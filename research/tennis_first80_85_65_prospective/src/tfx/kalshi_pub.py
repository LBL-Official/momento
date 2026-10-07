"""Unsigned Kalshi PUBLIC market-data client for the tennis study (read-only).

Wraps the vendored ``HttpFetcher`` (token-bucket rate limit, retry/backoff honouring Retry-After, honest identifying
User-Agent, request-start / response-receive timestamps recorded on the tape). Only GET, only public data prefixes;
anything under ``/portfolio`` (or any prefix not listed) is refused BEFORE a request is built. No signing code, no
credentials, nothing is ever submitted. The vendored ``kalshi_public.KalshiPublic`` is not used because its allowlist
lacks ``/milestones`` and ``/live_data`` and vendored files are kept byte-identical to their source.
"""
from __future__ import annotations

import urllib.error
import urllib.request
from urllib.parse import urlencode

import tfx  # noqa: F401
from momento_archive.config import USER_AGENT
from momento_archive.http_common import HttpFetcher, HttpResult, SharedTape

ALLOWED_PREFIXES = ("/events", "/markets", "/series", "/milestones", "/live_data", "/exchange")
BASE_URL = "https://external-api.kalshi.com/trade-api/v2"


def urllib_transport():
    """Stdlib GET transport ``(url, headers, timeout) -> (status, headers, body)``: no third-party dependency, so the agent
    runs on a bare interpreter under launchd. HTTP error statuses are RETURNED (the fetcher decides about retries);
    only genuine transport failures raise."""
    def call(url: str, headers: dict, timeout_s: float):
        req = urllib.request.Request(url, headers=headers, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers or {}), exc.read() or b""
    return call


class PublicHttpError(Exception):
    def __init__(self, status: int, url: str, error: str | None = None):
        super().__init__(f"Kalshi public HTTP {status} {error or ''} {url}".strip())
        self.status, self.url, self.error = status, url, error


class PublicClient:
    def __init__(self, *, tape: SharedTape | None = None, rps: float = 1.8, base_url: str = BASE_URL,
                 transport=None, sleep=None, mono=None, timeout_s: float = 20.0):
        transport = transport or urllib_transport()
        kw = {}
        if sleep is not None:
            kw["sleep"] = sleep
        if mono is not None:
            kw["mono"] = mono
        self.fetcher = HttpFetcher(source="kalshi_rest", user_agent=USER_AGENT, transport=transport, rps=rps, burst=2.0,
                                   timeout_s=timeout_s, max_attempts=4, tape=tape, **kw)
        self.base = base_url.rstrip("/")

    # ---------------------------------------------------------------- core
    def url(self, path: str, params: dict | None = None) -> str:
        if not path.startswith("/") or not path.startswith(ALLOWED_PREFIXES):
            raise ValueError(f"refusing non-public path {path!r}")
        if "portfolio" in path:
            raise ValueError("refusing authenticated /portfolio path")
        q = {k: v for k, v in (params or {}).items() if v is not None}
        qs = urlencode(q, doseq=True)
        return f"{self.base}{path}" + (f"?{qs}" if qs else "")

    def get(self, path: str, params: dict | None = None, *, record: bool = False) -> HttpResult:
        return self.fetcher.get(self.url(path, params), record=record)

    def get_json(self, path: str, params: dict | None = None, *, record: bool = False) -> dict:
        res = self.get(path, params, record=record)
        if not res.ok:
            raise PublicHttpError(res.status, res.url, res.error)
        obj = res.json()
        if not isinstance(obj, dict):
            raise PublicHttpError(res.status, res.url, "NON_OBJECT_JSON")
        return obj

    # ---------------------------------------------------------------- events / series / milestones
    def open_events(self, series: str, *, max_pages: int = 12) -> list[dict]:
        out: list[dict] = []
        cursor = None
        for _ in range(max_pages):
            page = self.get_json("/events", {"series_ticker": series, "status": "open", "limit": 200,
                                             "with_nested_markets": "true", "cursor": cursor or None})
            out.extend(page.get("events") or [])
            cursor = page.get("cursor") or None
            if not cursor:
                break
        return out

    def settled_events(self, series: str, *, max_pages: int = 4) -> list[dict]:
        out: list[dict] = []
        cursor = None
        for _ in range(max_pages):
            page = self.get_json("/events", {"series_ticker": series, "status": "settled", "limit": 200,
                                             "with_nested_markets": "true", "cursor": cursor or None})
            out.extend(page.get("events") or [])
            cursor = page.get("cursor") or None
            if not cursor:
                break
        return out

    def series(self, ticker: str) -> dict:
        return (self.get_json(f"/series/{ticker}", record=True) or {}).get("series") or {}

    def milestone_for_event(self, event_ticker: str) -> dict | None:
        d = self.get_json("/milestones", {"limit": 5, "related_event_ticker": event_ticker}, record=True)
        for m in d.get("milestones") or []:
            if event_ticker in (m.get("primary_event_tickers") or []) or \
                    (m.get("details") or {}).get("main_game_event_ticker") == event_ticker:
                return m
        ms = d.get("milestones") or []
        return ms[0] if len(ms) == 1 else None

    def live_data_batch(self, milestone_ids: list[str]) -> HttpResult:
        """One recorded response; the tape keeps the verbatim body with request-start / receive wall clocks."""
        return self.get("/live_data/batch", {"milestone_ids": list(milestone_ids)}, record=True)

    def exchange_status(self) -> dict:
        return self.get_json("/exchange/status")
