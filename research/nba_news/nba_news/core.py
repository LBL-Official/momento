"""Shared plumbing: paths, polite HTTP (robots, per-host spacing, conditional GET), clock helpers, the item record.

An item is one piece of news from one source, as first seen by us:

    id            "<source>:<native id>" (stable: a re-poll never makes a second item)
    source        source id from sources.json ("bluesky", "espn_injuries", "nba_injury_report", ...)
    author        reporter / outlet name; handle for social posts
    tier          1 national insider / official, 2 team beat, 3 aggregator (from the reporter list)
    url           link to the original
    published_at  the source's own timestamp (post createdAt, report time, ESPN update time), ISO UTC or None
    first_seen    when this process first fetched it, ISO UTC
    headline      title / first line (<= 200 chars)
    excerpt       short excerpt (<= 300 chars); never the full article
    category      see classify.CATEGORIES
    status        OUT | DOUBTFUL | QUESTIONABLE | PROBABLE | AVAILABLE | None
    players       [{name, espn_id, nba_id, team, mpg, imp}]
    teams         [abbr]   (ESPN abbreviations, as nba_predictions)
    event_id      today's / tomorrow's ESPN game for the first team, if any
    extra         source specific (prev_status, lineup diff, reporter cited, ...)

rank.py clusters items about the same news; the earliest first_seen in a cluster is the headline item, the rest
are corroborations.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import gzip
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
PT = ZoneInfo("America/Los_Angeles")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/128.0 Safari/537.36")
DATA = Path(os.environ.get("NBA_NEWS_DATA", Path.home() / "MomentoArchive" / "news" / "data"))
PKG = Path(__file__).resolve().parent
CONFIG = Path(os.environ.get("NBA_NEWS_CONFIG", PKG.parent / "sources.json"))


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime | None) -> str | None:
    return None if t is None else t.astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(s: str | None) -> dt.datetime | None:
    """ISO 8601 (Z / offset / naive=UTC), RFC 822 (RSS pubDate, incl. 'PDT'), or None."""
    if not s:
        return None
    s = s.strip()
    try:
        t = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        pass
    m = re.match(r"(.*?)\s+(PDT|PST|EDT|EST|CDT|CST|MDT|MST)$", s)
    if m:
        off = {"PDT": "-0700", "PST": "-0800", "EDT": "-0400", "EST": "-0500", "CDT": "-0500", "CST": "-0600",
               "MDT": "-0600", "MST": "-0700"}[m.group(2)]
        base = m.group(1)
        for fmt in ("%a, %d %b %Y %I:%M:%S %p", "%a, %d %b %Y %H:%M:%S"):
            try:
                return dt.datetime.strptime(f"{base} {off}", fmt + " %z")
            except ValueError:
                continue
    try:
        t = email.utils.parsedate_to_datetime(s)
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def norm_name(s: str) -> str:
    """'Nikola Jokić' / 'JOKIC, Nikola' / 'Jaren Jackson Jr.' -> 'nikola jokic' / 'jaren jackson'."""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    if "," in s:
        last, _, first = s.partition(",")
        s = f"{first} {last}"
    s = re.sub(r"[^a-z\s-]", " ", s.lower()).replace("-", " ")
    toks = [t for t in s.split() if t not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return " ".join(toks)


def clip(s: str | None, n: int) -> str:
    s = re.sub(r"\s+", " ", (s or "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def strip_html(s: str | None) -> str:
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s or "", flags=re.S | re.I)
    s = re.sub(r"<[^>]+>", " ", s)
    import html
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


# ---------------------------------------------------------------- HTTP

class Blocked(Exception):
    """robots.txt disallows the URL: the source must not fetch it."""


class Http:
    """GET with a browser UA, robots.txt honoured, >= min_gap seconds between requests to one host, and
    conditional GET (ETag / Last-Modified) so an unchanged resource costs a 304. Thread safe."""

    def __init__(self, min_gap: float = 1.0):
        self.min_gap = min_gap
        self._lock = threading.Lock()
        self._host_next: dict[str, float] = {}
        self._robots: dict[str, tuple[float, urllib.robotparser.RobotFileParser]] = {}
        self._validators: dict[str, tuple[str | None, str | None, bytes]] = {}

    def _robots_ok(self, url: str) -> bool:
        host = url.split("/")[2]
        with self._lock:
            hit = self._robots.get(host)
        if hit and time.time() - hit[0] < 86400:
            return hit[1].can_fetch(UA, url)
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(f"https://{host}/robots.txt", headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=10) as r:
                rp.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            rp.parse([] if e.code in (401, 403, 404, 410) else ["User-agent: *", "Disallow:"])
        except (urllib.error.URLError, OSError):
            rp.parse([])  # unreachable robots: allow (the standard's behaviour), retry tomorrow
        with self._lock:
            self._robots[host] = (time.time(), rp)
        return rp.can_fetch(UA, url)

    def _space(self, host: str) -> None:
        with self._lock:
            t = max(time.monotonic(), self._host_next.get(host, 0.0))
            self._host_next[host] = t + self.min_gap
        d = t - time.monotonic()
        if d > 0:
            time.sleep(d)

    def get(self, url: str, headers: dict | None = None, timeout: float = 20, conditional: bool = True
            ) -> tuple[int, bytes, dict]:
        """(status, body, response headers). A 304 returns the cached body with status 304."""
        if not self._robots_ok(url):
            raise Blocked(url)
        self._space(url.split("/")[2])
        h = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip",
             "Accept": "text/html,application/json,application/xml;q=0.9,*/*;q=0.8", **(headers or {})}
        cached = self._validators.get(url) if conditional else None
        if cached:
            if cached[0]:
                h["If-None-Match"] = cached[0]
            if cached[1]:
                h["If-Modified-Since"] = cached[1]
        req = urllib.request.Request(url, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                hdrs = {k.lower(): v for k, v in r.headers.items()}
                status = r.status
        except urllib.error.HTTPError as e:
            if e.code == 304 and cached:
                return 304, cached[2], {}
            raise
        if conditional and (hdrs.get("etag") or hdrs.get("last-modified")):
            self._validators[url] = (hdrs.get("etag"), hdrs.get("last-modified"), body)
        return status, body, hdrs

    def json(self, url: str, headers: dict | None = None, timeout: float = 20) -> object:
        return json.loads(self.get(url, {"Accept": "application/json", **(headers or {})}, timeout)[1])


# ---------------------------------------------------------------- storage helpers

def sha(b: bytes | str) -> str:
    return hashlib.sha1(b if isinstance(b, bytes) else b.encode()).hexdigest()


def write_atomic(path: Path, data: bytes | str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp.write_bytes(data if isinstance(data, bytes) else data.encode())
    os.replace(tmp, path)


def json_dumps(o) -> str:
    return json.dumps(o, separators=(",", ":"), ensure_ascii=False, default=str)


def load_config(path: Path | None = None) -> dict:
    return json.loads((path or CONFIG).read_text())
