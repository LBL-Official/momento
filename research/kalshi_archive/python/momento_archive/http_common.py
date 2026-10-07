"""Shared, honest HTTP plumbing for the ESPN and Kalshi-public clients.

* Every request carries ``User-Agent: MomentoArchive/0.1 (research data retention)`` and
  ``Accept: application/json``. Nothing else is added: no browser identity, no client hints,
  no cookies, no credentials.
* Token-bucket rate limit, retry/backoff on transport errors, 429 and 5xx (``Retry-After``
  honoured), per-request timeout. Every attempt can be recorded as an ``HTTP_RESP`` tape
  record carrying request-start and response-receive wall/monotonic timestamps.
* Time, sleep and the transport are injectable so all tests run offline.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import tape as T
from .config import USER_AGENT

# transport(url, headers, timeout_s) -> (status, response_headers, body)
Transport = Callable[[str, dict, float], tuple[int, dict, bytes]]

RETRYABLE_STATUS = frozenset({408, 425, 429, 500, 502, 503, 504})


class HttpUnavailable(Exception):
    """Raised by ``HttpResult.raise_for_status`` for a non-2xx / transport failure."""

    def __init__(self, status: int, error: str | None, url: str):
        super().__init__(f"HTTP {status} {error or ''} {url}".strip())
        self.status, self.error, self.url = status, error, url


@dataclass
class HttpResult:
    url: str
    status: int                    # 0 = transport error
    body: bytes
    headers: dict
    meta: dict                     # the tape meta of the final attempt
    attempts: int
    error: str | None = None
    deduped: bool = False
    rec_idx: int | None = None     # tape record index of the final attempt, when recorded
    _json: Any = field(default=None, repr=False)
    _json_done: bool = field(default=False, repr=False)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and self.error is None

    def json(self) -> Any:
        if not self._json_done:
            try:
                self._json = json.loads(self.body.decode("utf-8")) if self.body else None
            except (ValueError, UnicodeDecodeError):
                self._json = None
            self._json_done = True
        return self._json

    def raise_for_status(self) -> None:
        if not self.ok:
            raise HttpUnavailable(self.status, self.error, self.url)


class TokenBucket:
    """Blocking token bucket: ``rate`` tokens/s, ``burst`` capacity."""

    def __init__(self, rate: float, burst: float = 1.0, *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        if rate <= 0:
            raise ValueError("rate must be > 0")
        self.rate, self.burst = float(rate), float(burst)
        self._clock, self._sleep = clock, sleep
        self._tokens = float(burst)
        self._last = clock()
        self._lock = threading.Lock()

    def acquire(self, n: float = 1.0) -> float:
        """Take ``n`` tokens, sleeping as needed. Returns seconds slept."""
        slept = 0.0
        while True:
            with self._lock:
                now = self._clock()
                self._tokens = min(self.burst, self._tokens + (now - self._last) * self.rate)
                self._last = now
                if self._tokens >= n - 1e-9:
                    self._tokens = max(0.0, self._tokens - n)
                    return slept
                wait = (n - self._tokens) / self.rate
            self._sleep(wait)
            slept += wait


def requests_transport() -> Transport:
    """Default transport: ``requests`` with one session per thread."""
    import requests  # imported lazily so offline tests never need a socket

    local = threading.local()

    def call(url: str, headers: dict, timeout_s: float) -> tuple[int, dict, bytes]:
        sess = getattr(local, "s", None)
        if sess is None:
            sess = local.s = requests.Session()
        resp = sess.get(url, headers=headers, timeout=(min(10.0, timeout_s), timeout_s))
        return resp.status_code, dict(resp.headers), resp.content

    return call


class SharedTape:
    """Thread-safe facade over a ``TapeWriter`` (which itself is single-threaded)."""

    def __init__(self, writer: T.TapeWriter):
        self._w = writer
        self._lock = threading.RLock()

    @property
    def writer(self) -> T.TapeWriter:
        return self._w

    def now(self) -> tuple[int, int]:
        """(wall_ns, mono_ns) on the tape's own monotonic basis."""
        with self._lock:
            return self._w._clock()

    def append(self, kind: int, payload: bytes, **kw) -> int:
        with self._lock:
            return self._w.append(kind, payload, **kw)

    def tick(self) -> None:
        with self._lock:
            self._w.tick()

    def flush(self) -> None:
        with self._lock:
            self._w.flush()

    def close(self) -> None:
        with self._lock:
            self._w.close()


def default_clock_ns() -> tuple[int, int]:
    return time.time_ns(), time.monotonic_ns()


def parse_retry_after(headers: dict) -> float | None:
    for k, v in headers.items():
        if k.lower() == "retry-after":
            try:
                return max(0.0, float(v))
            except (TypeError, ValueError):
                return None
    return None


def header_get(headers: dict, name: str) -> str | None:
    for k, v in headers.items():
        if k.lower() == name.lower():
            return v
    return None


