"""Yahoo Sports NBA prediction / preview articles (sports.yahoo.com/articles/... and /nba/article/...).

Listing: the NBA RSS feed https://sports.yahoo.com/nba/rss/ (latest 50 NBA items, ~18 h, with headline, publication
time and the content provider in <source>). Yahoo's news sitemap covers only ~5 h of all sports and its daily
sitemaps are ~4 MB without headlines, so the feed is the cheap listing; run the slate on game day to catch it.

Yahoo hosts its own pieces (provider "Yahoo Sports") and syndicated ones (SB Nation game previews, Covers
"X vs Y Prediction, Picks & Odds", ...). Their slugs are truncated ("knicks-vs-warriors-prediction-picks-204400170"),
so the headline is matched. A syndicated copy from a site that has its own article module here (Covers, Action
Network, CBS, SI, Pickswise, OddsShark, Dimers, FanDuel Research, BettingPros, Doc's Sports) is skipped so the same
author is not counted twice. Picks: common.analyse on the free page; the provider goes in the pick note.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from . import common as C

SITE = "yahoo"
NAME = "Yahoo Sports"
FEED = "https://sports.yahoo.com/nba/rss/"
WANT = re.compile(r"\b(?:predictions?|preview|picks?|odds|best bets?|betting|spread|keys to the game)\b", re.I)
SKIP = re.compile(r"\b(?:grades?|takeaways|recap|report card|winners and losers|injury|ruled out|promo|bonus code|"
                  r"mvp|futures|draft|awards|season predictions|power rankings|bold predictions|photos|watch:)\b|"
                  r"\b\d{2,3}[,-]\s?\d{2,3}\b", re.I)
DUP_PROVIDERS = re.compile(r"covers|action network|cbs sports|sports illustrated|^si$|pickswise|oddsshark|dimers|"
                           r"fanduel|bettingpros|doc'?s sports", re.I)


def candidates(entries: list[dict], date: dt.date, games) -> list[tuple[str, object, str]]:
    """Feed items -> [(url, game, provider)] pregame prediction / preview pieces about one `date` game."""
    out = []
    for e in entries:
        title = e.get("title") or ""
        prov = e.get("source") or ""
        if not WANT.search(title) or SKIP.search(title) or DUP_PROVIDERS.search(prov):
            continue
        g = C.game_for(title, games)
        if g and C.for_date(title, e["published"], g, date, hours=36) and all(u != e["url"] for u, _, _ in out):
            out.append((e["url"], g, prov))
    return out


def provider(page: str) -> str | None:
    """The content provider named in the page's JSON-LD (e.g. "SB Nation", "COVERS", "Yahoo Sports")."""
    for it in C._ld_items(page):
        p = it.get("provider")
        if isinstance(p, dict) and p.get("name"):
            return str(p["name"])
    return None


def single(f, url: str, g, prov: str = "", page: str | None = None) -> dict | None:
    page = page if page is not None else f.get(url)
    if C.blocked(page):
        return None
    prov = provider(page) or prov
    if prov and DUP_PROVIDERS.search(prov):
        return None
    if C.paywalled(page):
        return C.article(g, SITE, url, C.meta(page), [], [])
    return C.analyse(f, g, SITE, url, page=page, note=f"article via {prov}" if prov else None)


def find(f, date, games):
    if not games:
        return []
    out = []
    for url, g, prov in candidates(C.listing(f.get(FEED)), date, games):
        try:
            a = single(f, url, g, prov)
        except urllib.error.HTTPError:
            continue
        if a:
            out.append(a)
    return out
