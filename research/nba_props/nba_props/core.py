"""Shared plumbing: paths, HTTP (raw-first, de-duplicated), stat vocabulary, the line and pick records.

A LINE is one board's or book's current offer on one player stat, captured at one poll:

    site        prizepicks | underdog | sleeper | book:<name> | ... (see sources/)
    kind        dfs | book | exchange
    game_id     NBA gameId (cdn.nba.com), the canonical game key
    pkey        canonical player key: "nba:<personId>" when matched, else "name:<normalized name>"
    stat        canonical stat code (STATS), or "x:<site label>" when unmapped (kept, never graded)
    variant     "main" for the board's standard line; "goblin" / "demon" / "alt" for alternates
    line        the number
    over / under   American price per side when the site prices it (books, Underdog fantasy odds),
                or the payout multiplier as "x1.78" (Sleeper), or the YES / NO price in cents ("c62"), else None
    p_over      implied probability of the over (de-vigged when both sides are priced), when there is one

A PICK is one author's prediction on one player stat (articles, site models, public splits):

    source, author, kind (expert | model | public), game_id, pkey, stat, line, side (over | under),
    prob (only when stated), proj (the author's projection, when stated), captured_at, capture (pre_tip | post_tip)
"""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
PT = ZoneInfo("America/Los_Angeles")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/140.0.0.0 Safari/537.36")
DATA = Path(os.environ.get("NBA_PROPS_DATA", Path.home() / "MomentoArchive" / "props" / "data"))

# cdn.nba.com answers a browser's ordinary fetch headers and 403s a bare client (same headers as
# apps/nba-data/scripts/nba_pbp_live_timeactual_ingest.py). These are what nba.com itself sends; no challenge
# is solved and nothing behind a login is read.
NBA_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.nba.com", "Referer": "https://www.nba.com/",
    "Sec-Fetch-Dest": "empty", "Sec-Fetch-Mode": "cors", "Sec-Fetch-Site": "cross-site",
    "Sec-CH-UA": '"Chromium";v="140", "Not=A?Brand";v="24", "Google Chrome";v="140"',
    "Sec-CH-UA-Mobile": "?0", "Sec-CH-UA-Platform": '"macOS"',
}


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def parse_ts(s: str | None) -> dt.datetime | None:
    if not s:
        return None
    s = s.strip().replace("Z", "+00:00")
    try:
        t = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------- HTTP (raw-first)

_HOST_GAP = 1.0          # seconds between two requests to the same host (politeness)
HOST_GAP = {"api.elections.kalshi.com": 0.2}   # Kalshi's public API allows far more; 14 series in ~3 s
RAW_MIN_GAP = 600        # a changing body is stored raw at most every 10 min per URL (the series keeps every change)
_host_last: dict[str, float] = {}
_host_lock = threading.Lock()


class Fetcher:
    """GET with a browser UA. Each body is gzipped into DATA/raw/<ET date>/<source>/ the first time it is seen
    and again only when it changes (a 5-minute poll of an unchanged board stores nothing new).

    `keep=False` skips the raw copy (used for bodies a source stores a filtered copy of itself, see save())."""

    def __init__(self, source: str, run_id: str, offline_dir: Path | None = None):
        self.source = source
        self.run_id = run_id
        self.day = dt.datetime.now(ET).date().isoformat()
        self.dir = DATA / "raw" / self.day / source
        self.offline_dir = offline_dir
        self.log: list[dict] = []

    @staticmethod
    def _slug(url: str) -> str:
        s = re.sub(r"[^a-zA-Z0-9]+", "_", url.split("//", 1)[-1])[:70]
        return f"{s}_{hashlib.sha1(url.encode()).hexdigest()[:8]}"

    def save(self, key: str, body: bytes):
        """Store body under key if it differs from the last stored copy of that key today."""
        slug = self._slug(key)
        h = hashlib.sha1(body).hexdigest()
        idx = self.dir / f".{slug}.sha"
        if idx.exists() and (idx.read_text() == h or time.time() - idx.stat().st_mtime < RAW_MIN_GAP):
            return
        self.dir.mkdir(parents=True, exist_ok=True)
        stamp = dt.datetime.now(ET).strftime("%H%M%S")
        (self.dir / f"{stamp}_{slug}.gz").write_bytes(gzip.compress(body))
        idx.write_text(h)

    def get(self, url: str, headers: dict | None = None, timeout: float = 30, keep: bool = True) -> str:
        if self.offline_dir is not None:
            return gzip.decompress((self.offline_dir / f"{self._slug(url)}.gz").read_bytes()).decode("utf-8", "replace")
        host = urllib.parse.urlsplit(url).netloc
        with _host_lock:
            wait = HOST_GAP.get(host, _HOST_GAP) - (time.monotonic() - _host_last.get(host, 0.0))
            _host_last[host] = time.monotonic() + max(0.0, wait)
        if wait > 0:
            time.sleep(wait)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
                                                   "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                                                   "Accept-Encoding": "gzip", **(headers or {})})
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                code = r.status
        except urllib.error.HTTPError as e:
            self.log.append({"url": url, "status": e.code, "ms": int((time.monotonic() - t0) * 1000)})
            raise
        self.log.append({"url": url, "status": code, "bytes": len(body), "ms": int((time.monotonic() - t0) * 1000)})
        if keep:
            self.save(url, body)
        return body.decode("utf-8", "replace")

    def json(self, url: str, headers: dict | None = None, keep: bool = True, timeout: float = 30):
        return json.loads(self.get(url, {"Accept": "application/json", **(headers or {})}, keep=keep, timeout=timeout))


