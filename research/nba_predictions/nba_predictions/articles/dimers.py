"""Dimers.com NBA prediction articles (the written previews; sources/dimers.py scrapes the model numbers).

Listing: the Google-news sitemap https://www.dimers.com/news-sitemap.xml (one GET, ~90 KB, the last ~2 days of
articles with publication time + title). For an older slate (a retro run) the year sitemap
https://www.dimers.com/news-current.xml (~3.5 MB) is read instead, once.

Article families (2025-26 season; Dimers published no NBA preseason articles in Oct 2026):
  /nba/news/<away-full>-vs-<home-full>-prediction-nba-<weekday>-<MM-DD-YYYY>-ac   one game. Byline is the
        Dimers content producer (AI-assisted, human-edited). The pick box "picks and best bet" lists one pick per
        market (Spread "Cavaliers -3.5", Moneyline "Cavaliers", Total "Over 226.5"): the model's probabilities
        matched against the best odds. The moneyline pick carries the model win probability ("gives the Cavaliers
        a 63% chance") and the predicted final score; the spread pick its cover probability when stated; the
        market named as "the top play" is noted as the best bet.
  /nba/news/nba-best-bets-<weekday>-<MM-DD-YYYY>-ac   ranked edge plays across the slate ("76ers +14.5 (-110) /
        Edge: 4.7% / Probability: 57% / Matchup: 76ers vs. Pistons (7:00PM ET, Thursday)"). The page is
        re-published through the day and lists the next day's games too: only plays whose matchup weekday is the
        slate's weekday and whose teams are a slate game are kept, with prob = the stated probability.
  Undated playoff game pages (".../spurs-knicks-nba-finals-game-1-prediction-picks") are kept when published
  (ET) the day before or the day of the game. Props, first-basket, futures/awards and promo pages are skipped.
"""
from __future__ import annotations

import datetime as dt
import html as _html
import re
import urllib.error

from ..core import ET, now_utc, pick
from . import common

SITE = "dimers"
NAME = "Dimers"
NEWS = "https://www.dimers.com/news-sitemap.xml"
YEAR = "https://www.dimers.com/news-current.xml"

_URL = re.compile(r"<url>(.*?)</url>", re.S)
_LOC = re.compile(r"<loc>([^<]+)</loc>")
_PUB = re.compile(r"<news:publication_date>([^<]+)</news:publication_date>")
_LM = re.compile(r"<lastmod>([^<]+)</lastmod>")
_DATE = re.compile(r"(?<!\d)(\d{2})-(\d{2})-(\d{4})(?:-ac)?$")
_SKIP = re.compile(r"prop|first-basket|mvp|title-odds|sixth-man|clutch|defensive-player|most-improved|rookie|"
                   r"promo|invite-code|referral|futures|championship|odds-predictions|parlay", re.I)
_WANT = re.compile(r"predict|best-bets|picks", re.I)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _listing(xml: str) -> list[tuple[str, str | None]]:
    out = []
    for block in _URL.findall(xml):
        loc = _LOC.search(block)
        if not loc:
            continue
        pub = _PUB.search(block) or _LM.search(block)
        out.append((loc.group(1).strip(), pub.group(1).strip() if pub else None))
    return out


def _et_date(ts: str | None) -> dt.date | None:
    t = common.parse_time(ts)
    return t.astimezone(ET).date() if t else None


def candidates(urls, date: dt.date, games) -> list[tuple[str, object]]:
    """[(url, game or None)]; game None = the multi-game best-bets page."""
    out = []
    for url, pub in urls:
        if "/nba/news/" not in url:
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if _SKIP.search(slug) or not _WANT.search(slug):
            continue
        m = _DATE.search(slug)
        g = common.game_for(slug, games)
        if m:
            try:
                sd = dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))
            except ValueError:
                continue
            if sd != date:
                continue
            if g is None and not slug.startswith("nba-best-bets"):
                continue
        else:
            pd_ = _et_date(pub)
            if g is None or pd_ is None or not (date - dt.timedelta(days=1) <= pd_ <= date):
                continue
        out.append((url, g))
    return out


def _side(g, team: str) -> str | None:
    named = common.teams_in(team, [g])
    return g.side_of(named[0]) if len(named) == 1 else None


def _box(body: str) -> list[tuple[str, str]]:
    """The 'picks and best bet' table -> [(market label, bet text)]."""
    a = re.search(r"picks and best bets?\b", body, re.I)
    if not a:
        return []
    seg = body[a.end():]
    b = re.search(r"These picks are based|player props|\bprediction\n", seg, re.I)
    seg = seg[:b.start()] if b else seg[:1500]
    lines = [x.strip() for x in seg.split("\n") if x.strip()]
    out = []
    for i, ln in enumerate(lines[:-1]):
        if ln in ("Spread", "Moneyline", "Total"):
            out.append((ln.lower(), lines[i + 1]))
    return out


