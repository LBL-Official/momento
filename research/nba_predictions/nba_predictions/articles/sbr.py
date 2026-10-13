"""Sportsbook Review NBA game picks (https://www.sportsbookreview.com/picks/nba/...).

Listing: the NBA picks hub https://www.sportsbookreview.com/picks/nba/ (one GET, ~570 KB; its links to the current
articles). SBR's news and picks sitemaps stopped updating on 2026-08-02 and it has no RSS, so the hub is the listing.
Game slugs name both teams and the ET date:

    /picks/nba/76ers-vs-knicks-early-prediction-picks-odds-oct-20-2026/
    /picks/nba/nets-vs-knicks-prediction-best-bets-today-jan-21-2026/
    /picks/nba/play-of-the-day-lakers-vs-rockets-best-bet-wednesday-march-18-2026/

Each is written by one named expert (Corey Scott, LJ Blut, ...). Its picks are short bet lines: the best-bets table
("Bet / Best odds / Confidence" or "Pick / Best odds / Why I bet this" rows: "Knicks -11.5", "Under 232.5"), the line
under "💰 <game> prediction & best bet" / "🔥 More <game> picks", a "Play of the day: Rockets ML" heading, and the
"Score prediction: Knicks 118, 76ers 111" line (a moneyline pick on the projected winner). The same-game-parlay,
live-odds, betting-trends and record sections are not read; player props are skipped by the parser. Player-prop,
parlay, futures and injury articles are not fetched. /preview/ and /usa/ are disallowed by robots.txt and never used.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from ..core import pick
from . import common as C

SITE = "sbr"
NAME = "Sportsbook Review"
BASE = "https://www.sportsbookreview.com"
LISTING = BASE + "/picks/nba/"

_HREF = re.compile(r'href="((?:https://www\.sportsbookreview\.com)?/picks/nba/[a-z0-9-]+/?)"', re.I)
_SKIP = re.compile(r"player-prop|props|parlay|sgp|first-basket|futures|injury|odds-to-win|mvp|rookie|draft|"
                   r"win-totals|championship|trade|next-team|all-star|dfs|video-", re.I)
_WANT = re.compile(r"predict|pick|best-bet|play-of-the-day", re.I)
_START = re.compile(r"^(?:Enjoying SBR content\?|Last Updated:)", re.I)
_END = re.compile(r"same-game parlay|\bSGP\b|^🚀|^📈|^📊 Live|betting trends|Play of the Day record|"
                  r"^🏀 NBA expert picks|^Related\b|^More from\b", re.I)
_SCORE = re.compile(r"^(?:final\s+)?score\s+prediction\s*:\s*(.+)$", re.I)
_PAREN = re.compile(r"\([^)]*\)")
_TOTAL = re.compile(r"^(over|under)\s+(\d{3}(?:\.5|\.0)?)\b", re.I)


def candidates(page: str, date: dt.date, games) -> list[tuple[str, object]]:
    out = []
    for href in _HREF.findall(page):
        url = (href if href.startswith("http") else BASE + href).rstrip("/") + "/"
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if "-vs-" not in slug or _SKIP.search(slug) or not _WANT.search(slug):
            continue
        years = re.findall(r"(?<!\d)(20\d\d)(?!\d)", slug)
        if years and str(date.year) not in years:
            continue
        g = C.game_for(slug, games)
        if g and C.date_in(slug, date) and (url, g) not in out:
            out.append((url, g))
    return out


def bet(line: str, g) -> dict | None:
    """A short bet line ("Knicks -4.5", "Under 232.5", "Rockets ML", "📹 NBA play of the day: Rockets ML") -> pick dict."""
    s = line.split(":")[-1] if ":" in line else line
    s = " ".join(_PAREN.sub(" ", s).replace("⭐", " ").split()).strip(" .")
    t = _TOTAL.match(s)
    if t:
        return {"market": "total", "side": t.group(1).lower(), "line": float(t.group(2))} \
            if float(t.group(2)) >= 150 else None
    return C.bet_pick(s, g)


def parse(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    lines = [x.strip() for x in C.text(page).split("\n") if x.strip()]
    start = next((i for i, x in enumerate(lines) if _START.match(x)), None)
    found: list[tuple[dict, str]] = []
    for ln in lines[start + 1:] if start is not None else []:
        if _END.search(ln):
            break
        sm = _SCORE.match(ln)
        p = C.parse_score(sm.group(1)[:80], g) if sm else None
        if not p and len(ln) <= 60 and not ln.endswith("."):
            p = bet(ln, g)
        if p and not any(x["market"] == p["market"] for x, _ in found):
            found.append((p, ln))
    author = md.get("author")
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
