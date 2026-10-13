"""FanDuel Research NBA prediction articles (https://www.fanduel.com/research).

Listing: the monthly article sitemap https://www.fanduel.com/research/sitemaps/<YYYY>/<M>/article-sitemap.xml
(one GET, ~100 KB; the previous month too on the 1st). NBA URLs carry an `nba` slug token and, for slate articles,
the game date as M-D-YYYY or M-D-YY at the end of the slug.

Article families (2025-26 regular season / playoffs; FanDuel published no NBA preseason articles in Oct 2026):
  <away>-vs-<home>-prediction-nba-odds-spread-best-bets-for-<M-D-YYYY>   one game, byline "Data Skrive";
        "Prediction: Knicks win (50.6%)" = the numberFire win probability -> moneyline pick with prob
  nba-predictions-odds-<M-D-YYYY>                                        every game, byline "Data Skrive";
        per game "Projected Favorite: Cavaliers (88.54% win probability)" -> moneyline pick with prob
  nba-best-bets-today-...-<M-D-YY>, nba-bets-bets-picks-<day>-<M-D-YY>,
  nba-playoffs-best-bets-today-...                                       named expert (Austan Kas, ...); per game a
        heading "Knicks at Hawks [-- Hawks +2.5]" with the bet on the heading or the next line
  <a>-vs-<b>-...-best-bets-picks-and-same-game-parlay (no date)          playoff game picks; dated by sitemap lastmod
Player-prop, promo, DFS, futures and schedule pages are skipped. Picks author = the page byline.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from ..core import ET, pick
from . import common

SITE = "fanduel"
NAME = "FanDuel Research"
BASE = "https://www.fanduel.com/research"
SITEMAP = BASE + "/sitemaps/{y}/{m}/article-sitemap.xml"

_URL = re.compile(r"<url>\s*<loc>([^<]+)</loc>(?:\s*<lastmod>([^<]+)</lastmod>)?", re.S)
_DATE_TAIL = re.compile(r"(?<!\d)(\d{1,2})-(\d{1,2})-(\d{4}|\d{2})$")
_SKIP = re.compile(r"prop|promo|dfs|fantasy|schedule|futures|mvp|rookie|draft|odds-to-win|first-basket|lineup|"
                   r"injur|power-rank|award|title-odds|championship-odds|win-total", re.I)
_WANT = re.compile(r"predict|picks|best-bets|bets", re.I)
_NF_GAME = re.compile(r"Prediction:\s*(.+?)\s+win\s*\(\s*(\d{1,3}(?:\.\d+)?)\s*%\s*\)", re.I)
_NF_FAV = re.compile(r"Projected Favorite:\s*(.+?)\s*\(\s*(\d{1,3}(?:\.\d+)?)\s*%\s*win probability\s*\)", re.I)


def _listing(f, date: dt.date) -> list[tuple[str, str | None]]:
    months = [(date.year, date.month)]
    if date.day == 1:
        prev = date - dt.timedelta(days=1)
        months.append((prev.year, prev.month))
    out = []
    for y, m in months:
        try:
            xml = f.get(SITEMAP.format(y=y, m=m))
        except urllib.error.HTTPError as e:
            if e.code == 404:  # month not started yet
                continue
            raise
        out += [(u.strip(), lm) for u, lm in _URL.findall(xml)]
    return out


def _slug_date(slug: str) -> dt.date | None:
    m = _DATE_TAIL.search(slug)
    if not m:
        return None
    mo, d, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
    y = y + 2000 if y < 100 else y
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None


def _et_date(ts: str | None) -> dt.date | None:
    t = common.parse_time(ts)
    return t.astimezone(ET).date() if t else None


def candidates(urls, date: dt.date, games) -> list[tuple[str, object]]:
    """[(url, game or None)] of the NBA slate articles for `date`. game is None for a multi-game roundup."""
    out = []
    for url, lastmod in urls:
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        toks = slug.lower().split("-")
        if "nba" not in toks or _SKIP.search(slug) or not _WANT.search(slug):
            continue
        sd = _slug_date(slug)
        g = common.game_for(slug, games)
        if sd is not None:
            if sd != date:
                continue
        else:  # undated playoff game page: published the day before or the day of the game
            lm = _et_date(lastmod)
            if g is None or lm is None or not (date - dt.timedelta(days=1) <= lm <= date):
                continue
        out.append((url, g))
    return out


def _side(g, team: str) -> str | None:
    named = common.teams_in(team, [g])
    return g.side_of(named[0]) if len(named) == 1 else None


def _mk(g, author, p, url, prob=None, note=None):
    return pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"], prob=prob,
                note=note, url=url)


def _body(page: str) -> str:
    """The article body only: after the newsletter box under the byline, before the closing newsletter box."""
    t = common.text(page)
    a = t.find("I confirm I am 21+ years of age")
    b = t.find("Want more stories like this?")
    if a >= 0:
        t = t[a:b if b > a else None]
    return t


def parse(page: str, url: str, date: dt.date, games, game=None) -> list[dict]:
    """One fetched page -> article records (one per slate game it covers)."""
    if common.blocked(page):
        return []
    md = common.meta(page)
    author = md.get("author")
    body = _body(page)
    recs = []
    if game is not None:  # single-game page
        ps, used = [], []
        m = _NF_GAME.search(body)
        if m and author:
            side = _side(game, m.group(1))
            if side:
                ps.append(_mk(game, author, {"market": "moneyline", "side": side, "line": None}, url,
                              prob=float(m.group(2)) / 100, note="numberFire win probability"))
                used.append(m.group(0))
        if not ps and author:  # expert single-game picks page: labelled pick sentences
            ps, used = common.picks_from(body, game, SITE, author, url)
        return [common.article(game, SITE, url, md, ps, used)]
    for g, head, lines in common.game_sections(body, games):
        ps, used = [], []
        sec = "\n".join(lines)
        m = _NF_FAV.search(sec)
        if m:
            side = _side(g, m.group(1))
            if side and author:
                ps.append(_mk(g, author, {"market": "moneyline", "side": side, "line": None}, url,
                              prob=float(m.group(2)) / 100, note="numberFire win probability"))
                used.append(m.group(0))
        else:
            bet = head.split("--", 1)[1] if "--" in head else (lines[0] if lines else "")
            seen = set()
            for b in common.split_bets(bet):
                p = common.bet_pick(b, g)
                if p and author and p["market"] not in seen:
                    seen.add(p["market"])
                    ps.append(_mk(g, author, p, url, note="article best bet"))
                    used.append(b)
        if any(r["event_id"] == g.event_id for r in recs):  # a game named twice: keep the first section's picks
            for r in recs:
                if r["event_id"] == g.event_id and not r["picks"]:
                    r["picks"], r["pick_lines"] = ps, [x[:200] for x in used]
            continue
        recs.append(common.article(g, SITE, url, md, ps, used))
    return recs


def find(f, date: dt.date, games) -> list[dict]:
    if not games:
        return []
    out = []
    for url, g in candidates(_listing(f, date), date, games):
        try:
            page = f.get(url)
        except (urllib.error.URLError, TimeoutError):  # one bad article (403/404/timeout) must not fail the site
            continue
        out += parse(page, url, date, games, g)
    return out
