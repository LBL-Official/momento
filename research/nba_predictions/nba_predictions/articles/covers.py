"""Covers.com NBA prediction / picks articles (written previews, not the covers.com/picks/nba card grid that
sources/covers.py already reads).

Listing  https://www.covers.com/editorial-sitemap.xml: one GET, every editorial URL of the last ~7 days with lastmod.
         (news-sitemap.xml is a ~2-day subset of the same URLs, so it adds nothing.)
Articles https://www.covers.com/nba/<slug>, two shapes:
  * single game (regular season / playoffs), e.g.
      /nba/76ers-vs-pacers-prediction-picks-best-bets-sgp-friday-4-10-2026
    Slug = "<team>-vs-<team>-prediction-picks-..." + game date (M-D-YYYY, or month-name-D-YYYY). Pick line in the
    body: "<A> vs <B> best bet: Pacers +15 (-110)" (an <h3> under the "prediction" <h2>); parsed with
    common.picks_from (one pick per market, SGP / props skipped).
  * slate roundup (preseason), e.g. /nba/preseason-moneyline-predictions-picks-sunday-oct-11-2026
    One <h3> per game: "Magic vs Cavaliers: <logo> Cavaliers" = a moneyline pick for the named team. One article
    record per slate game it covers (same URL, different event_id).
Kept: /nba/ URLs whose slug says prediction / picks / best bets / preview, dated `date` by the slug (or, when the slug
has no date, by lastmod on `date` or the day before). Dropped: props, prediction-market win-probability pages,
promos, futures / awards. Byline = JSON-LD author (a ProfilePage -> Person). Body for picks = the
`cmg_editorial_article_text` block up to the affiliate disclosure (so sidebar headlines are not read).
Preseason 2026: roundups only (Oct 6-11 seen); single-game previews start with the regular season (Oct 20).
"""
from __future__ import annotations

import datetime as dt
import html
import re
import urllib.error

from ..core import ET, pick
from . import common

SITE = "covers"
NAME = "Covers.com articles"
LISTING = "https://www.covers.com/editorial-sitemap.xml"
MAX_ARTICLES = 40

_URL = re.compile(r"<url>\s*<loc>\s*(https://www\.covers\.com/nba/([a-z0-9-]+))\s*</loc>\s*"
                  r"(?:<lastmod>\s*([^<\s]+)\s*</lastmod>)?", re.S)
_MONTHS = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
_WANT = re.compile(r"predict|picks?(?:-|$)|best-bets?|preview")
_SKIP = re.compile(r"prop|win-probability|prediction-markets?|promo|futures|mvp|rookie-of|award|draft|odds-tracker|"
                   r"championship|finals-odds|season-win")
_CANON = re.compile(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', re.I)
_H = re.compile(r"<h([23])[^>]*>(.*?)</h\1>", re.S | re.I)


def slug_date(slug: str, year: int) -> dt.date | None:
    """Game date stated in a slug: '...-4-10-2026', '...-4-03-2026', '...-oct-11-2026', '...-april-19-2026',
    '...-oct-12' (year assumed)."""
    for m in re.finditer(r"(?<![0-9])(\d{1,2})-(\d{1,2})-(20\d\d)(?![0-9])", slug):
        try:
            return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
        except ValueError:
            pass
    m = re.search(r"(?<![a-z])(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*-(\d{1,2})(?:-(20\d\d))?(?![0-9])",
                  slug)
    if m:
        try:
            return dt.date(int(m.group(3) or year), _MONTHS[m.group(1)], int(m.group(2)))
        except ValueError:
            pass
    return None


def candidates(sitemap: str, date: dt.date, games) -> list[tuple[str, object]]:
    """(url, game or None) for the articles about `date`: a game when the slug names one, None for a roundup."""
    out = []
    for url, slug, lastmod in _URL.findall(sitemap):
        if not _WANT.search(slug) or _SKIP.search(slug):
            continue
        d = slug_date(slug, date.year)
        if d is None:
            lm = common.parse_time(html.unescape(lastmod)) if lastmod else None
            if not lm or lm.astimezone(ET).date() not in (date, date - dt.timedelta(days=1)):
                continue
        elif d != date:
            continue
        g = common.game_for(slug, games) if "-vs-" in slug else None
        if g is None and "-vs-" in slug:
            continue                                   # a single-game article about a game not on this slate
        out.append((url, g))
    return out[:MAX_ARTICLES]


def body_of(page: str) -> str:
    i = page.find("cmg_editorial_article_text")
    if i < 0:
        return page
    j = page.find("Affiliate Disclosure", i)
    return page[page.rfind("<", 0, i): j if j > 0 else len(page)]


def roundup_picks(body: str, games, author: str | None, url: str, moneyline_only: bool):
    """Roundup -> {event_id: (game, [picks], [lines])} from '<A> vs <B>: <pick>' headings and their sections."""
    heads = list(_H.finditer(body))
    out = {}
    for i, h in enumerate(heads):
        head = common.text(re.sub(r"<img[^>]*>", " ", h.group(2))).replace("\n", " ")
        g = common.game_for(head.split(":")[0], games)
        if not g or g.event_id in out:
            continue
        sec = body[h.end(): heads[i + 1].start() if i + 1 < len(heads) else len(body)]
        picks, lines = [], []
        if author and ":" in head:
            after = head.split(":", 1)[1].strip()
            p = common.parse_pick("Pick: " + after, g)
            named = common.teams_in(after, [g])
            if p is None and moneyline_only and len(named) == 1 and not re.search(r"\d", after):
                p = {"market": "moneyline", "side": g.side_of(named[0]), "line": None}
            if p:
                picks.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                                  note="article (slate roundup)", url=url))
                lines.append(head)
        if author and not picks:
            ps, used = common.picks_from(common.text(sec), g, SITE, author, url, note="article (slate roundup)")
            picks, lines = ps, used
        out[g.event_id] = (g, picks, lines)
    return out


def parse(page: str, url: str, g, games) -> list[dict]:
    """One fetched article page -> article records (one per slate game it is about)."""
    if common.blocked(page):
        return []
    md = common.meta(page)
    m = _CANON.search(page)
    if m and m.group(1).startswith("https://www.covers.com/"):
        url = m.group(1)
    body = body_of(page)
    author = md.get("author")
    if g is not None:
        ps, used = common.picks_from(common.text(body), g, SITE, author, url)
        return [common.article(g, SITE, url, md, ps, used)]
    ml = "moneyline" in url
    return [common.article(gg, SITE, url, md, ps, lines)
            for gg, ps, lines in roundup_picks(body, games, author, url, ml).values()]


def find(f, date, games):
    if not games:
        return []
    sm = f.get(LISTING)
    out = []
    for url, g in candidates(sm, date, games):
        try:
            page = f.get(url)
        except urllib.error.HTTPError:
            continue                                   # 401/403/404/429: skip, never retry around it
        except (urllib.error.URLError, OSError):
            continue
        out += parse(page, url, g, games)
    return out