class HttpFetcher:
    """GET with rate limiting, retry/backoff, timeouts and optional tape recording."""

    def __init__(self, *, source: str, user_agent: str = USER_AGENT, transport: Transport | None = None,
                 rps: float = 2.0, burst: float = 1.0, timeout_s: float = 20.0, max_attempts: int = 4,
                 backoff_base_s: float = 1.0, backoff_cap_s: float = 60.0,
                 sleep: Callable[[float], None] = time.sleep, mono: Callable[[], float] = time.monotonic,
                 tape: SharedTape | None = None, clock_ns: Callable[[], tuple[int, int]] | None = None):
        self.source = source
        self.headers = {"User-Agent": user_agent, "Accept": "application/json"}
        self.transport = transport or requests_transport()
        self.bucket = TokenBucket(rps, burst, clock=mono, sleep=sleep)
        self.timeout_s, self.max_attempts = timeout_s, max_attempts
        self.backoff_base_s, self.backoff_cap_s = backoff_base_s, backoff_cap_s
        self._sleep = sleep
        self.tape = tape
        self._clock_ns = clock_ns or (tape.now if tape is not None else default_clock_ns)
        self._last_sha: dict[str, str] = {}
        self._dedupe_lock = threading.Lock()
        self.counters = {"requests": 0, "ok": 0, "errors": 0, "retries": 0, "throttled_429": 0,
                         "deduped": 0, "bytes": 0}

    # ---------------------------------------------------------------- recording
    def _record(self, meta: dict, body: bytes) -> int | None:
        if self.tape is None:
            return None
        try:
            return self.tape.append(T.KIND_HTTP_RESP, T.http_resp_payload(meta, body),
                                    wall_ns=meta["resp_recv_wall_ns"], mono_ns=meta["resp_recv_mono_ns"])
        except Exception:  # a tape fault must never take the poller down; counted instead
            self.counters["tape_errors"] = self.counters.get("tape_errors", 0) + 1
            return None

    def record_custom(self, res: HttpResult, body: bytes, extra_meta: dict | None = None) -> int | None:
        """Record ``res`` with a caller-chosen body (e.g. a trimmed or deduped body) and extra
        meta keys, using the response-receive timestamps of the original request."""
        meta = dict(res.meta)
        if extra_meta:
            meta.update(extra_meta)
        res.rec_idx = self._record(meta, body)
        res.meta = meta
        return res.rec_idx

    def backoff_s(self, attempt: int, retry_after: float | None) -> float:
        delay = min(self.backoff_cap_s, self.backoff_base_s * (2 ** (attempt - 1)))
        if retry_after is not None:
            delay = max(delay, min(retry_after, self.backoff_cap_s))
        return delay

    # ---------------------------------------------------------------- request
    def get(self, url: str, *, max_attempts: int | None = None, record: bool = True,
            dedupe: bool = False) -> HttpResult:
        attempts_allowed = max_attempts or self.max_attempts
        last: HttpResult | None = None
        for attempt in range(1, attempts_allowed + 1):
            self.bucket.acquire()
            w0, m0 = self._clock_ns()
            status, headers, body, error = 0, {}, b"", None
            try:
                status, headers, body = self.transport(url, dict(self.headers), self.timeout_s)
            except Exception as exc:  # transport failure: timeout, DNS, reset ...
                error = f"{type(exc).__name__}: {exc}"[:300]
                status, headers, body = 0, {}, b""
            w1, m1 = self._clock_ns()
            self.counters["requests"] += 1
            meta = {"source": self.source, "method": "GET", "url": url, "status": status,
                    "date_header": header_get(headers, "date"),
                    "req_start_wall_ns": w0, "req_start_mono_ns": m0,
                    "resp_recv_wall_ns": w1, "resp_recv_mono_ns": m1,
                    "attempt": attempt, "error": error}
            deduped = False
            store_body = body
            sha = None
            if dedupe and record and status == 200 and error is None:
                sha = hashlib.sha256(body).hexdigest()
                with self._dedupe_lock:
                    deduped = self._last_sha.get(url) == sha
                if deduped:
                    meta["deduped_sha256"] = sha
                    meta["deduped_len"] = len(body)
                    store_body = b""
                    self.counters["deduped"] += 1
            rec_idx = self._record(meta, store_body) if record else None
            if sha is not None and not deduped and rec_idx is not None:
                with self._dedupe_lock:      # only a body that actually reached the tape can be a dedupe base
                    self._last_sha[url] = sha
            res = HttpResult(url, status, body, headers, meta, attempt, error, deduped, rec_idx)
            last = res
            if res.ok:
                self.counters["ok"] += 1
                self.counters["bytes"] += len(body)
                return res
            self.counters["errors"] += 1
            if status == 429:
                self.counters["throttled_429"] += 1
            retryable = status == 0 or status in RETRYABLE_STATUS
            if not retryable or attempt >= attempts_allowed:
                return res
            self.counters["retries"] += 1
            self._sleep(self.backoff_s(attempt, parse_retry_after(headers)))
        assert last is not None
        return last

    def forget_dedupe(self, url: str | None = None) -> None:
        with self._dedupe_lock:
            if url is None:
                self._last_sha.clear()
            else:
                self._last_sha.pop(url, None)
