"""Action Network NBA prediction articles (https://www.actionnetwork.com/nba/...).

Listing: the WordPress monthly post sitemap https://www.actionnetwork.com/sitemap-pt-post-YYYY-MM.xml (all sports,
~25-45 KB; the previous month too when the slate is on the 1st-2nd). Every NBA game preview's slug names the teams
and the ET date:

    /nba/spurs-vs-jazz-prediction-pick-odds-for-nba-preseason-on-monday-october-12          (preseason)
    /nba/new-york-knicks-vs-golden-state-warriors-prediction-pick-odds-thursday-january-15  (regular season)
    /nba/nba-picks-props-odds-predictions-for-wednesday-january-14                          (daily roundup)

A single-game preview is read with common.analyse ("Pick: Under 227.5 (-110)" in the free body; a player-prop pick is
skipped by the parser). The daily roundup carries one h2 per game ("Cavaliers vs. 76ers") and a "Pick: ..." under it;
it is split with common.game_sections so each game gets only its own pick. Player-prop-only articles are not fetched.
PRO-only content is never fetched or unlocked: only what the free page shows is parsed.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from . import common as C

SITE = "actionnet"
NAME = "Action Network"
SITEMAP = "https://www.actionnetwork.com/sitemap-pt-post-{y}-{m:02d}.xml"
ROUNDUP = re.compile(r"/nba/nba-(?:picks|best-bets|predictions)[a-z-]*-(?:for-)?", re.I)
SKIP = re.compile(r"player-prop|prop-pick|props-for|sgp|same-game-parlay|futures|-season$|draft", re.I)


def _months(date: dt.date) -> list[tuple[int, int]]:
    out = [(date.year, date.month)]
    if date.day <= 2:
        prev = date.replace(day=1) - dt.timedelta(days=1)
        out.append((prev.year, prev.month))
    return out


def candidates(xml: str, date: dt.date, games) -> tuple[list[tuple], list[str]]:
    """Sitemap -> ([(url, game)] single-game previews for `date`, [url] daily roundups for `date`)."""
    singles, roundups = [], []
    for e in C.listing(xml):
        url = e["url"].rstrip("/")
        if "/nba/" not in url or SKIP.search(url):
            continue
        slug = url.rsplit("/", 1)[-1]
        if ROUNDUP.search(url):
            if C.date_in(slug, date):
                roundups.append(url)
            continue
        if not re.search(r"predict|pick|odds|preview|best-bet", slug):
            continue
        g = C.game_for(slug, games)
        if g and C.for_date(slug, e["published"], g, date, hours=48):
            singles.append((url, g))
    return singles, roundups


def roundup(page: str, url: str, games) -> list[dict]:
    """One daily roundup page -> an article record per slate game it has a section for (picks from that section)."""
    if C.blocked(page):
        return []
    md = C.meta(page)
    body = C.text(page) if not C.paywalled(page) else ""
    out, per = [], {}
    for g, head, lines in C.game_sections(body, games):
        per.setdefault(g.event_id, (g, []))[1].extend([head, *lines])
    for g, lines in per.values():
        ps, used = C.picks_from("\n".join(lines), g, SITE, md.get("author"), url, note="article (daily roundup)")
        out.append(C.article(g, SITE, url, md, ps, used))
    return out


def single(f, url: str, g, page: str | None = None) -> dict | None:
    page = page if page is not None else f.get(url)
    if C.blocked(page):
        return None
    if C.paywalled(page):
        return C.article(g, SITE, url, C.meta(page), [], [])
    return C.analyse(f, g, SITE, url, page=page)


def find(f, date, games):
    if not games:
        return []
    singles, roundups = [], []
    for y, m in _months(date):
        try:
            s, r = candidates(f.get(SITEMAP.format(y=y, m=m)), date, games)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue
            raise
        singles += [x for x in s if x not in singles]
        roundups += [x for x in r if x not in roundups]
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
