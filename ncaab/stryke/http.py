"""Polite stdlib HTTP client with full timestamp provenance.

Every fetch records request_sent_at_ns and received_at_ns (host clock, epoch ns) — the directive's
happened-vs-received separation starts here. Pattern provenance: forked from the archive/news stdlib HTTP
conventions (research/nba_news, research/kalshi_archive http_common); not imported from them.
"""

from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .config import MIN_REQUEST_INTERVAL_S, USER_AGENT

_last_request_monotonic = 0.0


@dataclass
class Fetched:
    url: str
    status: int
    body: bytes
    request_sent_at_ns: int
    received_at_ns: int

    def json(self):
        return json.loads(self.body)


def get(url: str, *, timeout: float = 30.0, retries: int = 3) -> Fetched:
    """Rate-limited GET with capped retries (5xx / network only). Raises on final failure."""
    global _last_request_monotonic
    last_err: Exception | None = None
    for attempt in range(retries + 1):
        wait = MIN_REQUEST_INTERVAL_S - (time.monotonic() - _last_request_monotonic)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                   "Accept-Encoding": "gzip"})
        sent_ns = time.time_ns()
        _last_request_monotonic = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return Fetched(url, resp.status, body, sent_ns, time.time_ns())
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == retries:
                raise
            last_err = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            if attempt == retries:
                raise
            last_err = e
        time.sleep(min(30.0, 2.0 ** attempt))
    raise last_err  # pragma: no cover
