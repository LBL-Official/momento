"""Odds Shark computer picks (kind=model, author "OddsShark computer").

https://www.oddsshark.com/nba/computer-picks 301-redirects to https://www.covers.com/picks/nba (Odds Shark is
Covers-owned; the "Computer Picks powered by Odds Shark" tab is the old computer-picks table). The page is
server-rendered for "today" only: one card per game with
  * a Predicted Score (away row, home row), and
  * a table with ML / Total / Spread cells for each team; the cell(s) carrying class `game-prediction-winner`
    are the computer's pick on that market. Each cell shows its own line (e.g. "+2.5", "o6.5") and a percentage.
The percentage is next to a book deep-link (Novig) and its semantics (model probability vs book-implied price) are not
documented on the page, so it is NOT stored as prob; it is kept in note. The projected score is stored.

Spread/total sides are the site-highlighted pick, which is exactly "projected score vs the line shown"; if a card has
no highlight on a market, that market is skipped (nothing is guessed). `line` is from the picked side's view.

Only games on the page can be returned (today's cards); a card is kept only if its two teams match a slate game AND the
card's tip (UTC -> ET date) equals `date`. When the computer-picks block is empty (preseason: the page logs
"ComputerPicks content is null or empty") fetch returns [].
"""
from __future__ import annotations

import datetime as dt
import html
import re

from ..core import ET, exhibition_aliases, match_game, pick
from .. import teams as T

SOURCE = "oddsshark"
NAME = "Odds Shark computer picks"
AUTHOR = "OddsShark computer"
URL = "https://www.covers.com/picks/nba"          # target of the oddsshark.com/nba/computer-picks redirect

_CARD = re.compile(r'<div id="computer-picks-(\d+)" class="computer-picks-card[^"]*"[^>]*data-pick-teams="([^"]*)"', re.S)
_DATETIME = re.compile(r'<time class="GameCardHeader-datetime" datetime="([^"]+)"')
_TBODY = re.compile(r"<tbody>(.*?)</tbody>", re.S)
_TR = re.compile(r"<tr>(.*?)</tr>", re.S)
_TD = re.compile(r"<td([^>]*)>(.*?)</td>", re.S)
_TEAMNAME = re.compile(r'class="game-prediction-team-name">([^<]+)<')
_LINE = re.compile(r'game-prediction-line-text">([^<]*)<')
_PCT = re.compile(r'game-prediction-odds-text">([^<]*)<')
_SCORE = re.compile(r"<p>([\d.]+)</p>")


def _parse_card(chunk: str) -> dict | None:
    m = _TBODY.search(chunk)
    if not m:
        return None
    rows = []
    for tr in _TR.findall(m.group(1)):
        name = _TEAMNAME.search(tr)
        cells = {}
        for attrs, body in _TD.findall(tr):
            cm = re.search(r'class="([^"]*)"', attrs)
            cls = cm.group(1).split() if cm else []
            col = next((c for c in ("prediction-col", "ml-col", "total-col", "spread-col") if c in cls), None)
            if col:
                line, pct, sc = _LINE.search(body), _PCT.search(body), _SCORE.search(body)
                cells[col] = {"win": "game-prediction-winner" in cls,
                              "line": html.unescape(line.group(1)).strip() if line else "",
                              "pct": html.unescape(pct.group(1)).strip() if pct else "",
                              "score": float(sc.group(1)) if sc else None}
        if name and cells:
            rows.append({"name": html.unescape(name.group(1)).strip(), "cells": cells})
    return {"rows": rows} if len(rows) == 2 else None


def _signed(s: str) -> float | None:
    try:
        return float(s.replace("−", "-"))
    except ValueError:
        return None


def fetch(f, date, games):
    if not games:
        return []
    try:
        page = f.get("https://www.oddsshark.com/nba/computer-picks")   # follows the 301 to covers.com/picks/nba
    except Exception:
        return []
    extra = exhibition_aliases(games)
    marks = list(_CARD.finditer(page))
    out = []
    for i, mk in enumerate(marks):
        chunk = page[mk.start(): marks[i + 1].start() if i + 1 < len(marks) else len(page)]
        teams_attr = html.unescape(mk.group(2)).split(",")
        if len(teams_attr) != 2:
            continue
        dtm = _DATETIME.search(chunk)
        if not dtm:
            continue
        try:
            raw = re.sub(r"(\.\d{1,6})\d*", r"\1", html.unescape(dtm.group(1)))   # 7-digit fractions -> 6
            tip = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            continue
        if tip.astimezone(ET).date() != date:
            continue
        away_abbr, home_abbr = T.resolve(teams_attr[0], extra), T.resolve(teams_attr[1], extra)
        g = match_game(games, away_abbr, home_abbr)
        if not g or g.away != away_abbr:
            continue
        card = _parse_card(chunk)
        if not card:
            continue
        ra, rh = card["rows"]
        pa, ph = ra["cells"].get("prediction-col", {}).get("score"), rh["cells"].get("prediction-col", {}).get("score")
        base = dict(proj_home=ph, proj_away=pa, url=URL)
        for col, market in (("ml-col", "moneyline"), ("spread-col", "spread"), ("total-col", "total")):
            ca, ch = ra["cells"].get(col), rh["cells"].get(col)
            if not ca or not ch or (ca["win"] == ch["win"]):
                continue                                   # no unique highlighted side -> no pick
            wrow, wc = (("away", ca) if ca["win"] else ("home", ch))
            if market == "moneyline":
                out.append(pick(g, SOURCE, AUTHOR, "model", "moneyline", wrow,
                                note=f"computer pick (highlighted); shown pct away {ca['pct']} / home {ch['pct']}", **base))
            elif market == "spread":
                ln = _signed(wc["line"])
                if ln is None:
                    continue
                out.append(pick(g, SOURCE, AUTHOR, "model", "spread", wrow, line=ln,
                                note=f"computer pick (highlighted; projected score vs line shown); shown pct {wc['pct']}",
                                **base))
            else:
                mt = re.match(r"^([ou])\s*(\d+(?:\.\d+)?)$", wc["line"].lower())
                if not mt:
                    continue
                out.append(pick(g, SOURCE, AUTHOR, "model", "total", "over" if mt.group(1) == "o" else "under",
                                line=float(mt.group(2)),
                                note=f"computer pick (highlighted; projected score vs line shown); shown pct {wc['pct']}",
                                **base))
    return out