def parse_game(page: str, url: str, g, captured: dt.datetime | None = None) -> dict | None:
    if common.blocked(page):
        return None
    md = common.meta(page)
    author = md.get("author")
    body = common.text(page)
    ml_prob = sp_prob = None
    proj = {"proj_home": None, "proj_away": None}
    m = re.search(r"gives the (.+?) an? (\d{1,3}(?:\.\d+)?)% chance of (?:defeating|beating|winning)", body)
    if m and _side(g, m.group(1)):
        ml_prob = (_side(g, m.group(1)), float(m.group(2)) / 100)
    m = re.search(r"predicted final score has the (.+?) winning (\d{2,3})-(\d{2,3})", body)
    if m and _side(g, m.group(1)):
        w, hi, lo = _side(g, m.group(1)), int(m.group(2)), int(m.group(3))
        proj = {"proj_home": hi if w == "home" else lo, "proj_away": lo if w == "home" else hi}
    m = re.search(r"the (.+?) \(([+-]?\d{1,2}(?:\.\d)?)\) have an? (\d{1,3}(?:\.\d+)?)% chance of covering", body)
    if m and _side(g, m.group(1)):
        sp_prob = (_side(g, m.group(1)), float(m.group(3)) / 100)
    top = re.search(r"top play to make on this game is (.+?)\s*\.(?:\s|$)", body)
    top_p = common.bet_pick(top.group(1), g) if top else None
    ps, used = [], []
    if author:
        for label, bet in _box(body):
            p = common.bet_pick(bet if label != "moneyline" else f"{bet} ML", g)
            if not p or p["market"] != label or any(x["market"] == label for x in ps):
                continue
            prob = None
            if label == "moneyline" and ml_prob and ml_prob[0] == p["side"]:
                prob = ml_prob[1]
            if label == "spread" and sp_prob and sp_prob[0] == p["side"]:
                prob = sp_prob[1]
            best = bool(top_p and top_p["market"] == p["market"] and top_p["side"] == p["side"])
            ps.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"], prob=prob,
                           note="Dimers pick box" + (" (best bet)" if best else ""), url=url, captured=captured,
                           **(proj if label == "moneyline" else {})))
            used.append(f"{label.title()}: {bet}")
    return common.article(g, SITE, url, md, ps, used, captured)


_PLAY = re.compile(r"^(.+)\nEdge:\s*([\d.]+)%\nProbability:\s*([\d.]+)%\nMatchup:\s*(.+?)\s*\(([^)]*)\)\s*$", re.M)


def parse_best_bets(page: str, url: str, date: dt.date, games, captured: dt.datetime | None = None) -> list[dict]:
    if common.blocked(page):
        return []
    md = common.meta(page)
    author = md.get("author")
    body = common.text(page)
    day = _WEEKDAYS[date.weekday()]
    per: dict[str, tuple] = {}
    for m in _PLAY.finditer(body):
        bet, edge, prob, matchup, when = (x.strip() for x in m.groups())
        if day not in when.lower():
            continue
        g = common.game_for(matchup, games)
        if not g:
            continue
        rec = per.setdefault(g.event_id, (g, [], []))
        p = common.bet_pick(bet, g)
        if not p or not author or any(x["market"] == p["market"] for x in rec[1]):
            continue
        rec[1].append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                           prob=float(prob) / 100, note=f"Dimers best bet, edge {edge}%", url=url, captured=captured))
        rec[2].append(f"{bet} | Edge {edge}% | Probability {prob}% | {matchup}")
    return [common.article(g, SITE, url, md, ps, used, captured) for g, ps, used in per.values()]


def find(f, date: dt.date, games) -> list[dict]:
    if not games:
        return []
    urls = _listing(f.get(NEWS))
    cands = candidates(urls, date, games)
    if not cands and date < now_utc().astimezone(ET).date() - dt.timedelta(days=1):
        cands = candidates(_listing(f.get(YEAR)), date, games)
    out = []
    for url, g in cands:
        url = _html.unescape(url)
        try:
            page = f.get(url)
        except (urllib.error.URLError, TimeoutError):
            continue
        if g is not None:
            r = parse_game(page, url, g)
            if r:
                out.append(r)
        else:
            out += parse_best_bets(page, url, date, games)
    return out
