"""Shared plumbing: paths, HTTP (raw-first: every fetched page is kept), the ESPN slate, the pick record.

A pick record is one prediction by one author on one market of one game:

    source      site id ("covers", "dratings", ...)
    author      expert / model name; "model" for a site's own model, "public" for betting splits,
                "market:<book>" for a sportsbook / exchange price
    kind        expert | model | public | market
    market      moneyline | spread | total
    side        home | away | over | under
    line        spread from the PICKED side's view (-4.5 = picked team lays 4.5), or the total; None for moneyline
    prob        probability the picked side wins / covers / goes over, when the source states one
    proj_home / proj_away   projected score, when stated
    weight      public-betting share (0-1) for kind=public, else None
    note        short free text (units, stars, confidence label)

Plus game identity (event_id, game_date, away, home, tip), capture time and capture="pre_tip"|"post_tip".
Only pre-tip captures count toward an author's benchmark; post-tip ones (a retroactive test run) are
graded and shown but kept out of the confidence intervals.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import fcntl
import gzip
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

from . import teams

ET = ZoneInfo("America/New_York")
PT = ZoneInfo("America/Los_Angeles")
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/128.0 Safari/537.36")
DATA = Path(os.environ.get("NBA_PREDICTIONS_DATA", Path.home() / "MomentoArchive" / "predictions" / "data"))

MARKETS = ("moneyline", "spread", "total")
SIDES = ("home", "away", "over", "under")
KINDS = ("expert", "model", "public", "market")


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


# ---------------------------------------------------------------- latest.json (two writers: the daily run, the line poller)

@contextlib.contextmanager
def latest_lock():
    DATA.mkdir(parents=True, exist_ok=True)
    with open(DATA / ".latest.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def write_latest(doc: dict):
    """Atomic replace of latest.json (the desk page re-fetches when its mtime moves). Call under latest_lock()."""
    tmp = DATA / "latest.json.tmp"
    tmp.write_text(json.dumps(doc, separators=(",", ":")))
    tmp.replace(DATA / "latest.json")


def merge_latest(sections: dict):
    """Replace top-level sections of latest.json (e.g. the line poller's "lines") without a full rebuild.
    No-op until the daily run has written latest.json once."""
    p = DATA / "latest.json"
    with latest_lock():
        try:
            doc = json.loads(p.read_text())
        except (OSError, ValueError):
            return False
        doc.update(sections)
        write_latest(doc)
    return True


# ---------------------------------------------------------------- HTTP (raw-first)

class Fetcher:
    """GET with a browser UA; every body is gzipped into DATA/raw/<date>/<run>/ so a parser can be re-run."""

    def __init__(self, date: dt.date, run_id: str, offline: bool = False):
        self.dir = DATA / "raw" / date.isoformat() / run_id
        self.offline = offline
        self.keep = True          # False: fetch without writing the raw copy (the 30-second line poller)
        self.timeout = 25.0       # per request; the line poller uses less so a dead network ends a poll quickly
        self.log: list[dict] = []

    def _path(self, url: str) -> Path:
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", url.split("//", 1)[-1])[:80]
        return self.dir / f"{slug}_{hashlib.sha1(url.encode()).hexdigest()[:8]}.gz"

    def get(self, url: str, headers: dict | None = None, timeout: float | None = None) -> str:
        timeout = timeout or self.timeout
        p = self._path(url)
        if self.offline:
            return gzip.decompress(p.read_bytes()).decode("utf-8", "replace")
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9",
                                                   "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
                                                   **(headers or {})})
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
        if self.keep:
            self.dir.mkdir(parents=True, exist_ok=True)
            p.write_bytes(gzip.compress(body))
        return body.decode("utf-8", "replace")

    def json(self, url: str, headers: dict | None = None) -> object:
        return json.loads(self.get(url, {"Accept": "application/json", **(headers or {})}))


# ---------------------------------------------------------------- slate

@dataclass
class Game:
    event_id: str
    game_date: str              # ET calendar date, YYYY-MM-DD
    tip: str                    # ISO UTC
    away: str
    home: str
    away_name: str
    home_name: str
    season_type: str            # preseason | regular | postseason
    status: str                 # STATUS_SCHEDULED / STATUS_FINAL / ...
    away_score: int | None = None
    home_score: int | None = None
    close: dict = field(default_factory=dict)   # ESPN pickcenter closing line (DraftKings), if any

    @property
    def final(self) -> bool:
        return self.status == "STATUS_FINAL" and self.home_score is not None

    def tip_dt(self) -> dt.datetime:
        return dt.datetime.fromisoformat(self.tip.replace("Z", "+00:00"))

    def side_of(self, abbr: str | None) -> str | None:
        return "home" if abbr == self.home else "away" if abbr == self.away else None


SEASON_TYPES = {1: "preseason", 2: "regular", 3: "postseason", 5: "play-in"}


def scoreboard_url(date: dt.date) -> str:
    return f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={date:%Y%m%d}"


def slate(f: Fetcher, date: dt.date) -> list[Game]:
    return slate_from(f.json(scoreboard_url(date)), date)


def slate_from(d: dict, date: dt.date) -> list[Game]:
    """Games from an ESPN scoreboard response (the line poller reuses the response for the ESPN odds)."""
    out = []
    for e in d.get("events", []):
        c = e["competitions"][0]
        side = {x["homeAway"]: x for x in c["competitors"]}
        a, h = side["away"], side["home"]
        tip = e["date"].replace("Z", ":00Z") if len(e["date"]) == 17 else e["date"]
        score = lambda x: int(x["score"]) if x.get("score") not in (None, "") else None  # noqa: E731
        g = Game(event_id=e["id"], game_date=date.isoformat(), tip=tip,
                 away=a["team"]["abbreviation"], home=h["team"]["abbreviation"],
                 away_name=a["team"]["displayName"], home_name=h["team"]["displayName"],
                 season_type=SEASON_TYPES.get(e.get("season", {}).get("type"), "other"),
                 status=c["status"]["type"]["name"], away_score=score(a), home_score=score(h))
        if g.status != "STATUS_FINAL":
            g.away_score = g.home_score = None
        out.append(g)
    return out


def exhibition_aliases(games: list[Game]) -> dict[str, str]:
    """Non-NBA preseason opponents (London Lions, Maccabi, ...) so team matching still works."""
    out = {}
    for g in games:
        for abbr, name in ((g.away, g.away_name), (g.home, g.home_name)):
            if abbr not in teams.TEAMS:
                out[re.sub(r"[^a-z0-9]", "", name.lower())] = abbr
                out[re.sub(r"[^a-z0-9]", "", name.split()[-1].lower())] = abbr
                out[abbr.lower()] = abbr
    return out


def match_game(games: list[Game], t1: str | None, t2: str | None = None) -> Game | None:
    """The slate game featuring team t1 (and t2 when given). Inputs are canonical abbrs."""
    for g in games:
        pair = {g.away, g.home}
        if t1 in pair and (t2 is None or t2 in pair):
            return g
    return None


# ---------------------------------------------------------------- odds helpers

def american_to_prob(odds: float | int | str | None) -> float | None:
    if odds in (None, "", 0):
        return None
    o = float(str(odds).replace("+", ""))
    return 100 / (o + 100) if o > 0 else -o / (-o + 100)


def devig(p1: float | None, p2: float | None) -> tuple[float | None, float | None]:
    if p1 is None or p2 is None or p1 + p2 <= 0:
        return None, None
    return p1 / (p1 + p2), p2 / (p1 + p2)


# ---------------------------------------------------------------- pick record

def pick(g: Game, source: str, author: str, kind: str, market: str, side: str, *, line=None, prob=None,
         proj_home=None, proj_away=None, weight=None, note=None, url=None, captured: dt.datetime | None = None) -> dict:
    assert kind in KINDS and market in MARKETS and side in SIDES, (kind, market, side)
    if market == "total":
        assert side in ("over", "under")
    else:
        assert side in ("home", "away")
    captured = captured or now_utc()
    return {
        "event_id": g.event_id, "game_date": g.game_date, "season_type": g.season_type, "tip": g.tip,
        "away": g.away, "home": g.home,
        "source": source, "author": author.strip(), "kind": kind, "market": market, "side": side,
        "line": None if line is None else float(line),
        "prob": None if prob is None else round(float(prob), 4),
        "proj_home": proj_home, "proj_away": proj_away,
        "weight": weight, "note": note, "url": url,
        "captured_at": captured.isoformat(timespec="seconds"),
        "capture": "pre_tip" if captured < g.tip_dt() else "post_tip",
    }


def pick_key(p: dict) -> tuple:
    """Identity of a prediction: the latest pre-tip capture per key is the one that is graded."""
    return (p["event_id"], p["source"], p["author"], p["market"])
