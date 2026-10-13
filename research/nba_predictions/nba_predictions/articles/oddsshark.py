"""Odds Shark NBA expert-pick articles.

Status (checked 2026-10-12): Odds Shark has been folded into Covers. Every www.oddsshark.com URL 301-redirects to
covers.com (/ -> /oddsshark, /nba -> /nba, /nba/picks and every old article -> /picks/nba), sitemap.xml returns 410,
and no new Odds Shark articles are published; former Odds Shark writers' previews now appear on covers.com and are
picked up by articles/covers.py. So on the live site find() returns [] (it never parses the Covers page here,
which would double-count covers.art).
To stay cheap it first GETs www.oddsshark.com/sitemap.xml (410 Gone now -> return [] after one tiny request); only if
that answers does it read the listing, and a listing that resolves to covers.com also returns [].

The legacy format is still parsed in case the site comes back (or for offline re-runs of old raw pages):
Listing  https://www.oddsshark.com/nba/picks : links /nba/<team>-<team>-picks-odds-[game-N-]<month>-<D>-<YYYY>
Article  JSON-LD NewsArticle (headline, author Person, datePublished) + the pick box
         <h2>Celtics vs. Knicks Expert Pick Tonight</h2><h3>New York Knicks -4.5 (-114)</h3>
         -> core.pick(source="oddsshark.art", kind=expert, author=byline). The "Prop Tonight" box is a player prop
         and is skipped. If the box is missing, common.picks_from reads the body sentences instead.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from ..core import pick
from . import common

SITE = "oddsshark"
NAME = "Odds Shark articles"
LISTING = "https://www.oddsshark.com/nba/picks"
BASE = "https://www.oddsshark.com"
PROBE = BASE + "/sitemap.xml"                       # 410 since the merger; avoids downloading the ~1 MB Covers page
MAX_ARTICLES = 30

_MONTHS = {m: i + 1 for i, m in enumerate("january february march april may june july august september october "
                                           "november december".split())}
_HREF = re.compile(r'href="(?:https?://www\.oddsshark\.com)?(/nba/([a-z0-9-]+-picks-odds-[a-z0-9-]+))"')
_DATE = re.compile(r"-(january|february|march|april|may|june|july|august|september|october|november|december)"
                   r"-(\d{1,2})-(20\d\d)$")
_BOX = re.compile(r"<h2[^>]*>([^<]*Expert Pick[^<]*)</h2>\s*<h3[^>]*>(.*?)</h3>", re.S | re.I)
_CANON = re.compile(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', re.I)


def redirected(page: str) -> bool:
    """True when the request ended on covers.com (the 301 every Odds Shark URL now returns)."""
    m = _CANON.search(page) or re.search(r'<meta[^>]+property="og:url"[^>]+content="([^"]+)"', page, re.I)
    return bool(m and "covers.com" in m.group(1))


def candidates(listing: str, date: dt.date, games) -> list[tuple[str, object]]:
    out, seen = [], set()
    for path, slug in _HREF.findall(listing):
        m = _DATE.search(slug)
        if not m or path in seen:
            continue
        try:
            d = dt.date(int(m.group(3)), _MONTHS[m.group(1)], int(m.group(2)))
        except ValueError:
            continue
        if d != date or re.search(r"prop|parlay|same-game|race-to|points-rebounds", slug):
            continue
        g = common.game_for(slug.split("-picks-odds-")[0], games)
        if g:
            seen.add(path)
            out.append((BASE + path, g))
    return out[:MAX_ARTICLES]


def parse(page: str, url: str, g) -> dict | None:
    if common.blocked(page) or redirected(page):
        return None
    md = common.meta(page)
    m = _CANON.search(page)
    if m and m.group(1).startswith(BASE):
        url = m.group(1)
    author = md.get("author")
    picks, lines = [], []
    for head, box in _BOX.findall(page):
        line = common.text(box).replace("\n", " ")
        p = common.parse_pick("Pick: " + line, g) if author else None
        if p and not any(x["market"] == p["market"] for x in picks):
            picks.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                              note="article pick box", url=url))
            lines.append(f"{common.text(head)}: {line}")
    if not picks:
        picks, lines = common.picks_from(common.text(page), g, SITE, author, url)
    return common.article(g, SITE, url, md, picks, lines)


def find(f, date, games):
    if not games:
        return []
    try:
        f.get(PROBE)                                    # tiny: 410 Gone since the move to Covers
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            return []                                   # site folded into Covers: nothing of its own to read
        raise
    listing = f.get(LISTING)
    if redirected(listing):
        return []                                       # site folded into Covers: nothing of its own to read
    out = []
    for url, g in candidates(listing, date, games):
        try:
            page = f.get(url)
        except (urllib.error.URLError, OSError):        # HTTPError (401/403/404/410/429) included: skip
            continue
        a = parse(page, url, g)
        if a:
            out.append(a)
    return out
