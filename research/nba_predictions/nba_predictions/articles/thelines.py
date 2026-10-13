"""The Lines NBA picks / prediction articles (https://www.thelines.com/nba/...).

Listing: the Yoast news sitemap https://www.thelines.com/news-sitemap.xml (one GET, ~2 KB, the last ~2 days of posts
across sports with news:title and publication time). Two NBA families carry a named writer and a stated pick:

    /nba/picks/boston-celtics-vs-new-york-knicks-odds-picks-predictions/     (Chris Kubala; no date in the slug)
        ... "Our Prediction: Knicks -3.5 (DraftKings, -110)"
    /nba/match-ups/cle-at-orl-03-11-2026/                                     (John Carlo Villaruel; date in the slug)
        title "Cleveland Cavaliers vs Orlando Magic Odds, Spread and Prediction"
        ... "The best bet for this game is Cleveland -2.5, with a projected final score of Cleveland 116, Orlando 115."

The match-up slugs use team abbreviations, so the game is matched on the sitemap title. A slug date (03-11-2026,
oct-12) must be the slate date; without one the article must be published in the 36 h before tip. The match-up
sentence is rewritten into the parser's labels ("Best bet: Cleveland -2.5." / "Projected score: Cleveland 116,
Orlando 115") and a bare city ("Cleveland") is read as that game's team. The templated
/nba/match-ups/MM-DD-YYYY-xxx-at-yyy/ pages of the separate nba-match-ups sitemap have no byline and no pick; they
are not in the news sitemap and are not fetched. Player-prop / parlay / futures posts are skipped. A daily
multi-game post, if one appears, is split per game with common.game_sections.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from .. import teams
from . import common as C

SITE = "thelines"
NAME = "The Lines"
SITEMAP = "https://www.thelines.com/news-sitemap.xml"

_NBA = re.compile(r"thelines\.com/nba/(?:picks|match-ups?|news|predictions?)/", re.I)
_SKIP = re.compile(r"player-prop|props|parlay|sgp|futures|mvp|rookie|award|draft|odds-to-win|win-total|"
                   r"championship|promo|bonus|first-basket|dfs", re.I)
_WANT = re.compile(r"pick|predict|best-bet|match-up|odds|preview", re.I)
_ROUNDUP = re.compile(r"\b(best bets|picks today|nba picks|predictions today)\b", re.I)
_MDY = re.compile(r"(?<!\d)(\d{2})-(\d{2})(?:-(20\d\d))?(?!\d)")
_BEST = re.compile(r"\b(?:the\s+)?best\s+bet\s+(?:for|in)\s+(?:this|the|tonight'?s?)\s+(?:game|matchup)\s+is\s+", re.I)
_PROJ = re.compile(r",?\s*(?:(?:with|and)\s+(?:a|the)\s+)?(?:projected|predicted)\s+(?:final\s+)?(?:score|outcome)\s+"
                   r"(?:of|is)\s+", re.I)


def _slug_date(slug: str, date: dt.date) -> bool | None:
    """True/False when the slug names a calendar day (03-11-2026, 03-07-min-vs-orl, for-oct-12), None when none."""
    m = _MDY.search(slug)
    if m and 1 <= int(m.group(1)) <= 12 and 1 <= int(m.group(2)) <= 31:
        return (int(m.group(1)), int(m.group(2))) == (date.month, date.day)
    return C.date_in(slug, date)


def candidates(xml: str, date: dt.date, games) -> tuple[list[tuple], list[str]]:
    """News sitemap -> ([(url, game)] single-game articles for `date`, [url] multi-game posts for `date`)."""
    singles, roundups = [], []
    for e in C.listing(xml):
        url, title = e["url"], e["title"] or ""
        if not _NBA.search(url) or _SKIP.search(url) or _SKIP.search(title):
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if not (_WANT.search(slug) or _WANT.search(title)):
            continue
        named = _slug_date(slug, date)
        if named is None:
            named = C.date_in(title, date)
        g = C.game_for(title, games) or C.game_for(slug, games)
        if g is None:
            if named and _ROUNDUP.search(title):
                roundups.append(url)
            continue
        if named is False or (named is None and not C.pregame(e["published"], g, hours=36)):
            continue
        singles.append((url, g))
    return singles, roundups


def _expand_cities(s: str, g) -> str:
    """ "Cleveland -2.5" -> "Cleveland Cavaliers -2.5" for this game's two teams (an LA city only when unambiguous).
    A city followed by a capitalised word ("Cleveland Cavaliers", "Los Angeles Clippers") is left as it is."""
    for ab in (g.away, g.home):
        if ab not in teams.TEAMS:
            continue
        city, nick, _ = teams.TEAMS[ab]
        cities = {city} | ({"Los Angeles", "L.A.", "LA"} if city.startswith("LA ") else set())
        if city.startswith("LA ") and g.away in ("LAL", "LAC") and g.home in ("LAL", "LAC"):
            continue
        for c in cities:
            s = re.sub(r"(?<![A-Za-z.])" + re.escape(c) + r"(?![A-Za-z])(?!\s+[A-Z0-9][A-Za-z])",
                       f"{city if not city.startswith('LA ') else 'Los Angeles'} {nick}", s)
    return s


def _body(page: str) -> str:
    body = C.text(page)
    cut = body.find("Related News")
    body = body[:cut] if cut > 0 else body
    body = _BEST.sub("Best bet: ", body)
    body = _PROJ.sub("\nProjected score: ", body)
    return re.sub(r"(\d)\.(?=\s|$)", r"\1", body)    # "Cleveland -2.5." -> "Cleveland -2.5" (a full stop is no decimal)


def parse(page: str, url: str, g) -> dict | None:
    """One single-game article page -> article record (picks from the stated prediction / best bet)."""
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    ps, used = C.picks_from(_expand_cities(_body(page), g), g, SITE, md.get("author"), url)
    return C.article(g, SITE, url, md, ps, used)


def roundup(page: str, url: str, games) -> list[dict]:
    if C.blocked(page):
        return []
    md = C.meta(page)
    body = "" if C.paywalled(page) else _body(page)
    per: dict[str, tuple] = {}
    for g, head, lines in C.game_sections(body, games):
        per.setdefault(g.event_id, (g, []))[1].extend([head, *lines])
    out = []
    for g, lines in per.values():
        ps, used = C.picks_from(_expand_cities("\n".join(lines), g), g, SITE, md.get("author"), url,
                                note="article (daily roundup)")
        out.append(C.article(g, SITE, url, md, ps, used))
    return out


def find(f, date, games):
    if not games:
        return []
    singles, roundups = candidates(f.get(SITEMAP), date, games)
    out = []
    for url, g in singles:
        try:
            a = parse(f.get(url), url, g)
        except (urllib.error.URLError, TimeoutError):
            continue
        if a:
            out.append(a)
    for url in roundups:
        try:
            out += roundup(f.get(url), url, games)
        except (urllib.error.URLError, TimeoutError):
            continue
    return out
