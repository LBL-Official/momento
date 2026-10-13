"""DRatings NBA predictor: model win probabilities + projected scores (kind=model, author "DRatings").

Pages (server-rendered tables, no JSON blob):
  upcoming   https://www.dratings.com/predictor/nba-basketball-predictions/            (next game day only)
             https://www.dratings.com/predictor/nba-basketball-predictions/upcoming/N  (N-th game day)
  completed  https://www.dratings.com/predictor/nba-basketball-predictions/completed/N  (20 games/page, newest first)

Row layout: first team = AWAY, second = HOME (verified against ESPN). Win% column = DRatings win probability,
points column = projected score (upcoming) or the FINAL score (completed; the projection is not kept there).
The tip time is the <time datetime> attribute (UTC) -> ET calendar date, matched to the slate via match_game.

Emitted picks:
  moneyline  side with the higher win probability, prob = that probability (upcoming and completed rows)
  spread     DERIVED (upcoming rows only): projected margin vs the "vegas-sportsbook" line shown; no prob
  total      DERIVED (upcoming rows only): projected total vs the "vegas-sportsbook" line shown; no prob
The site states no ATS / O-U pick (only an unsided "Bet Value" tick), hence the derivation, flagged in note.
Preseason games are not listed by DRatings (the first upcoming day is the regular-season opener) -> [].
"""
from __future__ import annotations

import html
import re
import datetime as dt

from ..core import ET, exhibition_aliases, match_game, pick
from .. import teams as T

SOURCE = "dratings"
NAME = "DRatings predictor (model)"
AUTHOR = "DRatings"
BASE = "https://www.dratings.com/predictor/nba-basketball-predictions/"
MAX_UPCOMING_PAGES = 4
MAX_COMPLETED_PAGES = 3

_TR = re.compile(r"<tr>(.*?)</tr>", re.S)
_TD = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_TIME = re.compile(r'<time[^>]*datetime="([^"]+)"')
_TEAM = re.compile(r'<a href="/teams/nba-basketball-ratings/[^"]*">([^<]+)</a>')
_BOOK = re.compile(r'<div class="(offshore|vegas)-sportsbook">(.*?)</div>', re.S)
_SPREAD = re.compile(r"^([+-]?\d+(?:½)?)([+-]\d{2,4})$")
_TOTAL = re.compile(r"^([ou])(\d+(?:½)?)([+-]\d{2,4})$")


def _num(s: str) -> float:
    return float(s.replace("½", ".5")) if "½" in s else float(s)


def _lines(cell: str) -> list[str]:
    t = re.sub(r"<br\s*/?>", "\n", cell)
    t = html.unescape(re.sub(r"<[^>]+>", "", t))
    return [x.strip() for x in t.split("\n") if x.strip()]


def _book_lines(cell: str) -> dict[str, list[str]]:
    return {k: _lines(v) for k, v in _BOOK.findall(cell)}


def _rows(seg: str) -> list[dict]:
    out = []
    for tr in _TR.findall(seg):
        m = _TIME.search(tr)
        if not m:
            continue
        tds = _TD.findall(tr)
        names = _TEAM.findall(tr)
        if len(tds) < 6 or len(names) < 2:
            continue
        try:
            tip = dt.datetime.fromisoformat(m.group(1).replace("Z", "+00:00"))
        except ValueError:
            continue
        win = [x.rstrip("%") for x in _lines(tds[2])]
        if len(win) != 2:
            continue
        try:
            pa, ph = float(win[0]) / 100, float(win[1]) / 100
        except ValueError:
            continue
        out.append({"tip": tip, "et_date": tip.astimezone(ET).date(), "away": names[0].strip(),
                    "home": names[1].strip(), "p_away": pa, "p_home": ph, "cells": tds})
    return out


def _split(page: str) -> tuple[str, str]:
    i = page.find("Completed Games")
    return (page[:i], page[i:]) if i >= 0 else (page, "")