# ---------------------------------------------------------------- names

_SUFFIX = re.compile(r"\b(jr|sr|ii|iii|iv|v)\b")


def norm_name(s: str | None) -> str:
    """'Jaren Jackson Jr.' -> 'jarenjackson'; accents, punctuation, suffixes dropped."""
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'`’\-]", " ", s)
    s = _SUFFIX.sub(" ", s)
    return re.sub(r"[^a-z]", "", s)


# ---------------------------------------------------------------- stats

# canonical code -> (label, box-score formula over the cdn.nba.com statistics dict; None = not gradable)
def _s(*keys):
    return lambda st: sum(st.get(k) or 0 for k in keys)


STATS: dict[str, tuple[str, object]] = {
    "pts": ("Points", _s("points")),
    "reb": ("Rebounds", _s("reboundsTotal")),
    "ast": ("Assists", _s("assists")),
    "fg3m": ("3PT made", _s("threePointersMade")),
    "pra": ("Pts+Reb+Ast", _s("points", "reboundsTotal", "assists")),
    "pr": ("Pts+Reb", _s("points", "reboundsTotal")),
    "pa": ("Pts+Ast", _s("points", "assists")),
    "ra": ("Reb+Ast", _s("reboundsTotal", "assists")),
    "stl": ("Steals", _s("steals")),
    "blk": ("Blocks", _s("blocks")),
    "stl_blk": ("Stl+Blk", _s("steals", "blocks")),
    "tov": ("Turnovers", _s("turnovers")),
    "fgm": ("FG made", _s("fieldGoalsMade")),
    "fga": ("FG att", _s("fieldGoalsAttempted")),
    "fg3a": ("3PT att", _s("threePointersAttempted")),
    "ftm": ("FT made", _s("freeThrowsMade")),
    "fta": ("FT att", _s("freeThrowsAttempted")),
    "oreb": ("Off reb", _s("reboundsOffensive")),
    "dreb": ("Def reb", _s("reboundsDefensive")),
    "dd": ("Double-double", lambda st: int(sum((st.get(k) or 0) >= 10 for k in
                                                ("points", "reboundsTotal", "assists", "steals", "blocks")) >= 2)),
    "td": ("Triple-double", lambda st: int(sum((st.get(k) or 0) >= 10 for k in
                                                ("points", "reboundsTotal", "assists", "steals", "blocks")) >= 3)),
    "fpts": ("Fantasy pts", None),   # each site scores fantasy differently: tracked, never graded
}
STAT_ORDER = list(STATS)

_ALIASES = {
    "pts": ["points", "pts", "point", "playerpoints", "totalpoints"],
    "reb": ["rebounds", "rebs", "reb", "totalrebounds", "playerrebounds"],
    "ast": ["assists", "asts", "ast", "playerassists"],
    "fg3m": ["3ptmade", "threepointsmade", "threepointersmade", "3pointersmade", "threes", "threesmade", "3pm",
             "madethrees", "fg3m", "3pointfieldgoals", "3ptfieldgoals", "3ptfgmade", "3pointsmade", "playerthrees",
             "threepointfieldgoalsmade", "3pt", "3pointers", "3pointer", "threepointers", "threes made",
             "madethree", "3ptmades", "3s"],
    "pra": ["ptsrebsasts", "pointsreboundsassists", "pra", "ptsrebast", "ptsrebsast", "pointsreboundsandassists",
            "ptsrebasts", "pointsrebsasts", "prasts"],
    "pr": ["ptsrebs", "pointsrebounds", "ptsreb", "pointsandrebounds", "pr"],
    "pa": ["ptsasts", "pointsassists", "ptsast", "pointsandassists", "pa"],
    "ra": ["rebsasts", "reboundsassists", "rebast", "reboundsandassists", "ra"],
    "stl": ["steals", "stl", "stls"],
    "blk": ["blocks", "blockedshots", "blk", "blks"],
    "stl_blk": ["blksstls", "stealsblocks", "blockssteals", "stlblk", "blkstl", "stocks", "stealsandblocks",
                "blocksandsteals", "stealsplusblocks"],
    "tov": ["turnovers", "tov", "to"],
    "fgm": ["fieldgoalsmade", "fgmade", "fgm"],
    "fga": ["fieldgoalsatt", "fieldgoalsattempted", "fgattempted", "fga", "fgatt"],
    "fg3a": ["threepointsatt", "3ptattempted", "threepointersattempted", "3pointersattempted", "3pa", "fg3a",
             "threepointattempts", "3ptatt"],
    "ftm": ["freethrowsmade", "ftmade", "ftm"],
    "fta": ["freethrowsatt", "freethrowsattempted", "fta"],
    "oreb": ["offensiverebounds", "offrebounds", "oreb"],
    "dreb": ["defensiverebounds", "defrebounds", "dreb"],
    "dd": ["doubledouble", "doubledoubles"],
    "td": ["tripledouble", "tripledoubles"],
    "fpts": ["fantasyscore", "fantasypoints", "fantasy", "fpts"],
}
_STAT_ALIAS = {a: code for code, al in _ALIASES.items() for a in al}
_PERIOD = [(re.compile(r"^(period1|1q|1stquarter|firstquarter|q1)"), "q1_"),
           (re.compile(r"^(1h|1sthalf|firsthalf|h1)"), "h1_")]


