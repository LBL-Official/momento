"""CBS Sports NBA prediction articles (cbssports.com/nba/news/... and /betting/news/...).

Listing: the two Google-News sitemaps (last ~48 h, with headline + publication time):
https://www.cbssports.com/news-sitemap.xml (all sections, NBA articles under /nba/news/) and
https://www.cbssports.com/news-betting-sitemap.xml (/betting/news/). Regular-season formats (2025-26):

    /nba/news/knicks-kings-odds-prediction-spread-time-2026-nba-picks-january-27/           one game, SportsLine model
    /nba/news/nba-predictions-best-bets-pelicans-vs-thunder-spread-bet-among-top-picks-...  daily model best bets
    /betting/news/<a>-vs-<b>-...-picks-from-expert/                                          one game, named expert

What is free on cbssports.com and parsed here:
- "Pick: ..." style sentences under the byline (common.picks_from, kind=expert, author = byline).
- The SportsLine Projection Model's free lean in a one-game article: "SportsLine's model ... is going Over on the
  total (223.5)" -> kind=model, author "SportsLine Projection Model". Its against-the-spread pick and the
  expert picks behind "See picks at SportsLine" are paywalled on sportsline.com and are never fetched.
- The daily best-bets roundup: one heading per bet ("Pistons -7 vs. Nuggets", "Nets vs. Suns Over 210.5"),
  read per game with common.game_sections; attributed to the model when the article says the bets are the model's.
Same-game parlays, player props, DFS and promo-code articles are not fetched. Preseason: CBS published no NBA
preseason game articles in Oct 2026 (find returns []).
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from . import common as C
from ..core import pick

SITE = "cbs"
NAME = "CBS Sports"
SITEMAPS = ("https://www.cbssports.com/news-sitemap.xml", "https://www.cbssports.com/news-betting-sitemap.xml")
MODEL = "SportsLine Projection Model"
SKIP = re.compile(r"promo|bonus|dfs|fantasy|player-prop|props-|-props|same-game-parlay|-sgp|sgp-|parlay|pick-em|"
                  r"draft|mvp|futures|win-total|awards|rookie-of|sixth-man|coach-of|defensive-player", re.I)
WANT = re.compile(r"(?<![a-z])(?:predictions?|picks?|odds|best-bets?|preview|lines?|spread)(?![a-z])", re.I)
ROUNDUP = re.compile(r"^nba-(?:predictions|picks|best-bets|odds)(?![a-z])", re.I)
_OU = re.compile(r"\b(over|under)\s*(\d{3}(?:\.5|\.0)?)\b", re.I)
_MODEL_TOTAL = re.compile(
    r"(?:model|SportsLine)\b[^.]{0,160}?\b(?:going|leaning|leans|likes|backing|backs|picking|is on)\s+(?:the\s+)?"
    r"(Over|Under)\b[^.(]{0,30}?\(\s*(\d{3}(?:\.5|\.0)?)", re.I)
_MODEL_SIDE = re.compile(
    r"(?:model|SportsLine)\b[^.]{0,160}?\b(?:going with|leaning|leans|likes|backing|backs|picking)\s+(?:the\s+)?"
    r"([^.;:]{3,60})", re.I)


def _body(page: str) -> str:
    """The article body only (not the sidebar / related links), as plain text."""
    i = page.find("Article-bodyContent")
    if i < 0:
        return C.text(page)
    j = page.find("Join the Conversation", i)
    return C.text(page[page.rfind("<", 0, i):j if j > 0 else None])


def is_nba(e: dict) -> bool:
    u = e["url"]
    if "/nba/" in u:
        return True
    return "/betting/" in u and bool(re.search(r"\bNBA\b", f"{e.get('title') or ''} {e.get('keywords') or ''}")
                                     or re.search(r"(?<![a-z])nba(?![a-z])", u))


def candidates(entries: list[dict], date: dt.date, games) -> tuple[list[tuple], list[str]]:
    """Sitemap entries -> ([(url, game)] one-game articles for `date`, [url] multi-game roundups for `date`)."""
    singles, roundups = [], []
    for e in entries:
        url = e["url"]
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if not is_nba(e) or SKIP.search(slug) or not WANT.search(slug):
            continue
        s = f"{slug} {e.get('title') or ''}"
        if ROUNDUP.search(slug):
            d = C.date_in(s, date)
            ok = d if d is not None else any(C.pregame(e["published"], g, 36) for g in games)
            if ok and url not in roundups:
                roundups.append(url)
            continue
        g = C.game_for(s, games)
        if g and C.for_date(s, e["published"], g, date, hours=48) and (url, g) not in singles:
            singles.append((url, g))
    return singles, roundups


def model_picks(body: str, g, url: str) -> tuple[list[dict], list[str]]:
    """The SportsLine model's free lean in a one-game article (total, or a side with a stated line / ML)."""
    if "SportsLine" not in body:
        return [], []
    out, used, seen = [], [], set()
    for m in _MODEL_TOTAL.finditer(body):
        if "total" in seen:
            break
        seen.add("total")
        out.append(pick(g, f"{SITE}.art", MODEL, "model", "total", m.group(1).lower(), line=float(m.group(2)),
                        note="article (free model lean)", url=url))
        used.append(m.group(0)[-200:])
    for m in _MODEL_SIDE.finditer(body):
        p = C.bet_pick(m.group(1), g)
        if not p or p["market"] == "total" or p["market"] in seen:
            continue
        seen.add(p["market"])
        out.append(pick(g, f"{SITE}.art", MODEL, "model", p["market"], p["side"], line=p["line"],
                        note="article (free model lean)", url=url))
        used.append(m.group(0)[-200:])
    return out, used


