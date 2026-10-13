"""TeamRankings official model picks (free "picks" tables): game winner, against the spread, over/under, and
money-line value, each with the model's stated probability and a 1-5 star confidence.

URLs (one GET each): /nba-win-picks/, /nba-ats-picks/, /nba-over-under-picks/, /nba-money-line-picks/.
The tables list the upcoming slate plus the last few days with the day in a sortable "YYYY-MM-DD HH:MM:SS" (ET)
attribute; only rows on the requested date are kept. The tables are EMPTY outside the regular season
(TeamRankings makes no preseason NBA picks), in which case fetch returns [].

  win picks   market=moneyline  author="TeamRankings model"            prob = stated win probability of the pick
  ATS         market=spread     author="TeamRankings model"            line = picked side's line, prob = cover probability
  O/U         market=total      author="TeamRankings model"            line = total, prob = stated probability
  ML value    market=moneyline  author="TeamRankings ML value"        no prob (the page gives % value vs the market);
                                                                        "LAY OFF" rows are not picks
"""
from __future__ import annotations

import html
import re

from .. import teams
from ..core import exhibition_aliases, match_game, pick

SOURCE = "teamrankings"
NAME = "TeamRankings model"
BASE = "https://www.teamrankings.com"
PAGES = {"win": "/nba-win-picks/", "ats": "/nba-ats-picks/", "ou": "/nba-over-under-picks/", "ml": "/nba-money-line-picks/"}

_LOCAL = {"oklacity": "OKC", "okla": "OKC", "was": "WSH", "wsh": "WSH", "nyk": "NY", "sas": "SA", "uta": "UTAH",
          "gsw": "GS", "nop": "NO", "no": "NO", "bk": "BKN"}


def _team(text, extra):
    key = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    return _LOCAL.get(key) or teams.resolve(text, extra)


def _t(s: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())


def _rows(page: str):
    i = page.find("<tbody>")
    j = page.find("</tbody>", i)
    for r in re.findall(r"<tr[^>]*>(.*?)</tr>", page[i:j] if i >= 0 else "", re.S):
        tds = re.findall(r"<td([^>]*)>(.*?)</td>", r, re.S)
        if len(tds) >= 6:
            yield tds


def _sort(attrs: str):
    m = re.search(r'data-sort="([^"]*)"', attrs)
    return m.group(1) if m else ""


def _prob(attrs: str, text: str):
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", text)
    return float(m.group(1)) / 100 if m else None


def _opp(text: str):
    """'vs Tampa Bay' / 'Tampa Bay at Dallas' / 'TB at DAL' -> list of team strings."""
    parts = re.split(r"\s+(?:vs\.?|at|@)\s+|^(?:vs\.?|at|@)\s+", text.strip(), flags=re.I)
    return [p for p in parts if p]


def _game(games, extra, pick_team, opp_text):
    names = [_team(n, extra) for n in _opp(opp_text)]
    names = [n for n in names if n]
    if pick_team:
        return match_game(games, pick_team, names[0] if names and names[0] != pick_team else
                          (names[1] if len(names) > 1 else None))
    return match_game(games, names[0], names[1]) if len(names) == 2 else None


def fetch(f, date, games):
    extra = exhibition_aliases(games)
    out = []
    for kind, path in PAGES.items():
        url = BASE + path
        try:
            page = f.get(url)
        except Exception:
            continue
        seen = set()
        for tds in _rows(page):
            day = _sort(tds[0][0])[:10]
            if day != date.isoformat():
                continue
            label = _t(tds[2][1])
            if not label or label.upper() == "LAY OFF" or label == "--":
                continue
            stars = re.search(r"tr_stars_(\d)", tds[4][1])
            note = f"TR confidence {stars.group(1)}/5" if stars else None
            prob = _prob(tds[5][0] + tds[5][1], _t(tds[5][1]))
            if kind == "win":
                team = _team(label, extra)
                g = _game(games, extra, team, _t(tds[3][1]))
                if not g or not g.side_of(team):
                    continue
                rec = (g, "TeamRankings model", "moneyline", g.side_of(team), None, prob, note)
            elif kind in ("ats", "ml"):
                m = re.match(r"(?:\d+\s+)?(.+?)\s+([+-]\d+(?:\.\d+)?|PK|pk)$", label)
                if not m:
                    continue
                team = _team(m.group(1), extra)
                g = _game(games, extra, team, _t(tds[3][1]))
                if not g or not g.side_of(team):
                    continue
                if kind == "ats":
                    ln = 0.0 if m.group(2).upper() == "PK" else float(m.group(2))
                    rec = (g, "TeamRankings model", "spread", g.side_of(team), ln, prob, note)
                else:
                    val = _t(tds[5][1])
                    rec = (g, "TeamRankings ML value", "moneyline", g.side_of(team), None, None,
                           f"price {m.group(2)}, value {val}" + (f", {note}" if note else ""))
            else:  # over / under
                m = re.match(r"(?:\d+\s+)?(Over|Under)\s+(\d+(?:\.\d+)?)$", label, re.I)
                if not m:
                    continue
                names = [_team(n, extra) for n in _opp(_t(tds[3][1]))]
                g = match_game(games, names[0], names[1]) if len(names) == 2 and all(names) else None
                if not g:
                    continue
                rec = (g, "TeamRankings model", "total", m.group(1).lower(), float(m.group(2)), prob, note)
            g, author, market, side, line, p, nt = rec
            key = (g.event_id, author, market)
            if key in seen:
                continue
            seen.add(key)
            out.append(pick(g, SOURCE, author, "model", market, side, line=line, prob=p, note=nt, url=url))
    return out
