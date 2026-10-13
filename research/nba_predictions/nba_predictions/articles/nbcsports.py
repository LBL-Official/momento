"""NBC Sports betting NBA game previews (https://www.nbcsports.com/betting/nba/news/...).

Listing: the Google-news sitemap https://www.nbcsports.com/news-articles-sitemap-content.xml (one GET, ~20 KB, the
last ~2 days of NBC Sports articles across sports with news:title and publication time). /api/, /graphql/ and /login
are disallowed by robots.txt and are not used.

2025-26 family (byline Vaughn Dalzell; one per national-TV game):

    /betting/nba/news/cavaliers-vs-knicks-predictions-odds-recent-stats-trends-and-best-bets-for-february-24
    /betting/nba/news/timberwolves-at-nets-predictions-odds-recent-stats-trends-and-best-bets-for-november-3

Each has a "Rotoworld Best Bet" section with

  - sometimes the writer's own bet: "Vaughn Dalzell (@VmoneySports) likes the Nets to cover the first quarter
    spread" -> kind=expert, author = the writer named there (quarter / half / prop bets are skipped by the parser);
  - always the model's three lines after "Here are the best bets our model is projecting ...":
        Moneyline: Rotoworld Bet is leaning towards a play on the Cavaliers' Moneyline
        Spread: Rotoworld Bet is recommending a play on the Cavaliers -3.5 ATS
        Total: Rotoworld Bet is leaning towards a play on the Game Total OVER 231.5
        (Nov 2025 wording: "Moneyline: Timberwolves ML (medium confidence)")
    -> kind=model, author MODEL (the article says these are the model's, not the byline's). "... is staying away
    from a play" and a block in which any line names a team not in the game (a template copied from another preview, seen
    2026-03-31) gives no model pick at all.

The NFL 2026 pages ("prediction-odds-expert-picks-...", byline "Rotoworld Bet Staff", "NBC Sports is leaning
towards a play on ...") use the same model block, so that wording is read too. Slug date ("february-24") must be the
slate date; without one the article must be published in the 36 h before tip.
"""
from __future__ import annotations

import datetime as dt
import re
import urllib.error

from .. import teams
from ..core import pick
from . import common as C

SITE = "nbcsports"
NAME = "NBC Sports"
SITEMAP = "https://www.nbcsports.com/news-articles-sitemap-content.xml"
MODEL = "NBC Sports Rotoworld Bet model"

_NBA = re.compile(r"nbcsports\.com/(?:betting/)?nba/news/", re.I)
_WANT = re.compile(r"predict|best-bets|picks|preview", re.I)
_SKIP = re.compile(r"prop|parlay|sgp|futures|mvp|rookie|award|draft|power-rankings|odds-to-win|win-total|"
                   r"championship|most-improved|sixth-man|ladder|promo|bonus", re.I)
_MODEL_START = re.compile(r"best bets our model is projecting|our model calculates projections", re.I)
_MODEL_LINE = re.compile(r"^\s*(Moneyline|Spread|Total|Over/Under)\s*:\s*(.+)$", re.I | re.M)
_MODEL_VERB = re.compile(r"^(?:Rotoworld Bet|NBC Sports|Our model|The model)\s+is\s+(?:leaning\s+(?:towards|toward|to)|"
                         r"recommending|backing|projecting|going with)\s+(?:a\s+play\s+on\s+)?(?:the\s+)?", re.I)
_CONF = re.compile(r"\(\s*(low|medium|high)\s+confidence\s*\)", re.I)
_WRITER = re.compile(r"\b([A-Z][\w.'’-]+(?:[ \t]+[A-Z][\w.'’-]+){1,2})[ \t]+\(@\w+\)\s+(?:likes|loves|is backing|backs|"
                     r"is taking|takes|is on|is playing|plays|is betting|bets|is leaning|leans)\s+(?:on\s+|towards?\s+)?"
                     r"(?:the\s+)?([^:\n]{3,160})")
