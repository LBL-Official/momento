"""Sports Chat Place NBA game predictions (https://sportschatplace.com/nba-picks/...).

Listing: the Google-news sitemap https://sportschatplace.com/news-sitemap.xml (one GET, ~15 KB, the last ~2 days across
sports with title + publication time). Every NBA game preview lives under /nba-picks/ and its slug names the teams and
the ET date as M-D-YY:

    /nba-picks/hawks-vs-knicks-prediction-4-6-26-nba-picks-today/
    /nba-picks/sacramento-kings-vs-la-clippers-prediction-4-5-26-nba-picks-today/

Each preview is written by one named handicapper (Randy Chambers, Peter Tran, ...) and ends with one stated free pick,
"Randy Chambers's Free Pick: Atlanta Hawks -2.5" (a spread, a total or a moneyline). Only that line is read; the
"The Line: ..." odds box, the trend bullets and the "Related Articles" teasers are not picks. PrizePicks / DFS / prop /
parlay posts are skipped. Premium picks (pickdawgz.com) are never fetched.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from ..core import pick
from . import common as C

SITE = "sportschatplace"
NAME = "Sports Chat Place"
SITEMAP = "https://sportschatplace.com/news-sitemap.xml"

_SKIP = re.compile(r"prizepicks|dfs|fanduel|draftkings|underdog|prop|parlay|futures|mvp|draft|odds-to-win|win-total",
                   re.I)
_SLUG_DATE = re.compile(r"-(\d{1,2})-(\d{1,2})-(\d{2})(?:-|/|$)")
_FREE_PICK = re.compile(r"^(?:.{0,60}?['’]s\s+)?Free\s+Pick\s*:\s*(.+)$", re.I | re.M)
_SUFFIX = re.compile(r"\s*\|\s*Sports Chat Place\s*$")


def candidates(xml: str, date: dt.date, games) -> list[tuple[str, object]]:
    """News sitemap -> [(url, game)] NBA previews of a slate game on `date`."""
    out = []
    for e in C.listing(xml):
        url = e["url"]
        if "/nba-picks/" not in url:
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if _SKIP.search(slug) or "prediction" not in slug:
            continue
        g = C.game_for(slug, games) or C.game_for(e["title"] or "", games)
        if not g:
            continue
        m = _SLUG_DATE.search(slug)
        if m:
            if (int(m.group(1)), int(m.group(2)), 2000 + int(m.group(3))) != (date.month, date.day, date.year):
                continue
        elif not C.for_date(slug + " " + (e["title"] or ""), e["published"], g, date, hours=48):
            continue
        if (url, g) not in out:
            out.append((url, g))
    return out


def parse(page: str, url: str, g) -> dict | None:
    """One preview page -> its article record (the free pick, when the page names its author)."""
    if C.blocked(page):
        return None
    md = C.meta(page)
    if md.get("title"):
        md["title"] = _SUFFIX.sub("", md["title"])
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = C.text(page)
    for stop in ("Need More?", "Related Articles", "Latest Picks"):
        i = body.find(stop)
        if i > 0:
            body = body[:i]
    author = md.get("author")
    picks, used = [], []
    if author:
        for m in _FREE_PICK.finditer(body):
            for b in C.split_bets(m.group(1)):
                p = C.bet_pick(b, g)
                if not p or any(x["market"] == p["market"] for x in picks):
                    continue
                picks.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                                  note="article free pick", url=url))
                used.append(m.group(0).strip())
    return C.article(g, SITE, url, md, picks, used)


def find(f, date: dt.date, games) -> list[dict]:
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
