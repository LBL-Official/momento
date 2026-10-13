"""WagerTalk free NBA picks (https://www.wagertalk.com/free-sports-picks/nba).

Listing = article: the NBA free-picks page is one GET (~235 KB) and carries every free NBA pick in full, one card per
pick by a named handicapper (Jimmy Adams, Hakeem Profit, Tokyo Brandon, ...):

    Jimmy Adams                                   <- profile link (the author)
    Event:     (523) Golden State Warriors at (524) Los Angeles Lakers: Spread
    Date/Time: October 21, 2026 10:10 PM EDT
    Play:      Golden State Warriors +5.5 (-110)
    <the handicapper's write-up>  ·  Released/revised 1 hour(s) ago

Cards whose event is a game on the slate date (ET) become article records (one per handicapper per game; its URL is the
page with a #<handicapper> fragment so two handicappers on one game stay two records). The play is read with the event's
market (Spread / Total / Money Line). Futures ("Washington Wizards Season Wins"), props and parlays are not picks. Paid
picks and packages on the same page are never bought or fetched; /plays/detail, /members and /login are disallowed by
robots.txt and never used. The page states no publication time (only "released N hours ago"), so published is None;
the capture time decides pre-tip.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re

from ..core import pick
from . import common as C

SITE = "wagertalk"
NAME = "WagerTalk"
LISTING = "https://www.wagertalk.com/free-sports-picks/nba"

_CARD = re.compile(r'<section class="free-sports-main what-pros-say-section">')
_NAME = re.compile(r'<h2[^>]*>\s*<a href="https://www\.wagertalk\.com/profile/([a-z0-9-]+)"[^>]*>\s*([^<]+?)\s*</a>', re.I)
_SPORT = re.compile(r'class="sport-type-text"[^>]*>\s*([^<]+?)\s*<', re.I)
_FIELD = re.compile(r'class="content-(event|date|play)"[^>]*>\s*(.*?)\s*</div>', re.S | re.I)
_EVENT = re.compile(r"^\(\d+\)\s*(.+?)\s+at\s+\(\d+\)\s*(.+?)\s*:\s*(.+)$")
_WHEN = re.compile(r"([A-Z][a-z]+ \d{1,2}, \d{4})\s+(\d{1,2}):(\d\d)\s*([AP]M)", re.I)
_PAREN = re.compile(r"\([^)]*\)")
_TOTAL = re.compile(r"\b(over|under)\s+(\d{3}(?:\.5|\.0)?)\b", re.I)
_PROP = re.compile(r"\b(points|rebounds|assists|threes|1st half|first half|1h|1q|quarter|prop|parlay|team total|"
                   r"player|wins)\b", re.I)


def _clean(s: str) -> str:
    return " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def cards(page: str) -> list[dict]:
    """The free-picks page -> [{capper, slug, sport, event, when, play}] (raw strings)."""
    out = []
    parts = _CARD.split(page)
    for part in parts[1:]:
        n = _NAME.search(part)
        if not n:
            continue
        f = {k.lower(): _clean(v) for k, v in _FIELD.findall(part)}
        sp = _SPORT.search(part)
        out.append({"capper": _clean(n.group(2)), "slug": n.group(1), "sport": _clean(sp.group(1)) if sp else None,
                    "event": f.get("event"), "when": f.get("date"), "play": f.get("play")})
    return out


def _et_date(when: str | None) -> dt.date | None:
    m = _WHEN.search(when or "")
    if not m:
        return None
    try:
        return dt.datetime.strptime(m.group(1), "%B %d, %Y").date()
    except ValueError:
        return None


def play(s: str, market: str, g) -> dict | None:
    """ "Golden State Warriors +5.5 (-110)" (Spread) / "Total Under 227.5 (-110)" / "Lakers (-150)" (Money Line)."""
    s = " ".join(_PAREN.sub(" ", s or "").split())
    if not s or _PROP.search(s):
        return None
    m = market.lower()
    if "total" in m:
        t = _TOTAL.search(s)
        return {"market": "total", "side": t.group(1).lower(), "line": float(t.group(2))} \
            if t and float(t.group(2)) >= 150 else None
    if "spread" in m or "side" in m or ("line" in m and "money" not in m):
        p = C.bet_pick(s, g)
        return p if p and p["market"] == "spread" else None
    if "money" in m:
        named = C.teams_in(s, [g], cased=True)
        return {"market": "moneyline", "side": g.side_of(named[0]), "line": None} if len(named) == 1 else None
    return None


def parse(page: str, date: dt.date, games) -> list[dict]:
    if C.blocked(page):
        return []
    md = C.meta(page)
    recs: dict[tuple, list] = {}
    for c in cards(page):
        if c["sport"] and "nba" not in c["sport"].lower():
            continue
        ev = _EVENT.match(c["event"] or "")
        if not ev:
            continue                              # futures / season wins / props
        g = C.game_for(f"{ev.group(1)} at {ev.group(2)}", games)
        if not g or _et_date(c["when"]) != date:
            continue
        key = (c["slug"], g.event_id)
        rec = recs.setdefault(key, [g, c, [], []])
        p = play(c["play"], ev.group(3), g)
        if p and not any(x["market"] == p["market"] for x in rec[2]):
            url = f"{LISTING}#{c['slug']}"
            rec[2].append(pick(g, f"{SITE}.art", c["capper"], "expert", p["market"], p["side"], line=p["line"],
                               note=f"free pick ({ev.group(3)})", url=url))
            rec[3].append(f"Play: {c['play']}")
    out = []
    for (slug, _), (g, c, ps, used) in recs.items():
        meta = {"title": f"{c['capper']} free NBA pick: {c['event']}", "author": c["capper"], "published": None,
                "modified": None, "description": md.get("description")}
        out.append(C.article(g, SITE, f"{LISTING}#{slug}", meta, ps, used))
    return out


def find(f, date: dt.date, games) -> list[dict]:
    if not games:
        return []
    return parse(f.get(LISTING), date, games)
