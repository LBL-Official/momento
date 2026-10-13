"""BettingPros NBA picks / prediction articles (https://www.bettingpros.com/articles/).

Listing: the Google-news article sitemap https://www.bettingpros.com/sitemaps/sitemap.php?type=articles (one GET,
~45 KB, the latest 100 articles across sports with title + publication time). /api/ is disallowed by robots.txt
and is not used.

Article families (named expert byline: Colton Pool, John Supowitz, ...):
  nba-odds-picks-predictions-<weekday>-<M-D>/        regular season, "NBA Odds, Picks & Predictions: Saturday (2/28)"
  nba-preseason-picks-predictions-<weekday>-<M-D>/   preseason, "NBA Preseason Picks & Predictions: Monday (10/12)"
  nba-picks-predictions-<a>-vs-<b>-<weekday>/        one game, "NBA Preseason Picks & Predictions: Grizzlies vs.
                                                     Bulls (Friday)"
Each game is a heading "Brooklyn Nets (+120) at Washington Wizards (-142) | O/U 222.5 (-105 / -115)" (or
"Los Angeles Lakers (-4.5) vs. Golden State Warriors | O/U 230.5") followed by the write-up and a
"Pick: ..." / "Picks: Nets Moneyline (+120) & Under 222.5 Points (-115)" line; player props in it are skipped.
Same-game-parlay articles are recorded without picks (a parlay leg is not a standalone bet); prop, first-basket,
futures and DFS articles are skipped. The page's JSON-LD times have no zone; they are UTC (the sitemap states
the same time with +00:00), so +00:00 is added.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re
import urllib.error

from ..core import ET, pick
from . import common

SITE = "bettingpros"
NAME = "BettingPros"
SITEMAP = "https://www.bettingpros.com/sitemaps/sitemap.php?type=articles"

_URL = re.compile(r"<url>(.*?)</url>", re.S)
_LOC = re.compile(r"<loc>([^<]+)</loc>")
_PUB = re.compile(r"<news:publication_date>([^<]+)</news:publication_date>")
_TITLE = re.compile(r"<news:title>([^<]*)</news:title>")
_SKIP = re.compile(r"prop|first-basket|futures|dfs|prizepicks|underdog|draftkings|fanduel|mvp|rookie|award|"
                   r"promo|bonus|odds-to-win|win-total|championship", re.I)
_WANT = re.compile(r"picks|predictions|best-bets", re.I)
_SGP = re.compile(r"parlay|sgp", re.I)
_MD = re.compile(r"\((\d{1,2})/(\d{1,2})\)")
_MD_SLUG = re.compile(r"-(\d{1,2})-(\d{1,2})(?:-\d{4})?/?$")
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_PICK_LINE = re.compile(r"^\s*(?:Best\s+Bets?|Picks?)\s*:\s*(.+)$", re.I | re.M)


def _listing(xml: str) -> list[tuple[str, str | None, str]]:
    out = []
    for block in _URL.findall(xml):
        loc = _LOC.search(block)
        if not loc:
            continue
        pub, title = _PUB.search(block), _TITLE.search(block)
        t = _html.unescape(_html.unescape(title.group(1))) if title else ""
        out.append((loc.group(1).strip(), pub.group(1).strip() if pub else None, t))
    return out


def _et_date(ts: str | None) -> dt.date | None:
    t = common.parse_time(ts)
    return t.astimezone(ET).date() if t else None


def candidates(items, date: dt.date, games) -> list[tuple[str, object]]:
    """[(url, game or None)]; game None = a multi-game slate article."""
    out = []
    day = _WEEKDAYS[date.weekday()]
    for url, pub, title in items:
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if "nba" not in slug.lower().split("-") or _SKIP.search(slug) or not _WANT.search(slug):
            continue
        g = common.game_for(slug, games) or common.game_for(title, games)
        pd_ = _et_date(pub)
        md = _MD.search(title) or _MD_SLUG.search(slug)
        if md:
            if (int(md.group(1)), int(md.group(2))) != (date.month, date.day):
                continue
            if pd_ and not (date - dt.timedelta(days=3) <= pd_ <= date):  # same M/D of another year
                continue
        else:
            named_day = next((d for d in _WEEKDAYS if d in slug.lower() or d in title.lower()), None)
            if named_day and named_day != day:
                continue
            if g is None or pd_ is None or not (date - dt.timedelta(days=2) <= pd_ <= date):
                continue
        out.append((url, g))
    return out


def _utc(ts: str | None) -> str | None:
    if ts and re.match(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$", ts):
        return ts + "+00:00"
    return ts


def parse(page: str, url: str, date: dt.date, games, game=None) -> list[dict]:
    if common.blocked(page):
        return []
    md = common.meta(page)
    md["published"], md["modified"] = _utc(md.get("published")), _utc(md.get("modified"))
    author = md.get("author")
    body = common.text(page)
    cut = body.find("Related articles")
    body = body[:cut] if cut > 0 else body
    sgp = bool(_SGP.search(url))
    recs: dict[str, list] = {}
    secs = common.game_sections(body, games)
    if not secs and game is not None:
        secs = [(game, "", body.split("\n"))]
    for g, head, lines in secs:
        if game is not None and g.event_id != game.event_id:
            continue
        rec = recs.setdefault(g.event_id, [g, [], []])
        if sgp or not author:
            continue
        for m in _PICK_LINE.finditer("\n".join(lines)):
            for b in common.split_bets(m.group(1)):
                p = common.bet_pick(b, g)
                if not p or any(x["market"] == p["market"] for x in rec[1]):
                    continue
                rec[1].append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                                   note="article pick", url=url))
                rec[2].append(b)
    return [common.article(g, SITE, url, md, ps, used) for g, ps, used in recs.values()]


def find(f, date: dt.date, games) -> list[dict]:
    if not games:
        return []
    out = []
    for url, g in candidates(_listing(f.get(SITEMAP)), date, games):
        try:
            page = f.get(url)
        except (urllib.error.URLError, TimeoutError):
            continue
        out += parse(page, url, date, games, g)
    return out
