"""Winners and Whiners free NBA picks articles (https://winnersandwhiners.com/free-picks/nba/...).

Listing: the NBA free-picks index https://winnersandwhiners.com/free-picks/nba (one GET, ~215 KB; the newest 15
articles with headline, "By: <writer>" and "MM/DD/YYYY at HH:MM AM ET"). Its /feed/ URL serves the same HTML page,
and the sitemaps list only hub pages, so the index is the listing. Slugs name both teams and the ET date:

    /free-picks/nba/atlanta-hawks-vs-cleveland-cavaliers-picks-prediction-odds-and-line-movement-for-wednesday-april-8-2026
    /free-picks/nba/knicks-vs-76ers-picks-and-predictions-saturday-january-24th-2026

One game per article, one named writer each (Kyle Kargel, Cameron Ross, Eddie Kline, Kim Smith, Liam Keating, Paul B,
Ben Hayes, Bosun Akinpelu, Dean Whitaker, Garrett Beaverson ...). The writers state their picks in a few house styles,
all read here (one pick per market):

    Spread: Cavaliers -1.5 / Total: Under 236.5 / Projected Final Score: Cavaliers 119, Hawks 108   (quick-picks box)
    Pick: Los Angeles Lakers -1.5 / Pick: Over 234 / Final Score Prediction: Lakers 121, Bulls 117
    "Celtics vs Bulls Spread Pick" heading, then "Chicago Bulls +1 (5 units)" / "Knicks to cover (5 units)"
    "Over/Under Pick for Raptors vs. Thunder" heading, then "Under (4 Units)"     (no number: graded on the close)
    a pick heading followed only by prose: its "Take the New York Knicks ... to cover" / "Take the under" sentence

A final-score prediction is a moneyline pick on the projected winner carrying the projected score. Odds tables
("Opening Odds", line-movement rows) are not picks. Paid capper picks are never fetched; the capper free-pick pages are
not read here.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re
import urllib.error

from .. import teams
from ..core import ET, pick
from . import common as C

SITE = "winnerswhiners"
NAME = "Winners and Whiners"
BASE = "https://winnersandwhiners.com"
LISTING = BASE + "/free-picks/nba"

_ITEM = re.compile(r'<a href="?(/free-picks/nba/[^"\s>]+)"?\s*>\s*<div[^>]*>\s*<h5[^>]*>(.*?)</h5>(.*?)'
                   r'pap-author-name>\s*(?:By:)?\s*(.*?)\s*</span>\s*<span class=pap-published>\s*(.*?)\s*</span>',
                   re.S | re.I)
_PUB = re.compile(r"(\d\d)/(\d\d)/(\d{4}) at (\d\d):(\d\d) ([AP]M)")
_SKIP = re.compile(r"player-prop|props|parlay|sgp|futures|mvp|draft|odds-to-win|win-total|series", re.I)
_LABEL = re.compile(r"^(pick|spread|side|ats|total|over/under|o/u|moneyline|money line|best bet|the pick)\s*:\s*(.+)$",
                    re.I)
_HEADING = re.compile(r"\b(picks?|predictions?|best bets?)\b", re.I)
_SCORE_LINE = re.compile(r"^(?:projected\s+)?(?:final\s+)?score\s*(?:prediction)?\s*:\s*(.+)$|"
                         r"^final\s+score\s+prediction\s*:?\s*(.*)$", re.I)
_PAREN = re.compile(r"\([^)]*\)")
_TOTAL = re.compile(r"^(?:the\s+)?(over|under)\b(?:\s+(\d{3}(?:\.5|\.0)?)\b)?", re.I)
_TOTAL_ANY = re.compile(r"\b(over|under)\s+(\d{3}(?:\.5|\.0)?)\b", re.I)
_PROP = re.compile(r"\b(points|rebounds|assists|threes|1st half|first half|1h|1q|quarter|prop|parlay|sgp|"
                   r"team total|player)\b", re.I)
_TAKE = re.compile(r"\b(?:take|back|bet|grab|give me)\s+(?:the\s+)?(.+?)(?=\s+(?:to cover|to win|on\b|in\b|as\b|at\b|"
                   r"and\b|with\b|tonight|plus|getting|laying|-|\+|\d)|[,.;!]|$)", re.I)
_STOP = ("Table of content", "Popular Articles")


def _published(s: str) -> str | None:
    """ "04/08/2026 at 09:04 AM ET" -> ISO with the ET offset of that day."""
    m = _PUB.search(s or "")
    if not m:
        return None
    mo, d, y, hh, mm, ap = m.groups()
    h = int(hh) % 12 + (12 if ap == "PM" else 0)
    t = dt.datetime(int(y), int(mo), int(d), h, int(mm), tzinfo=ET)
    return t.isoformat()


def listing(page: str) -> list[dict]:
    """The index page -> [{url, title, author, published}]."""
    out = []
    for path, title, _, author, pub in _ITEM.findall(page):
        title = " ".join(_html.unescape(re.sub(r"<[^>]+>", " ", title)).split())
        out.append({"url": BASE + path.rstrip("/"), "title": title,
                    "author": " ".join(author.split()) or None, "published": _published(pub)})
    return out


def candidates(page: str, date: dt.date, games) -> list[tuple[str, object]]:
    out = []
    for e in listing(page):
        slug = e["url"].rsplit("/", 1)[-1]
        if _SKIP.search(slug):
            continue
        years = re.findall(r"(?<!\d)(20\d\d)(?!\d)", slug)
        if years and str(date.year) not in years:      # "april-8-2026" is not the 2027 slate
            continue
        g = C.game_for(slug, games) or C.game_for(e["title"], games)
        if g and C.for_date(slug + " " + e["title"], e["published"], g, date, hours=48) and (e["url"], g) not in out:
            out.append((e["url"], g))
    return out


def _market_hint(heading: str) -> str | None:
    h = heading.lower()
    if re.search(r"over/under|\btotal\b|o/u", h):
        return "total"
    if re.search(r"spread|\bside\b|\bats\b", h):
        return "spread"
    if re.search(r"money ?line|\bml\b", h):
        return "moneyline"
    return None


def _cities(s: str, g) -> str:
    """ "Denver -2.5" / "Toronto Spread" -> "Denver Nuggets -2.5" / "Toronto Raptors Spread": a bare city names the team
    (only when the game's two cities differ, so "Los Angeles" in Lakers-Clippers stays ambiguous)."""
    cities = {ab: teams.TEAMS[ab][:2] for ab in (g.away, g.home) if ab in teams.TEAMS}
    if len(cities) != 2 or len({c for c, _ in cities.values()}) != 2:
        return s
    for city, nick in cities.values():
        s = re.sub(r"(?<![A-Za-z])" + re.escape(city) + r"(?![A-Za-z])(?!\s+" + re.escape(nick) + ")", f"{city} {nick}", s)
    return s


def bet_line(s: str, g, hint: str | None = None) -> dict | None:
    """One stated bet ("Chicago Bulls +1 (5 units)", "Under (4 Units)", "Knicks to cover", "Toronto Spread",
    "Over 234", "Lakers ML") -> {'market','side','line'} for game g, or None."""
    s = " ".join(_PAREN.sub(" ", s).split()).strip(" .")
    s = re.split(r"\s+[—–]\s+|\s+-\s+(?=[A-Za-z])|;", s)[0]
    if not s or _PROP.search(s):
        return None
    s = _cities(s, g)
    t = _TOTAL.match(s) or _TOTAL_ANY.search(s)
    if t:
        line = float(t.group(2)) if t.group(2) else None
        if line is not None and line < 150:
            return None
        return {"market": "total", "side": t.group(1).lower(), "line": line}
    p = C.bet_pick(s, g)
    if p:
        return p
    named = C.teams_in(s, [g], cased=True)
    if len(named) != 1:
        return None
    side = g.side_of(named[0])
    if re.search(r"\bto cover\b|\bspread\b|\bats\b", s, re.I) or (hint == "spread" and len(s) < 40):
        return {"market": "spread", "side": side, "line": None}
    if re.search(r"\bto win\b|\bmoney ?line\b|\bml\b|\boutright\b", s, re.I) or (hint == "moneyline" and len(s) < 40):
        return {"market": "moneyline", "side": side, "line": None}
    return None


def _take(prose: str, g, hint: str | None) -> tuple[dict | None, str | None]:
    """A pick section with no bet line: its "Take the <team> ... to cover" / "Take the under" sentence."""
    if hint not in ("spread", "total", "moneyline"):
        return None, None
    for m in _TAKE.finditer(prose):
        frag = m.group(1).strip()
        sent = prose[m.start():m.start() + 160]
        if hint == "total":
            t = re.match(r"(over|under)\b", frag, re.I)
            if t:
                return {"market": "total", "side": t.group(1).lower(), "line": None}, sent
            continue
        named = C.teams_in(frag, [g], cased=True)
        if len(named) == 1:
            return {"market": hint, "side": g.side_of(named[0]), "line": None}, sent
    return None, None


def _score(s: str, g) -> dict | None:
    s = re.sub(r"\s+win\s+", " ", s)
    return C.parse_score(s[:80], g)


def parse(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = C.text(page)
    for stop in _STOP:
        i = body.find(stop)
        if i > 0:
            body = body[:i]
    lines = [x.strip() for x in body.split("\n") if x.strip()]
    author = md.get("author")
    found: list[tuple[dict, str]] = []

    def add(p, src):
        if p and not any(x["market"] == p["market"] for x, _ in found):
            found.append((p, src))

    for i, ln in enumerate(lines):
        sm = _SCORE_LINE.match(ln)
        if sm:
            rest = (sm.group(1) or sm.group(2) or "").strip() or (lines[i + 1] if i + 1 < len(lines) else "")
            add(_score(rest, g), ln if (sm.group(1) or sm.group(2)) else ln + " " + rest[:80])
            continue
        lm = _LABEL.match(ln)
        if lm:
            add(bet_line(lm.group(2), g, _market_hint(lm.group(1))), ln[:200])
            continue
        if len(ln) <= 90 and not ln.endswith(".") and _HEADING.search(ln) and i + 1 < len(lines):
            hint = _market_hint(ln)
            nxt = lines[i + 1]
            if _LABEL.match(nxt) or _SCORE_LINE.match(nxt):
                continue                        # read on its own line
            if len(nxt) <= 60:
                add(bet_line(nxt, g, hint), nxt)
            elif hint:
                p, sent = _take(nxt, g, hint)
                add(p, sent)
    picks, used = [], []
    if author:
        for p, src in found:
            picks.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                              proj_home=p.get("proj_home"), proj_away=p.get("proj_away"),
                              note="article pick" + (f"; projected {g.away} {p['proj_away']}-{p['proj_home']} {g.home}"
                                                     if p.get("proj_home") else ""), url=url))
            used.append(src)
    return C.article(g, SITE, url, md, picks, used)


def find(f, date: dt.date, games) -> list[dict]:
    if not games:
        return []
    out = []
    for url, g in candidates(f.get(LISTING), date, games):
        try:
            a = parse(f.get(url), url, g)
        except (urllib.error.URLError, TimeoutError):
            continue
        if a:
            out.append(a)
    return out
