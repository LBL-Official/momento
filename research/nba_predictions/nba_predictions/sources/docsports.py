"""Doc's Sports free NBA picks (kind=expert, author = the handicapper named in the article).

Listing  https://www.docsports.com/free-picks/nba/  (20 articles/page, newest first; older: ?start=20, 40, ...)
Article  .../free-picks/nba/<year>/<away>-vs-<home>-prediction-<M>-<D>-<YYYY>-preview-and-pick.html

The slug carries both teams and the GAME date (the article is typically published 0-2 days earlier, so the page date is
not used); an article is taken only if its slug date == `date` and its two teams match a slate game. One GET per
matching article. Text pattern: "<Name>'s Pick: Take San Antonio (-5.5)" -> spread pick, line from the picked side's
view as printed (-5.5 = San Antonio lays 5.5). "Take Over/Under (N)" -> total; "(ML)" / American price -> moneyline
(patterns not yet seen on the site are handled defensively). Player-prop articles are skipped. No probability is stated.
Preseason: the site has no preseason game articles (the listing's newest article is the last Finals game) -> [].
"""
from __future__ import annotations

import html
import json
import re
import datetime as dt

from ..core import exhibition_aliases, match_game, pick
from .. import teams as T

SOURCE = "docsports"
NAME = "Doc's Sports free picks"
LIST_URL = "https://www.docsports.com/free-picks/nba/"
MAX_LIST_PAGES = 3

_HREF = re.compile(r'href="(?:https?:)?(?://www\.docsports\.com)?(/free-picks/nba/\d{4}/([a-z0-9-]+)\.html)"')
_SLUG = re.compile(r"^(.+?)-vs-(.+?)-prediction-(\d{1,2})-(\d{1,2})-(\d{4})")
_PICK = re.compile(r"([A-Z][A-Za-z.\- ]{2,40}?)'s Pick:\s*(?:Take\s+)?([^\n<]+)")
_SPREAD = re.compile(r"^(.*?)\s*\(\s*([+-]\s*\d+(?:\.\d+)?)\s*\)")
_TOTAL = re.compile(r"\b(Over|Under)\b\s*\(?\s*(\d+(?:\.\d+)?)", re.I)


def _slug_info(slug: str):
    m = _SLUG.match(slug)
    if not m:
        return None
    try:
        d = dt.date(int(m.group(5)), int(m.group(3)), int(m.group(4)))
    except ValueError:
        return None
    return m.group(1).replace("-", " "), m.group(2).replace("-", " "), d


def _articles(listing: str) -> dict[str, tuple]:
    out = {}
    for path, slug in _HREF.findall(listing):
        if "prop" in slug:
            continue
        info = _slug_info(slug)
        if info:
            out["https://www.docsports.com" + path] = info
    return out


def _text(page: str) -> str:
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", page, flags=re.S)
    t = re.sub(r"<(?:br|/p|/div|/li|/h\d)[^>]*>", "\n", t)
    return html.unescape(re.sub(r"<[^>]+>", "", t))


def _jsonld_author(page: str) -> str | None:
    for m in re.finditer(r'<script[^>]*ld\+json[^>]*>(.*?)</script>', page, flags=re.S):
        try:
            d = json.loads(m.group(1))
        except ValueError:
            continue
        if isinstance(d, dict) and d.get("@type") == "NewsArticle":
            a = d.get("author")
            if isinstance(a, dict) and a.get("name"):
                return a["name"]
    return None


def _parse_pick(txt: str, g, extra):
    """-> (market, side, line) or None."""
    txt = txt.strip().rstrip(".")
    mt = _TOTAL.search(txt)
    if mt and not T.resolve(txt.split("(")[0], extra):
        return "total", mt.group(1).lower(), float(mt.group(2))
    ms = _SPREAD.match(txt)
    team = T.resolve(ms.group(1) if ms else re.sub(r"\b(ML|moneyline)\b", "", txt, flags=re.I).split("(")[0], extra)
    side = g.side_of(team)
    if not side:                                  # city-only ambiguity ("New York", "Los Angeles"): match the game's names
        label = re.sub(r"[^a-z0-9]", "", (ms.group(1) if ms else txt.split("(")[0]).lower())
        hits = [sd for sd, nm in (("away", g.away_name), ("home", g.home_name))
                if label and re.sub(r"[^a-z0-9]", "", nm.lower()).startswith(label)]
        side = hits[0] if len(hits) == 1 else None
    if not side:
        return None
    if ms:
        v = float(ms.group(2).replace(" ", ""))
        if abs(v) >= 100:                       # an American price, not a spread
            return "moneyline", side, None
        return "spread", side, v
    if re.search(r"\b(ML|moneyline)\b", txt, re.I):
        return "moneyline", side, None
    return None


def fetch(f, date, games):
    if not games:
        return []
    extra = exhibition_aliases(games)
    # 1. find article URLs for `date`
    wanted: dict[str, object] = {}
    for n in range(MAX_LIST_PAGES):
        url = LIST_URL if n == 0 else f"{LIST_URL}?start={20 * n}"
        try:
            arts = _articles(f.get(url))
        except Exception:
            break
        if not arts:
            break
        for u, (t1, t2, d) in arts.items():
            if d != date:
                continue
            g = match_game(games, T.resolve(t1, extra), T.resolve(t2, extra))
            if g and u not in wanted:
                wanted[u] = g
        if min(d for _, _, d in arts.values()) < date:
            break
    # 2. one GET per matching article
    out, seen = [], set()
    for u, g in wanted.items():
        try:
            page = f.get(u)
        except Exception:
            continue
        txt = _text(page)
        default_author = _jsonld_author(page)
        for m in _PICK.finditer(txt):
            author = (m.group(1) or default_author or "").strip()
            parsed = _parse_pick(m.group(2), g, extra)
            if not author or not parsed:
                continue
            market, side, line = parsed
            key = (g.event_id, author, market)
            if key in seen:
                continue
            seen.add(key)
            out.append(pick(g, SOURCE, author, "expert", market, side, line=line,
                            note=f"article pick: {m.group(2).strip()[:60]}", url=u))
    return out
