"""Shared paths, HTTP client and immutable raw archive for the SwissTony study.

Every network response is written verbatim (body as text) to a gzipped JSONL
file under data/raw/ before anything parses it. Normalized tables are always
rebuilt from those files, never from a live request.
"""
from __future__ import annotations

import gzip
import json
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
RAW = DATA / "raw"
NORM = DATA / "normalized"
MARKETS = DATA / "markets"
REPORTS = ROOT / "reports"

WALLET = "0x204f72f35326db932158cba6adff0b9a1da95e14"
DATA_API = "https://data-api.polymarket.com"
GAMMA_API = "https://gamma-api.polymarket.com"
CLOB_API = "https://clob.polymarket.com"

UA = "momento-swisstony-forensics/1.0 (research; read-only)"


class HttpError(RuntimeError):
    def __init__(self, url: str, status: int, body: str):
        super().__init__(f"HTTP {status} for {url}: {body[:300]}")
        self.url, self.status, self.body = url, status, body


_rate_lock = threading.Lock()
_next_slot = [0.0]


def _throttle(min_interval: float) -> None:
    """Global token bucket across threads: at most one request per interval."""
    if min_interval <= 0:
        return
    with _rate_lock:
        now = time.monotonic()
        wait = _next_slot[0] - now
        _next_slot[0] = max(now, _next_slot[0]) + min_interval
    if wait > 0:
        time.sleep(wait)


def get(url: str, params: dict | None = None, *, retries: int = 8, timeout: float = 60.0,
        min_interval: float = 0.02) -> tuple[int, str, str]:
    """GET with retry/backoff. Returns (status, final_url, body_text).

    4xx other than 408/425/429 are returned (not raised) so callers can record
    them; 5xx and network errors are retried with exponential backoff.
    """
    if params:
        q = {k: v for k, v in params.items() if v is not None}
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(q)
    delay = 1.0
    last: Exception | None = None
    for attempt in range(retries):
        _throttle(min_interval)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, url, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code in (408, 425, 429) or e.code >= 500:
                ra = e.headers.get("retry-after")
                sleep = float(ra) if ra and ra.replace(".", "", 1).isdigit() else delay
                time.sleep(sleep + random.random() * 0.5)
                delay = min(delay * 2, 60)
                last = HttpError(url, e.code, body)
                continue
            return e.code, url, body
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last = e
            time.sleep(delay + random.random() * 0.5)
            delay = min(delay * 2, 60)
    raise RuntimeError(f"giving up on {url}: {last}")


def get_json(url: str, params: dict | None = None, **kw):
    status, final, body = get(url, params, **kw)
    if status != 200:
        raise HttpError(final, status, body)
    return json.loads(body)


class RawWriter:
    """Append-only gzipped JSONL of verbatim responses for one partition.

    Writes to <path>.part and renames on close(), so a partition file exists
    only when complete; an interrupted partition is simply redone.
    """

    def __init__(self, path: Path):
        self.path = path
        self.tmp = path.with_name(path.name + ".part")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = gzip.open(self.tmp, "wt", encoding="utf-8", compresslevel=6)
        self.pages = 0

    def write(self, url: str, status: int, body: str, **meta) -> None:
        rec = {"url": url, "status": status, "fetched_at": time.time(), **meta, "body": body}
        self.fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
        self.pages += 1

    def close(self) -> None:
        self.fh.close()
        os.replace(self.tmp, self.path)

    def abort(self) -> None:
        self.fh.close()
        try:
            self.tmp.unlink()
        except FileNotFoundError:
            pass


def iter_raw(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        for line in fh:
            yield json.loads(line)


def paginate(url: str, params: dict, writer: RawWriter | None = None, max_pages: int = 10**7, **meta):
    """Follow a Data API v2 keyset feed (`next_cursor`) to the end.

    Yields each page's parsed rows. The cursor carries only page size and the
    (block_timestamp, sequence_id) anchor: filters (user, taker_only, start,
    end, condition) are NOT inside it and must be restated on every page.
    Verified 2026-10-15: a cursor sent with `user` alone silently drops the
    time window and walks past `start`.
    """
    cursor = None
    for page in range(max_pages):
        p = dict(params)
        if cursor:
            p["cursor"] = cursor
        status, final, body = get(url, p)
        if writer is not None:
            writer.write(final, status, body, page=page, **meta)
        if status != 200:
            raise HttpError(final, status, body)
        d = json.loads(body)
        yield d.get("data") or []
        pag = d.get("pagination") or {}
        cursor = pag.get("next_cursor")
        if not cursor or not pag.get("has_more", True):
            return
    raise RuntimeError(f"max_pages exceeded for {url} {params}")