def _upcoming_extra(r: dict) -> dict:
    """Projected score + the vegas-sportsbook spread/total lines from an upcoming row."""
    c = r["cells"]
    ex = {"proj": None, "spread": None, "total": None}
    pts = _lines(c[5])
    if len(pts) == 2:
        try:
            ex["proj"] = (float(pts[0]), float(pts[1]))   # (away, home)
        except ValueError:
            pass
    book = "vegas"
    sp = _book_lines(c[4]).get(book) or _book_lines(c[4]).get("offshore") or []
    if len(sp) == 2:
        ma, mh = _SPREAD.match(sp[0]), _SPREAD.match(sp[1])
        if ma and mh:
            ex["spread"] = (_num(ma.group(1)), _num(mh.group(1)))   # (away line, home line)
    if len(c) > 7:
        tl = _book_lines(c[7]).get(book) or _book_lines(c[7]).get("offshore") or []
        if len(tl) == 2:
            mo, mu = _TOTAL.match(tl[0]), _TOTAL.match(tl[1])
            if mo and mu and mo.group(2) == mu.group(2) and mo.group(1) == "o" and mu.group(1) == "u":
                ex["total"] = _num(mo.group(2))
    return ex


def _emit(r: dict, games, extra, upcoming: bool, url: str) -> list[dict]:
    g = match_game(games, T.resolve(r["away"], extra), T.resolve(r["home"], extra))
    if not g or g.game_date != r["et_date"].isoformat():
        return []
    # orientation guard: the page's away team must be the slate's away team
    if T.resolve(r["away"], extra) != g.away:
        return []
    out = []
    ph, pa = r["p_home"], r["p_away"]
    ex = _upcoming_extra(r) if upcoming else {"proj": None, "spread": None, "total": None}
    ph_proj = pa_proj = None
    if ex["proj"]:
        pa_proj, ph_proj = ex["proj"]
    if ph != pa:
        side = "home" if ph > pa else "away"
        out.append(pick(g, SOURCE, AUTHOR, "model", "moneyline", side, prob=max(ph, pa),
                        proj_home=ph_proj, proj_away=pa_proj,
                        note=f"win prob away {pa:.1%} / home {ph:.1%}", url=url))
    if ph_proj is not None and ex["spread"] is not None:
        la, lh = ex["spread"]
        margin = ph_proj - pa_proj
        if margin + lh != 0:
            side = "home" if margin + lh > 0 else "away"
            out.append(pick(g, SOURCE, AUTHOR, "model", "spread", side, line=lh if side == "home" else la,
                            proj_home=ph_proj, proj_away=pa_proj,
                            note="derived: projected margin vs vegas-sportsbook line shown (site states no ATS pick)",
                            url=url))
    if ph_proj is not None and ex["total"] is not None:
        tot = ph_proj + pa_proj
        if tot != ex["total"]:
            out.append(pick(g, SOURCE, AUTHOR, "model", "total", "over" if tot > ex["total"] else "under",
                            line=ex["total"], proj_home=ph_proj, proj_away=pa_proj,
                            note=f"derived: projected total {tot:.1f} vs vegas-sportsbook line shown (site states no O/U pick)",
                            url=url))
    return out


def fetch(f, date, games):
    if not games:
        return []
    extra = exhibition_aliases(games)
    out: list[dict] = []
    seen = set()

    def add(ps):
        for p in ps:
            k = (p["event_id"], p["market"])
            if k not in seen:
                seen.add(k)
                out.append(p)

    # upcoming: one page per game day, ascending
    first_day = None
    for n in range(1, MAX_UPCOMING_PAGES + 1):
        url = BASE if n == 1 else f"{BASE}upcoming/{n}"
        try:
            page = f.get(url)
        except Exception:
            break
        rows = _rows(_split(page)[0])
        if not rows:
            break
        first_day = first_day or rows[0]["et_date"]
        for r in rows:
            if r["et_date"] == date:
                add(_emit(r, games, extra, True, url))
        if rows[-1]["et_date"] >= date:
            break
        if "upcoming/%d" % (n + 1) not in page:
            break
    # completed (post-tip; retains the pre-game win probability, not the projection)
    if date <= dt.datetime.now(ET).date():
        for n in range(1, MAX_COMPLETED_PAGES + 1):
            url = f"{BASE}completed/{n}"
            try:
                page = f.get(url)
            except Exception:
                break
            rows = _rows(_split(page)[1])
            if not rows:
                break
            for r in rows:
                if r["et_date"] == date:
                    add(_emit(r, games, extra, False, url))
            if min(r["et_date"] for r in rows) < date:
                break
    return out
