"""VSiN free NBA best-bets articles (https://vsin.com/nba/...).

Listing: the Yoast news sitemap https://vsin.com/news-sitemap.xml (one GET, ~13 KB, the last ~2 days across sports
with title + publication time). /wp-json/ is disallowed by robots.txt and is not used.

Article families (free, named byline):
  nba-picks-predictions-today-<mon>-<d>-best-bets-on-sides-totals/  daily column (Zachary Cohen), 2025-26 regular season
  nba-predictions-today-<month>-<d>-best-bets-on-sides-totals/      same column, later slug
      "NBA Best Bets Today – Tuesday, January 13" then, per bet, the bet line above its game line:
          Bucks -3.5 (-108) vs. Timberwolves
          Timberwolves at Bucks – 8:00 pm ET
      The "Additional / Added Plays" tail (parlays, props, teasers, futures) is not read.
  <a>-vs-<b>-picks-...  /  ...-<a>-vs-<b>-prediction...             one game; its "Best Bet: ..." line (props skipped)
Steve Makinen's trend reports ("Trend Match (PLAY): ...") are system qualifiers that often back both sides, not a
writer's pick, and player-prop columns are not game picks: both are skipped. VSiN Pro picks are never fetched; a page
that declares its body not free is kept as metadata only.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from ..core import pick
from . import common as C

SITE = "vsin"
NAME = "VSiN"
SITEMAP = "https://vsin.com/news-sitemap.xml"

_DAILY = re.compile(r"nba-(?:picks-)?predictions-today-", re.I)
_SKIP = re.compile(r"player-prop|props|makinen|betting-trends|betting-splits|systems|futures|odds-to-win|mvp|"
                   r"rookie|draft|award|win-total|championship|series-preview|parlay|first-basket|dfs", re.I)
_GAME_LINE = re.compile(r"^(.{3,60}?)\s+(?:at|vs\.?|@)\s+(.{3,60}?)\s+[–—-]\s+\d{1,2}(?::\d\d)?\s*[ap]\.?m\.?\b", re.I)
_TAIL = re.compile(r"^(?:Additional|Added)\b", re.I)
_END = re.compile(r"^_{5,}|^\d{4}-\d{2}\s+NBA\s+Record\b|^TAGS$|^Share$|^Check out today", re.I)
_MULTI = re.compile(r"^\s*(?:PARLAY|TEASER|FUTURES?|SGP|ROUND ROBIN)\b", re.I)
_BEST_BET = re.compile(r"^\s*(?:Best\s+Bets?|Pick|The\s+Pick|Prediction)\s*:\s*(.+)$", re.I | re.M)
_PAREN = re.compile(r"\([^)]*\)")
_VS_TAIL = re.compile(r"\s+(?:vs\.?|at|@)\s+.*$", re.I)
_TOTAL = re.compile(r"\b(over|under)\s+(\d{3}(?:\.5|\.0)?)\b", re.I)
_PROP = re.compile(r"\b(points|rebounds|assists|threes|pra|1h|1q|first half|quarter|alt|parlay|teaser|team total)\b",
                   re.I)


def candidates(xml: str, date: dt.date, games) -> tuple[list[str], list[tuple[str, object]]]:
    """News sitemap -> ([daily column url for `date`], [(url, game)] single-game articles for `date`)."""
    daily, singles = [], []
    for e in C.listing(xml):
        url = e["url"].rstrip("/")
        if "/nba/" not in url:
            continue
        slug = url.rsplit("/", 1)[-1]
        title = e["title"] or ""
        if _DAILY.search(slug):
            if C.date_in(slug, date) or (C.date_in(slug, date) is None and C.date_in(title, date)):
                daily.append(e["url"])
            continue
        if _SKIP.search(slug) or not re.search(r"pick|predict|best-bet|preview", slug):
            continue
        g = C.game_for(slug, games) or C.game_for(title, games)
        if g and C.for_date(slug + " " + title, e["published"], g, date, hours=48):
            singles.append((e["url"], g))
    return daily, singles


def bet(line: str, g) -> dict | None:
    """ "Bucks -3.5 (-108) vs. Timberwolves" / "Pelicans ML (+126) vs. Nuggets" / "Under 228.5 (-110)" -> pick dict."""
    s = " ".join(_PAREN.sub(" ", line).split())
    if not s or _PROP.search(s):
        return None
    t = _TOTAL.search(s)
    if t:      # "Under 228.5" / "Heat vs. Hawks Over 248": a game total; a number < 150 is a team total
        return {"market": "total", "side": t.group(1).lower(), "line": float(t.group(2))} \
            if float(t.group(2)) >= 150 else None
    return C.bet_pick(_VS_TAIL.sub("", s), g)


def daily(page: str, url: str, games) -> list[dict]:
    """The daily column -> an article record per slate game it has a bet on (one pick per market per game)."""
    if C.blocked(page):
        return []
    md = C.meta(page)
    if C.paywalled(page):
        return []
    lines = [x.strip() for x in C.text(page).split("\n")]
    start = next((i for i, x in enumerate(lines) if re.match(r"NBA Best Bets Today\b", x, re.I)), None)
    if start is None:
        return []
    author = md.get("author")
    recs: dict[str, list] = {}

    def add(g, line, note):
        rec = recs.setdefault(g.event_id, [g, [], []])
        p = bet(line, g) if author else None
        if p and not any(x["market"] == p["market"] for x in rec[1]):
            rec[1].append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                               note=note, url=url))
            rec[2].append(line)

    prev, tail = None, False
    for ln in lines[start + 1:]:
        if _END.search(ln):
            break
        if _TAIL.search(ln):
            tail = True
            continue
        if tail:       # "Added Plays": a straight bet naming its game ("Mavericks +5.5 (-149) vs. Warriors"); no parlays
            g = None if _MULTI.match(ln) or len(ln) > 90 else C.game_for(_PAREN.sub(" ", ln), games)
            if g:
                add(g, ln, "article added play (daily column)")
            continue
        m = _GAME_LINE.match(ln)
        g = C.game_for(m.group(1) + " at " + m.group(2), games) if m else None
        if g and prev:
            add(g, prev, "article best bet (daily column)")
        prev = ln if ln and len(ln) <= 80 else None
    return [C.article(g, SITE, url, md, ps, used) for g, ps, used in recs.values()]


def single(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = C.text(page)
    for stop in ("\nNBA Links", "\nTAGS", "\nRELATED ARTICLES"):
        i = body.find(stop)
        if i > 0:
            body = body[:i]
    author = md.get("author")
    picks, used = [], []
    if author:
        for m in _BEST_BET.finditer(body):
            for b in C.split_bets(m.group(1)):
                p = bet(b, g)
                if p and not any(x["market"] == p["market"] for x in picks):
                    picks.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                                      note="article best bet", url=url))
                    used.append(m.group(0).strip())
    return C.article(g, SITE, url, md, picks, used)


def find(f, date: dt.date, games) -> list[dict]:
    if not games:
        return []
    days, singles = candidates(f.get(SITEMAP), date, games)
    out = []
    for url in days:
        try:
            out += daily(f.get(url), url, games)
        except (urllib.error.URLError, TimeoutError):
            continue
    for url, g in singles:
        try:
            a = single(f.get(url), url, g)
        except (urllib.error.URLError, TimeoutError):
            continue
        if a:
            out.append(a)
    return out