_END = re.compile(r"Want even more NBA|Follow our experts on socials|\nMentions\n")
MARKET = {"moneyline": "moneyline", "spread": "spread", "total": "total", "over/under": "total"}


def candidates(xml: str, date: dt.date, games) -> list[tuple[str, object]]:
    out = []
    for e in C.listing(xml):
        url, title = e["url"], e["title"] or ""
        if not _NBA.search(url) or _SKIP.search(url):
            continue
        slug = url.rstrip("/").rsplit("/", 1)[-1]
        if not _WANT.search(slug):
            continue
        g = C.game_for(title, games) or C.game_for(slug, games)
        if g and C.for_date(slug, e["published"], g, date, hours=36):
            out.append((url, g))
    return out


def _model_bet(s: str) -> tuple[str | None, str | None]:
    """ "Rotoworld Bet is leaning towards a play on the Cavaliers' Moneyline" -> ("Cavaliers Moneyline", None),
    "Timberwolves ML (medium confidence)" -> ("Timberwolves ML", "medium"); a pass -> (None, None)."""
    if re.search(r"staying away|no play|pass\b", s, re.I):
        return None, None
    conf = _CONF.search(s)
    s = _CONF.sub(" ", s)
    s = _MODEL_VERB.sub("", s.strip())
    s = re.sub(r"[’']s?\s+(?=Moneyline|ML\b)", " ", s)              # "Cavaliers' Moneyline"
    s = re.sub(r"\bGame\s+Total\s+", "", s, flags=re.I)             # "Game Total OVER 231.5"
    s = re.sub(r"\b(OVER|UNDER)\b", lambda m: m.group(1).title(), s)
    s = re.sub(r"\s+ATS\b", "", s).strip().rstrip(".")
    return s, (conf.group(1).lower() if conf else None)


def model_picks(body: str, g, url: str) -> tuple[list[dict], list[str]]:
    m = _MODEL_START.search(body)
    if not m:
        return [], []
    block = body[m.start():m.start() + 2500]
    others = [n for ab, (_, n, _) in teams.TEAMS.items() if ab not in (g.away, g.home)]
    if any(re.search(r"(?<![A-Za-z])" + re.escape(n) + r"(?![a-z])", ln.group(2)) for ln in _MODEL_LINE.finditer(block)
           for n in others):
        return [], []         # a line names another game's team: the block was copied from another preview
    out, used, seen = [], [], set()
    for lm in _MODEL_LINE.finditer(block):
        want = MARKET[lm.group(1).lower()]
        bet, conf = _model_bet(lm.group(2))
        p = C.bet_pick(bet, g) if bet else None
        if not p or p["market"] != want or want in seen:
            continue
        seen.add(want)
        out.append(pick(g, f"{SITE}.art", MODEL, "model", p["market"], p["side"], line=p["line"],
                        note="article (model best bet" + (f", {conf} confidence)" if conf else ")"), url=url))
        used.append(lm.group(0).strip())
    return out, used


def writer_picks(body: str, g, url: str) -> tuple[list[dict], list[str]]:
    """ "Vaughn Dalzell (@VmoneySports) likes the Nets +6.5 ..." -> kind=expert pick by that writer (full game only)."""
    out, used, seen = [], [], set()
    for m in _WRITER.finditer(body):
        bet = re.split(r"\s+(?:for|because|as|since|tonight|in this|with)\b|[,;:“\"]", m.group(2))[0]
        bet = re.sub(r"\bto\s+cover\b", "", bet)
        p = C.bet_pick(bet, g)
        if not p or p["market"] in seen:
            continue
        seen.add(p["market"])
        out.append(pick(g, f"{SITE}.art", m.group(1), "expert", p["market"], p["side"], line=p["line"],
                        note="article (writer best bet)", url=url))
        used.append(m.group(0)[:200])
    return out, used


def parse(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    body = C.text(page)
    end = _END.search(body)
    body = body[:end.start()] if end else body
    wp, wu = writer_picks(body, g, url)
    mp, mu = model_picks(body, g, url)
    return C.article(g, SITE, url, md, wp + mp, wu + mu)


def find(f, date, games):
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
