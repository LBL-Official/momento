"""Sports Illustrated NBA prediction / preview articles (si.com/betting/... and the team sites si.com/nba/<team>/onsi/...).

Listing: the Google-News sitemap https://www.si.com/news-sitemap.xml (latest 1000 articles, all sports, ~2 days,
with headline, keywords and publication time; ~220 KB). Formats:

    /betting/cavaliers-vs-lakers-prediction-odds-and-best-nba-prop-bets-for-tuesday-march-31     one game (2025-26)
    /betting/nba-best-bets-today-predictions-prop-bets-for-knicks-lakers-...                     daily roundup
    /nba/hawks/onsi/hawks-vs-thunder-preview-how-to-watch-and-projected-starters-for-...         team-site preview

Paywall: si.com/betting articles declare isAccessibleForFree=false in their JSON-LD (Piano-gated premium
content). Their body is NOT parsed; the record keeps title, byline, times, URL, game and the page's own meta
description only (no picks). Free pages (team-site previews) are parsed with common.analyse. Post-game pieces
(grades, takeaways, recaps), injury notes and props-only pieces are not fetched.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from . import common as C

SITE = "si"
NAME = "Sports Illustrated"
SITEMAP = "https://www.si.com/news-sitemap.xml"
WANT = re.compile(r"(?<![a-z])(?:predictions?|preview|picks?|odds|best-bets?|spread|keys-to-(?:the-)?game|"
                  r"what-to-watch|things-to-know|everything-to-know|storylines)(?![a-z])", re.I)
SKIP = re.compile(r"(?<![a-z])(?:grades?|grading|takeaways|recap|winners?-and-losers|studs-and-duds|stood-out|"
                  r"injury|ruled-out|inactives|promo|bonus|code|mvp|futures|roster-cuts|draft|awards|win-totals?|"
                  r"standings|rankings?|season-predictions|power)(?![a-z])", re.I)
ROUNDUP = re.compile(r"^(?:nba-best-bets|best-nba-bets|nba-picks|nba-predictions|peters-points)", re.I)


def is_nba(e: dict) -> bool:
    u = e["url"]
    if "/nba/" in u:
        return True
    return "/betting/" in u and bool(re.search(r"(?<![a-z])nba(?![a-z])", u, re.I)
                                     or re.search(r"\bNBA\b", f"{e.get('title') or ''} {e.get('keywords') or ''}", re.I))


def candidates(entries: list[dict], date: dt.date, games) -> tuple[list[tuple], list[str]]:
    singles, roundups = [], []
    for e in entries:
        url = e["url"]
        slug = re.sub(r"-01[a-z0-9]{10}$", "", url.rstrip("/").rsplit("/", 1)[-1])   # drop SI's id suffix
        s = f"{slug} {e.get('title') or ''}"
        if not is_nba(e) or SKIP.search(slug) or not WANT.search(s):
            continue
        if ROUNDUP.search(slug):
            d = C.date_in(s, date)
            if (d if d is not None else any(C.pregame(e["published"], g, 30) for g in games)) and url not in roundups:
                roundups.append(url)
            continue
        g = C.game_for(s, games)
        if g and C.for_date(s, e["published"], g, date, hours=48) and (url, g) not in singles:
            singles.append((url, g))
    return singles, roundups


def single(f, url: str, g, page: str | None = None) -> dict | None:
    page = page if page is not None else f.get(url)
    if C.blocked(page):
        return None
    if C.paywalled(page):
        return C.article(g, SITE, url, C.meta(page), [], [])
    return C.analyse(f, g, SITE, url, page=page)


def roundup(page: str, url: str, games) -> list[dict]:
    """A free multi-game page -> one record per game section; a premium one -> nothing (no game is identifiable
    without reading the gated body)."""
    if C.blocked(page) or C.paywalled(page):
        return []
    md = C.meta(page)
    per = {}
    for g, head, lines in C.game_sections(C.text(page), games):
        per.setdefault(g.event_id, (g, []))[1].extend([head, *lines])
    out = []
    for g, lines in per.values():
        ps, used = C.picks_from("\n".join(lines), g, SITE, md.get("author"), url, note="article (daily roundup)")
        out.append(C.article(g, SITE, url, md, ps, used))
    return out


def find(f, date, games):
    if not games:
        return []
    singles, roundups = candidates(C.listing(f.get(SITEMAP)), date, games)
    out = []
    for url, g in singles:
        try:
            a = single(f, url, g)
        except urllib.error.HTTPError:
            continue
        if a:
            out.append(a)
    for url in roundups:
        try:
            out += roundup(f.get(url), url, games)
        except urllib.error.HTTPError:
            continue
    return out
