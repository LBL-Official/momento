"""Shared plumbing: paths, HTTP, the NBA liveData mirror, a throttled stats.nba.com client.

Network facts (probed 2026-10-12 from this Mac):

- cdn.nba.com liveData / staticData answers 403 (Akamai "Access Denied") with or without browser headers.
- stats.nba.com hangs until timeout even with the Referer / Origin / x-nba-stats-* header set.
- The S3 origin behind the CDN serves the same liveData JSON with no special headers, including every game of
  2024-25 and 2025-26. That mirror is the primary source; cdn.nba.com is tried second.

stats.nba.com is optional. StatsClient spaces requests >= 4 s apart, caches each answer for the day, and after one
timeout or 403 stops asking for 6 h (state in DATA/stats_nba_state.json). Nothing in the page depends on it: rotations,
minutes, ratings and pace are all derived from liveData boxscores and play-by-play.
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
PT = ZoneInfo("America/Los_Angeles")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/128.0.0.0 Safari/537.36")
DATA = Path(os.environ.get("NBA_ROTATIONS_DATA", Path.home() / "MomentoArchive" / "rotations" / "data"))
PRED_LATEST = Path(os.environ.get("NBA_PREDICTIONS_DATA", Path.home() / "MomentoArchive" / "predictions" / "data")) / "latest.json"
NEWS_DIRS = [Path(p) for p in filter(None, [os.environ.get("NBA_NEWS_DATA")])] + [
    Path.home() / "MomentoArchive" / "news" / "data", Path.home() / "MomentoArchive" / "nba_news" / "data"]

S3 = "https://nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com/NBA"
CDN = "https://cdn.nba.com/static/json"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def season_of(gid: str) -> str:
    """0022500001 -> '2025-26' (the 4th-5th digits are the season start year)."""
    y = 2000 + int(gid[3:5])
    return f"{y}-{(y + 1) % 100:02d}"


def stype_of(gid: str) -> str:
    return {"1": "preseason", "2": "regular", "4": "playoffs", "5": "play-in", "6": "cup"}.get(gid[2], "other")


def write_json(p: Path, obj, indent=None) -> None:
    """Atomic write: the desk page may read the file at any moment."""
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(p.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=indent, separators=None if indent else (",", ":"), default=str))
    tmp.replace(p)


def read_json(p: Path, default=None):
    try:
        if p.suffix == ".gz":
            return json.loads(gzip.decompress(p.read_bytes()))
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


class HttpError(Exception):
    pass


def http_get(url: str, headers: dict | None = None, timeout: float = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*",
                                               "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "gzip",
                                               **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                body = gzip.decompress(body)
            return body
    except urllib.error.HTTPError as e:
        raise HttpError(f"{e.code} {url}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpError(f"{type(e).__name__} {e} {url}") from e


# ---------------------------------------------------------------- NBA liveData (S3 mirror first)

def live_json(path: str, timeout: float = 20) -> dict:
    """path like 'liveData/boxscore/boxscore_0022500001.json'. S3 mirror, then cdn.nba.com."""
    errs = []
    for base in (S3, S3, CDN):   # the mirror twice: an occasional TLS handshake timeout
        try:
            return json.loads(http_get(f"{base}/{path}", {"Referer": "https://www.nba.com/"} if base == CDN else None,
                                       timeout))
        except (HttpError, ValueError) as e:
            errs.append(str(e))
    raise HttpError("; ".join(errs))


def scoreboard() -> dict:
    return live_json("liveData/scoreboard/todaysScoreboard_00.json")["scoreboard"]


def schedule() -> dict:
    return live_json("staticData/scheduleLeagueV2.json", timeout=60)["leagueSchedule"]


def boxscore(gid: str) -> dict:
    return live_json(f"liveData/boxscore/boxscore_{gid}.json")["game"]


def playbyplay(gid: str) -> list[dict]:
    return live_json(f"liveData/playbyplay/playbyplay_{gid}.json")["game"]["actions"]


# ---------------------------------------------------------------- stats.nba.com (optional, throttled)

STATS_HEADERS = {"Referer": "https://www.nba.com/", "Origin": "https://www.nba.com", "x-nba-stats-origin": "stats",
                 "x-nba-stats-token": "true", "Sec-Fetch-Site": "same-site", "Sec-Fetch-Mode": "cors",
                 "Sec-Fetch-Dest": "empty", "Connection": "keep-alive"}


class StatsClient:
    MIN_GAP = 4.0          # seconds between requests
    BACKOFF = 6 * 3600     # after a failure, stop asking for this long

    def __init__(self, data: Path = DATA):
        self.cache = data / "stats_nba"
        self.state_file = data / "stats_nba_state.json"
        self.state = read_json(self.state_file, {}) or {}
        self._last = 0.0

    def available(self) -> bool:
        return time.time() >= self.state.get("blocked_until", 0)

    def get(self, endpoint: str, params: dict, max_age: float = 20 * 3600) -> dict | None:
        q = urllib.parse.urlencode(sorted(params.items()))
        p = self.cache / f"{endpoint}_{hashlib.sha1(q.encode()).hexdigest()[:10]}.json.gz"
        if p.exists() and time.time() - p.stat().st_mtime < max_age:
            return read_json(p)
        if not self.available():
            return read_json(p) if p.exists() else None
        wait = self.MIN_GAP - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        try:
            body = http_get(f"https://stats.nba.com/stats/{endpoint}?{q}", STATS_HEADERS, timeout=25)
            d = json.loads(body)
        except (HttpError, ValueError) as e:
            self.state = {"blocked_until": time.time() + self.BACKOFF, "last_error": str(e)[:300],
                          "at": now_utc().isoformat(timespec="seconds")}
            write_json(self.state_file, self.state)
            return read_json(p) if p.exists() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(gzip.compress(json.dumps(d).encode()))
        self.state = {"ok_at": now_utc().isoformat(timespec="seconds")}
        write_json(self.state_file, self.state)
        return d

    def status(self) -> dict:
        s = dict(self.state)
        s["available"] = self.available()
        return s


def result_rows(d: dict | None, name: str | None = None) -> list[dict]:
    """stats.nba.com resultSets -> list of dicts."""
    if not d:
        return []
    sets = d.get("resultSets") or d.get("resultSet") or []
    if isinstance(sets, dict):
        sets = [sets]
    for s in sets:
        if name is None or s.get("name") == name:
            return [dict(zip(s["headers"], r)) for r in s.get("rowSet", [])]
    return []


# ---------------------------------------------------------------- Kalshi (public market data, read-only)

KALSHI_CODE = {"GS": "GSW", "NY": "NYK", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS"}


def kalshi_event_ticker(date_et: dt.date, away: str, home: str) -> str:
    return f"KXNBAGAME-{date_et:%y%b%d}{away}{home}".upper()


def kalshi_home_mid(date_et: dt.date, away: str, home: str) -> dict | None:
    """Live YES bid/ask on the home team's winner market. Public GET, no auth, places nothing."""
    for a, h in ((away, home), (home, away)):
        try:
            ev = json.loads(http_get(f"{KALSHI}/events/{kalshi_event_ticker(date_et, a, h)}?with_nested_markets=true",
                                     timeout=10))
        except (HttpError, ValueError):
            continue
        markets = ev.get("markets") or ev.get("event", {}).get("markets") or []
        for m in markets:
            if m["ticker"].rsplit("-", 1)[-1] == home:
                f = lambda x: None if x in (None, "") else float(x)  # noqa: E731
                bid, ask, last = f(m.get("yes_bid_dollars")), f(m.get("yes_ask_dollars")), f(m.get("last_price_dollars"))
                mid = (bid + ask) / 2 if bid and ask and ask > bid else last
                return {"ticker": m["ticker"], "bid": bid, "ask": ask, "last": last, "mid": mid,
                        "status": m.get("status"), "at": now_utc().isoformat(timespec="seconds")}
    return None
