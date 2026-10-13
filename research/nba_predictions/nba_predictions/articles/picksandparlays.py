"""Picks and Parlays free NBA predictions (https://picksandparlays.net/free-picks/nba/...).

Listing: the Google-news sitemap https://picksandparlays.net/reviews/news-sitemap.xml (one GET, ~3-10 KB, the last
~48 h of all sports with news:title and publication time; robots.txt disallows only cart / login / members /
search / query-tool paths). The NBA listing page /free-picks/nba is ~230 KB and is not used.

One free preview per game with a named writer (Eddie Kline, Kim Smith, Jeremy O'Quinn, Kyle Kargel, Ricky
Mackenzie ...); the slug names both teams and the game date:

    /free-picks/nba/atlanta-hawks-vs-brooklyn-nets-picks-and-prediction-for-friday-april-3-2026
    /free-picks/nba/sacramento-kings-vs-toronto-raptors-pick-prediction-for-tuesday-april-1-2026

Two pick styles, both read with common.picks_from:
  labelled  "Pick: Boston Celtics -16.5" · "Pick: Under 217.5" · "Final Score Prediction: Boston Celtics 112 –
            Milwaukee Bucks 98"
  prose     "... Take Atlanta to pummel Brooklyn ... Final Score Prediction, Atlanta Hawks win 125-103." ·
            "Expect the Rockets to cover the -13.5 spread at home. Final score prediction, Rockets win 124-108."
The prose forms are rewritten to labelled ones first ("Prediction: Atlanta Hawks 125-103", "Pick: Rockets -13.5").
Only the article body (after the byline, before the "Never Tried Picks and Parlays?" promo and the sidebar of
other sports' articles) is read. Paid capper picks are never fetched.
"""
from __future__ import annotations

import re
import urllib.error

from . import common as C
from .pickdawgz import city_names

SITE = "picksandparlays"
NAME = "Picks and Parlays"
SITEMAP = "https://picksandparlays.net/reviews/news-sitemap.xml"
_SKIP = re.compile(r"prop|parlay-|sgp|futures|win-total|draft|mvp", re.I)
_FINAL = re.compile(r"Final\s+score\s+prediction\s*[,:]\s*([^.\n]*?)\s+wins?\s+(\d{2,3})\s*[-–]\s*(\d{2,3})", re.I)
_COVER = re.compile(r"\b(?:take|expect|back|like)\s+(?:the\s+)?([A-Z][A-Za-z0-9.' ]{2,30}?)\s+to\s+cover(?:\s+the)?"
                    r"\s+([+-]\d{1,2}(?:\.5|\.0)?)", re.I)
_ENDS = ("Never Tried Picks and Parlays", "Popular Articles", "Table of content")


def candidates(xml: str, date, games) -> list[tuple[str, object]]:
    out = []
    for e in C.listing(xml):
        url = e["url"].strip()
        if "/free-picks/nba/" not in url or _SKIP.search(url):
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        g = C.game_for(slug, games) or C.game_for(e["title"] or "", games)
        if g and C.for_date(slug, e["published"], g, date, hours=36) and (url, g) not in out:
            out.append((url, g))
    return out


def _body(page: str) -> str:
    t = C.text(page)
    a = t.find("\nPublished ")
    t = t[a:] if a >= 0 else t
    ends = [i for i in (t.find(x) for x in _ENDS) if i > 0]
    return t[:min(ends)] if ends else t


def _labelled(body: str) -> str:
    """Prose picks -> labelled sentences common.pick_sentences reads."""
    body = _FINAL.sub(lambda m: f"Prediction: {m.group(1)} {m.group(2)}-{m.group(3)}", body)
    body = _COVER.sub(lambda m: f"Pick: {m.group(1)} {m.group(2)} spread;", body)
    return body


def parse(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = _labelled(city_names(_body(page), g))
    ps, used = C.picks_from(body, g, SITE, md.get("author"), url)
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
