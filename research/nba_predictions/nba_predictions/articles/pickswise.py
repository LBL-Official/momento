"""Pickswise NBA news / analysis articles about a slate game (the pick cards on /nba/picks/ are read by
sources/pickswise.py and are not repeated here).

Listing  https://www.pickswise.com/nba/news/sitemap/1/sitemap.xml: Google-news sitemap, newest ~30 NBA articles with
         <news:title> and <news:publication_date>. One GET.
Article  https://www.pickswise.com/nba/news/<slug>/ (Next.js page; JSON-LD NewsArticle carries headline, author,
         datePublished). Last season's per-game NBA articles were "<A> vs <B> Parlay Picks: Expert NBA Same Game
         Parlay at +656 odds", "<A> vs <B> First Basket Prediction & Best Bets ..." and "NBA Prop Bets Today: ...
         <A> vs <B> ... player props"; straight "<A> vs <B> Prediction / Picks" articles are parsed when they appear.
Kept: title (or slug) names both teams of one slate game, and the game is on `date`. The game date is taken from the
link the article page carries to its game page (/nba/games/<away>-<home>-nba-YYYY-MM-DD-HHMM, a UTC start time,
converted to the ET calendar date); without that link, from the publication date (ET) = `date` or the day before.
Promo / bonus-code pages are dropped. One GET per kept article.
Picks: parlay / SGP / player-prop / first-basket articles carry no straight full-game pick (their legs are parlay legs
or props), so they are recorded with picks=[]; other articles go through common.picks_from (author = byline).
Preseason 2026: Pickswise publishes no NBA preseason articles (sitemap's newest NBA article is from June) -> [].
"""
from __future__ import annotations

import datetime as dt
import html
import re
import urllib.error

from ..core import ET
from . import common

SITE = "pickswise"
NAME = "Pickswise articles"
LISTING = "https://www.pickswise.com/nba/news/sitemap/1/sitemap.xml"
MAX_ARTICLES = 30

_URL = re.compile(r"<url>\s*<loc>\s*(https://www\.pickswise\.com/nba/news/([a-z0-9-]+)/?)\s*</loc>(.*?)</url>", re.S)
_PUB = re.compile(r"<news:publication_date>\s*([^<\s]+)\s*</news:publication_date>")
_TITLE = re.compile(r"<news:title>\s*(.*?)\s*</news:title>", re.S)
_SKIP = re.compile(r"bonus|promo|code|odds-boost|futures|mvp|rookie|championship-odds|to-win-the-nba")
_NO_STRAIGHT = re.compile(r"parlay|sgp|same-game|prop|first-basket|first-scorer|player")
_GAME_LINK = re.compile(r"/nba/games/[a-z0-9-]+?-nba-(\d{4})-(\d{2})-(\d{2})(?:-(\d{2})(\d{2}))?")
_CANON = re.compile(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', re.I)


def candidates(sitemap: str, date: dt.date, games) -> list[tuple[str, object, dt.date | None]]:
    """(url, game, publication ET date) for slate-game articles published on `date` or the day before."""
    out = []
    for url, slug, rest in _URL.findall(sitemap):
        if _SKIP.search(slug):
            continue
        t = _TITLE.search(rest)
        title = html.unescape(t.group(1)) if t else ""
        g = common.game_for(title, games) or common.game_for(slug, games)
        if not g:
            continue
        p = _PUB.search(rest)
        pub = common.parse_time(p.group(1)) if p else None
        pd = pub.astimezone(ET).date() if pub else None
        if pd is not None and pd not in (date, date - dt.timedelta(days=1)):
            continue
        out.append((url, g, pd))
    return out[:MAX_ARTICLES]


def game_date(page: str) -> dt.date | None:
    """ET date of the game page the article links to (slug time is UTC), or None."""
    m = _GAME_LINK.search(page)
    if not m:
        return None
    y, mo, d, hh, mm = m.groups()
    t = dt.datetime(int(y), int(mo), int(d), int(hh or 12), int(mm or 0), tzinfo=dt.timezone.utc)
    return t.astimezone(ET).date() if hh else t.date()


def parse(page: str, url: str, g, date: dt.date, pub_date: dt.date | None = None) -> dict | None:
    if common.blocked(page):
        return None
    gd = game_date(page)
    if gd is not None and gd != date:
        return None                                     # about the same matchup on another day
    if gd is None and pub_date is None:
        return None
    m = _CANON.search(page)
    if m and m.group(1).startswith("https://www.pickswise.com/"):
        url = m.group(1)
    if _NO_STRAIGHT.search(url.rstrip("/").rsplit("/", 1)[-1]):
        md = common.meta(page)
        return common.article(g, SITE, url, md, [], [])
    md = common.meta(page)
    ps, used = common.picks_from(common.text(body_of(page)), g, SITE, md.get("author"), url)
    return common.article(g, SITE, url, md, ps, used)


def body_of(page: str) -> str:
    """The article text block (up to the related-cards grid), so sidebar / related headlines are not read."""
    i = page.find("text-title-2 text-primary-blue-dark leading-relaxed")
    if i < 0:
        return page
    j = page.find("grid-cols-1 sm:grid-cols-3", i)
    return page[page.rfind("<", 0, i): j if j > 0 else len(page)]


def find(f, date, games):
    if not games:
        return []
    out = []
    for url, g, pd in candidates(f.get(LISTING), date, games):
        try:
            page = f.get(url)
        except (urllib.error.URLError, OSError):        # HTTPError (401/403/404/429) included: skip, no retry
            continue
        a = parse(page, url, g, date, pd)
        if a:
            out.append(a)
    return out
