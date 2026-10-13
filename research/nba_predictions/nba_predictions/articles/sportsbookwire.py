"""USA TODAY Sportsbook Wire NBA previews (https://sportsbookwire.usatoday.com/story/sports/nba/...).

Listing: the Google-news sitemap https://sportsbookwire.usatoday.com/news-sitemap.xml (one GET, ~10-50 KB, the last
~48 h of all sports with news:title and publication time; the monthly archive sitemaps on gannett-cdn are ~1 MB and
are not used). Every NBA game gets one free preview with a named writer (Daniel Dobish, Ryan Dodson, Skyler Carlin,
Jess Root, Payton Shanks ...):

    /story/sports/nba/2026/03/31/cavaliers-at-lakers-odds-picks-and-predictions/89406666007/

The slug carries no game date (the path date is the publish day), so a preview counts for the slate when it was
published in the 36 h before tip. Prop articles ("best-prop-bets") are skipped.

The page ends in "<A> at <B> picks and predictions" with four headed blocks:

    Prediction          "Cavaliers 122, Lakers 117"                      -> projected score
    Moneyline           "Back the CAVALIERS (+110) ..." or "PASS."       -> moneyline (the bet is in capitals)
    Against the spread  "Take the 76ERS -2.5 (-110) ..." / "BET MAVERICKS +12.5 (-110)"
    Over/Under          "OVER 234.5 (-110) is worth a look" / "BET UNDER 222.5 (-110)."

A moneyline bet in capitals is the moneyline pick (carrying the projected score when it backs the same team);
a moneyline PASS leaves the projected winner as the moneyline pick (the README's final-score rule). Gannett pages
write unquoted HTML attributes, so <meta>/<script> tags are quoted before common.meta reads them.
"""
from __future__ import annotations

import re
import urllib.error

from ..core import pick
from . import common as C

SITE = "sportsbookwire"
NAME = "USA TODAY Sportsbook Wire"
SITEMAP = "https://sportsbookwire.usatoday.com/news-sitemap.xml"
_SKIP = re.compile(r"prop|parlay|sgp|futures|promo|first-basket", re.I)
_TAG = re.compile(r"<(meta|script)\b([^>]*)>", re.I)
_ATTR = re.compile(r"""(\s+[a-zA-Z:_-]+)=("[^"]*"|'[^']*'|[^\s"'>]+)""")
_HEADS = {"prediction": "score", "moneyline": "moneyline", "against the spread": "spread", "over/under": "total"}
_CAPS = re.compile(r"(?<![A-Za-z0-9])([A-Z0-9][A-Z0-9.' ]*[A-Z])(?![a-z])")
_CAPS_TOTAL = re.compile(r"\b(OVER|UNDER)\s+(\d{3}(?:\.5|\.0)?)\b")
_NUM = re.compile(r"^\s*([+-]\d{1,2}(?:\.5|\.0)?)(?![\d.])")


def _quote(page: str) -> str:
    """<meta property=og:title content="x"/> / <script type=application/ld+json> -> quoted attribute values."""
    def fix(m):
        attrs = _ATTR.sub(lambda a: a.group(0) if a.group(2)[0] in "\"'" else f'{a.group(1)}="{a.group(2)}"',
                          m.group(2).rstrip("/"))
        return f"<{m.group(1)}{attrs}>"
    return _TAG.sub(fix, page)


def _ts(s: str | None) -> str | None:
    """ "2026-10-12T17:46:17.13647211Z" -> at most 6 fractional digits, so fromisoformat reads it on every Python."""
    return re.sub(r"(\.\d{6})\d+", r"\1", s) if s else s


def candidates(xml: str, date, games) -> list[tuple[str, object]]:
    out = []
    for e in C.listing(xml):
        url = e["url"].strip()
        if "/sports/nba/" not in url or "odds-picks-and-predictions" not in url or _SKIP.search(url):
            continue
        slug = url.rstrip("/").split("/")[-2]
        g = C.game_for(slug, games) or C.game_for(e["title"] or "", games)
        if g and C.for_date(slug, _ts(e["published"]), g, date, hours=36) and (url, g) not in out:
            out.append((url, g))
    return out


def _sections(body: str) -> dict[str, list[str]]:
    """The picks block (after the last "... picks and predictions" line) -> {score|moneyline|spread|total: lines}."""
    lines = body.split("\n")
    start = max((i for i, ln in enumerate(lines) if ln.strip().lower().endswith("picks and predictions")), default=None)
    if start is None:
        return {}
    out, cur = {}, None
    for ln in lines[start + 1:]:
        s = ln.strip()
        if s.lower().startswith("for more sports betting") or s.lower().startswith("access more nba"):
            break
        key = _HEADS.get(s.lower().rstrip(":"))
        if key:
            cur = key
            out.setdefault(cur, [])
        elif cur and s:
            out[cur].append(s)
    return out


def _caps_team(text: str, g) -> tuple[str, str] | None:
    """First team named in capitals ("CAVALIERS", "76ERS", "TRAIL BLAZERS") -> (abbr, text after it)."""
    for m in _CAPS.finditer(text):
        phrase = m.group(1).strip()
        if len(phrase) < 3:
            continue
        named = C.teams_in(phrase, [g])
        if len(named) == 1:
            return named[0], text[m.end():]
    return None


def parse(page: str, url: str, g) -> dict | None:
    if C.blocked(page):
        return None
    page = _quote(page)
    md = C.meta(page)
    if C.paywalled(page):
        return C.article(g, SITE, url, md, [], [])
    author = md.get("author")
    secs = _sections(C.text(page))
    found: dict[str, tuple[dict, str]] = {}
    sc = None
    for ln in secs.get("score", [])[:2]:
        sc = C.parse_score(ln, g)
        if sc:
            score_line = ln
            break
    ml = " ".join(secs.get("moneyline", []))
    hit = _caps_team(ml, g) if not re.search(r"\bPASS\b", ml) else None
    if hit:
        side = g.side_of(hit[0])
        p = {"market": "moneyline", "side": side, "line": None}
        if sc and sc["side"] == side:
            p.update(proj_home=sc["proj_home"], proj_away=sc["proj_away"])
        found["moneyline"] = (p, ml[:200])
    elif sc:
        found["moneyline"] = (sc, score_line)
    ats = " ".join(secs.get("spread", []))
    hit = _caps_team(ats, g) if ats else None
    if hit:
        n = _NUM.match(hit[1])
        if n:
            found["spread"] = ({"market": "spread", "side": g.side_of(hit[0]), "line": float(n.group(1))}, ats[:200])
    tot = _CAPS_TOTAL.search(" ".join(secs.get("total", [])))
    if tot:
        found["total"] = ({"market": "total", "side": tot.group(1).lower(), "line": float(tot.group(2))},
                          " ".join(secs["total"])[:200])
    picks, used = [], []
    if author:
        for p, line in found.values():
            picks.append(pick(g, f"{SITE}.art", author, "expert", p["market"], p["side"], line=p["line"],
                              proj_home=p.get("proj_home"), proj_away=p.get("proj_away"),
                              note="article" + (f"; projected {g.away} {p['proj_away']}-{p['proj_home']} {g.home}"
                                                if p.get("proj_home") else ""), url=url))
            used.append(line)
    return C.article(g, SITE, url, md, picks, used)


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