def heading_pick(head: str, g) -> dict | None:
    """'Pistons -7 vs. Nuggets' -> spread · 'Nets vs. Suns Over 210.5' -> total · 'Thunder ML at Pelicans' -> ML."""
    t = _OU.search(head)
    if t:
        return {"market": "total", "side": t.group(1).lower(), "line": float(t.group(2))}
    left = re.split(r"\s+(?:vs\.?|versus|at|@)\s+", head, maxsplit=1, flags=re.I)[0]
    return C.bet_pick(left, g)


def single(f, url: str, g, page: str | None = None) -> dict | None:
    page = page if page is not None else f.get(url)
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = _body(page)
    ps, used = C.picks_from(body, g, SITE, md.get("author"), url)
    mp, mu = model_picks(body, g, url)
    return C.article(g, SITE, url, md, ps + mp, used + mu)


def roundup(page: str, url: str, games) -> list[dict]:
    if C.blocked(page):
        return []
    md = C.meta(page)
    if C.paywalled(page):
        return []
    body = _body(page)
    by_model = bool(re.search(r"SportsLine Projection Model|the model's|SportsLine model", body[:4000]))
    author, kind = (MODEL, "model") if by_model else (md.get("author"), "expert")
    out, per = [], {}
    for g, head, lines in C.game_sections(body, games):
        per.setdefault(g.event_id, [g, [], []])
        per[g.event_id][1].append(head)
        per[g.event_id][2].extend(lines)
    for g, heads, lines in per.values():
        ps, used, seen = [], [], set()
        if author:
            for h in heads:
                p = heading_pick(h, g)
                if p and p["market"] not in seen:
                    seen.add(p["market"])
                    ps.append(pick(g, f"{SITE}.art", author, kind, p["market"], p["side"], line=p["line"],
                                   note="article (daily best bets)", url=url))
                    used.append(h)
        more, mu = C.picks_from("\n".join(lines), g, SITE, md.get("author"), url, note="article (daily best bets)")
        for p, u in zip(more, mu):
            if p["market"] not in seen:
                seen.add(p["market"])
                ps.append(p)
                used.append(u)
        out.append(C.article(g, SITE, url, md, ps, used))
    return out


def find(f, date, games):
    if not games:
        return []
    entries = []
    for sm in SITEMAPS:
        try:
            entries += C.listing(f.get(sm))
        except urllib.error.HTTPError:
            continue
    singles, roundups = candidates(entries, date, games)
    out = []
    for url, g in singles:
        try:
            a = single(f, url, g)
        except urllib.error.HTTPError:
            continue
        if a:
            out.append(a)
    for url in roundups:
        try:
            out += roundup(f.get(url), url, games)
        except urllib.error.HTTPError:
            continue
    return out
