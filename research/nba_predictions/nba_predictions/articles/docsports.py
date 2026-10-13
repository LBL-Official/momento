"""Doc's Sports free NBA preview-and-pick articles (metadata only; the picks come from sources/docsports.py).

Listing  https://www.docsports.com/free-picks/nba/  (first page only: 20 newest articles, one GET)
Article  .../free-picks/nba/<year>/<away>-vs-<home>-prediction-<M>-<D>-<YYYY>-preview-and-pick.html
The slug carries both teams and the GAME date; an article is kept when that date == `date` and both teams match one
slate game (URL parsing is shared with sources/docsports.py). One GET per kept article.

sources/docsports.py already turns the same articles into picks (source "docsports"), so to avoid counting each pick
twice the article records here carry picks=[]; pick_lines still holds the "<Name>'s Pick: Take ..." line(s) for audit.
datePublished on the site is "2026-06-11T08:35CST" (not ISO); it is normalised to "2026-06-11T08:35:00-06:00".
Preseason: the site publishes no preseason NBA articles (newest listing entry is the last Finals game) -> [].
"""
from __future__ import annotations

import re
import urllib.error

from ..core import exhibition_aliases, match_game
from .. import teams as T
from ..sources import docsports as S
from . import common

SITE = "docsports"
NAME = "Doc's Sports articles"
LISTING = S.LIST_URL
_TZ = {"EST": "-05:00", "EDT": "-04:00", "CST": "-06:00", "CDT": "-05:00", "MST": "-07:00", "MDT": "-06:00",
       "PST": "-08:00", "PDT": "-07:00"}
_PICK_LINE = re.compile(r"[A-Z][A-Za-z.\- ]{2,40}?'s Pick:\s*[^\n]{1,160}")


def iso(s: str | None) -> str | None:
    """'2026-06-11T08:35CST' -> '2026-06-11T08:35:00-06:00'; ISO input is returned unchanged."""
    if not s:
        return s
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(:\d{2})?\s*([A-Z]{3})", s.strip())
    if m and m.group(3) in _TZ:
        return f"{m.group(1)}{m.group(2) or ':00'}{_TZ[m.group(3)]}"
    return s


def candidates(listing: str, date, games) -> list[tuple[str, object]]:
    extra = exhibition_aliases(games)
    out = []
    for url, (t1, t2, d) in S._articles(listing).items():
        if d != date:
            continue
        g = match_game(games, T.resolve(t1, extra), T.resolve(t2, extra))
        if g:
            out.append((url, g))
    return out


def parse(page: str, url: str, g) -> dict | None:
    if common.blocked(page):
        return None
    md = common.meta(page)
    md["published"], md["modified"] = iso(md.get("published")), iso(md.get("modified"))
    body = common.text(page)
    lines = list(dict.fromkeys(m.group(0).strip() for m in _PICK_LINE.finditer(body)))
    if not md.get("author") and lines:
        md["author"] = lines[0].split("'s Pick:")[0].strip()
    return common.article(g, SITE, url, md, [], lines)


def find(f, date, games):
    if not games:
        return []
    out = []
    for url, g in candidates(f.get(LISTING), date, games):
        try:
            page = f.get(url)
        except (urllib.error.URLError, OSError):       # HTTPError (401/403/404/429) included: skip, no retry
            continue
        a = parse(page, url, g)
        if a:
            out.append(a)
    return out
