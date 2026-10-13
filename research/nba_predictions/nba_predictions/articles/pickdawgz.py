"""Pickdawgz NBA predictions (https://pickdawgz.com/nba-picks/...).

Listing: the Google-news sitemap https://pickdawgz.com/news-sitemap.xml (one GET, ~10 KB, the last ~48 h of all
sports with news:title and publication time; robots.txt allows everything but cart / admin paths).

One free preview per game with a named writer (Randy Chambers, Peter Tran ...); the slug names the teams and the
game date as M-D-YYYY, since March 2026 also as YYYY-MM-DD:

    /nba-picks/new-york-knicks-vs-san-antonio-spurs-prediction-6-13-2026-todays-nba-picks/
    /nba-picks/atlanta-hawks-vs-milwaukee-bucks-prediction-3-4-2026-todays-nba-picks-2026-03-04/

The pick is one labelled line, "Randy Chambers's Pick: Atlanta Hawks +1.5" / "Peter Tran's Pick: Dallas +8.5".
Writers often name a team by its city only ("Dallas", "New York"), so city-only mentions of the game's two teams
are expanded to the full name before common.picks_from reads the body.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from .. import teams
from . import common as C

SITE = "pickdawgz"
NAME = "Pickdawgz"
SITEMAP = "https://pickdawgz.com/news-sitemap.xml"
_SKIP = re.compile(r"prop|parlay|sgp|futures|win-total|draft|mvp", re.I)
_MDY = re.compile(r"(?<!\d)(\d{1,2})-(\d{1,2})-(20\d\d)(?!\d)")
_LA = ("Los Angeles", "L.A.", "LA")


def slug_date(slug: str) -> dt.date | None:
    """ "...-prediction-6-13-2026-todays-nba-picks" / "...-2026-03-04" -> the game date."""
    m = C._ISO_RE.search(slug)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = _MDY.search(slug)
    if m:
        try:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            return None
    return None


def city_names(s: str, g) -> str:
    """Expand a city-only mention of one of g's teams ("Dallas +8.5", "Take Atlanta to win") to the full team name,
    so common's parser (which names teams by nickname) reads it. A city both teams share (two LA teams) is left."""
    cities = {}
    for ab in (g.away, g.home):
        if ab not in teams.TEAMS:
            continue
        city, nick, _ = teams.TEAMS[ab]
        names = _LA if ab in ("LAL", "LAC") else (city,)
        for c in names:
            cities.setdefault(c, []).append((ab, nick))
    for c, abs_ in cities.items():
        if len(abs_) != 1:
            continue
        ab, nick = abs_[0]
        full = (g.home_name if ab == g.home else g.away_name)
        s = re.sub(r"(?<![A-Za-z.])" + re.escape(c) + r"(?![A-Za-z])(?!\.?\s+(?:" + re.escape(nick) + r"|" +
                   re.escape(full.split()[-1]) + r"))", full, s)
    return s


def candidates(xml: str, date: dt.date, games) -> list[tuple[str, object]]:
    out = []
    for e in C.listing(xml):
        url = e["url"].strip()
        if "/nba-picks/" not in url or _SKIP.search(url):
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        g = C.game_for(slug, games) or C.game_for(e["title"] or "", games)
        if not g:
            continue
        d = slug_date(slug)
        if (d == date) if d else C.pregame(e["published"], g, 36):
            if (url, g) not in out:
                out.append((url, g))
    return out


def parse(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = C.text(page)
    for stop in ("Related Posts", "Related Articles", "More NBA Picks"):
        cut = body.find(stop)
        if cut > 0:
            body = body[:cut]
    body = "\n".join(ln for ln in body.split("\n") if not ln.rstrip().endswith("Pick Dawgz"))  # the <title> line
    ps, used = C.picks_from(city_names(body, g), g, SITE, md.get("author"), url)
    return C.article(g, SITE, url, md, ps, used)


def find(f, date, games):
    if not games:
        return []
    out = []
    for url, g in candidates(f.get(SITEMAP), date, games):
        try:
            a = parse(f.get(url), url, g)
        except (urllib.error.URLError, TimeoutError):
            continue
        if a:
            out.append(a)
    return out
