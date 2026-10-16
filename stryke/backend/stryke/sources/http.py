"""Small urllib client with timeouts, retries with backoff and gzip. No third-party HTTP stack."""
from __future__ import annotations

import gzip
import json
import time
import urllib.error
import urllib.request

from .. import config


class SourceError(Exception):
    """A request failed after retries. Callers must surface this; never treat it as an empty answer."""


def get_bytes(url: str, headers: dict | None = None, timeout: float = 20, retries: int = 2, backoff: float = 1.5) -> bytes:
    req_headers = {"User-Agent": config.UA, "Accept": "*/*", "Accept-Encoding": "gzip", **(headers or {})}
    last: Exception | None = None
    for i in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=req_headers)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise SourceError(f"HTTP {e.code} {url}") from e
            last = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
        time.sleep(backoff ** i * 0.5)
    raise SourceError(f"{type(last).__name__}: {last} ({url})")


def get_json(url: str, **kw) -> dict:
    try:
        return json.loads(get_bytes(url, **kw))
    except ValueError as e:
        raise SourceError(f"bad JSON from {url}: {e}") from e