def stat_code(label: str | None) -> str:
    """Canonical stat code for a site's label; period stats get a q1_ / h1_ prefix; unknown -> 'x:<label>'."""
    n = re.sub(r"[^a-z0-9]", "", (label or "").lower().replace("+", "").replace("&", ""))
    pre = ""
    for rx, p in _PERIOD:
        m = rx.match(n)
        if m:
            pre, n = p, n[m.end():]
            break
    n = re.sub(r"^(player|total)", "", n) or n
    code = _STAT_ALIAS.get(n)
    if code is None and n.endswith("ou"):
        code = _STAT_ALIAS.get(n[:-2])
    return pre + code if code else f"x:{(label or '').strip().lower()[:40]}"


def gradable(stat: str) -> bool:
    return stat in STATS and STATS[stat][1] is not None


def stat_value(stat: str, statistics: dict) -> float | None:
    f = STATS.get(stat, (None, None))[1]
    return None if f is None else float(f(statistics))


# ---------------------------------------------------------------- records

def line_rec(site: str, kind: str, game_id: str, pkey: str, stat: str, line, *, variant="main", over=None,
             under=None, p_over=None, name=None, team=None, site_pid=None, note=None) -> dict:
    """p_over = the site's implied (de-vigged where both sides are priced) probability of the over, if any."""
    assert kind in ("dfs", "book", "exchange"), kind
    return {"site": site, "kind": kind, "game_id": game_id, "pkey": pkey, "stat": stat, "variant": variant,
            "line": None if line is None else float(line), "over": over, "under": under,
            "p_over": None if p_over is None else round(float(p_over), 4),
            "name": name, "team": team, "site_pid": None if site_pid is None else str(site_pid), "note": note}


def series_key(r: dict) -> tuple:
    return (r["game_id"], r["pkey"], r["stat"], r["site"], r["variant"])


def pick_rec(source: str, author: str, kind: str, game: dict, pkey: str, stat: str, side: str, *, line=None,
             prob=None, proj=None, name=None, note=None, url=None, captured: dt.datetime | None = None) -> dict:
    assert kind in ("expert", "model", "public"), kind
    assert side in ("over", "under"), side
    captured = captured or now_utc()
    tip = parse_ts(game["tip"])
    return {"game_id": game["game_id"], "game_date": game["game_date"], "season_type": game["season_type"],
            "tip": game["tip"], "away": game["away"], "home": game["home"],
            "source": source, "author": (author or "").strip() or source, "kind": kind,
            "pkey": pkey, "name": name, "stat": stat, "side": side,
            "line": None if line is None else float(line),
            "prob": None if prob is None else round(float(prob), 4),
            "proj": None if proj is None else round(float(proj), 2),
            "note": note, "url": url, "captured_at": iso(captured),
            "capture": "pre_tip" if tip and captured < tip else "post_tip"}


def american(x) -> int | None:
    """'+105' / '-120' / 105 / '1.95' (decimal) -> American int."""
    if x in (None, "", "EVEN", "even"):
        return 100 if x in ("EVEN", "even") else None
    try:
        s = str(x).replace("+", "").strip()
        v = float(s)
    except ValueError:
        return None
    if "." in s and 1.0 < v < 30 and abs(v) < 100:      # decimal odds
        return int(round((v - 1) * 100)) if v >= 2 else int(round(-100 / (v - 1)))
    return int(v) if abs(v) >= 100 else None


def prob_of(odds: int | None) -> float | None:
    if odds is None:
        return None
    return 100 / (odds + 100) if odds > 0 else -odds / (-odds + 100)


def devig2(p1: float | None, p2: float | None) -> float | None:
    """De-vigged probability of side 1 from two implied probabilities (None if either is missing)."""
    if p1 is None or p2 is None or p1 + p2 <= 0:
        return None
    return p1 / (p1 + p2)


class Ctx:
    """What a source gets: the slate in the polling window, the player registry and a Fetcher."""

    def __init__(self, games: list[dict], registry, run_id: str, fetcher: "Fetcher"):
        self.games = games
        self.by_id = {g["game_id"]: g for g in games}
        self.reg = registry
        self.run_id = run_id
        self.f = fetcher
