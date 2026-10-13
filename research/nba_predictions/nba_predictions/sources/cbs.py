"""CBS Sports NBA expert picks (https://www.cbssports.com/nba/expert-picks/YYYYMMDD/).

The grid carries one expert ("CBS Sports Staff") with a spread pick and an over/under pick per game, e.g.
"CLE -2.5" / "u 240.5". The pick text states the picked team and its line, so the line is taken from the pick
itself (picked side's view). No moneyline pick and no win probability is published. The SportsLine box on the
page only lists expert profiles (no picks), so there is no model row. A date with no picks shows
"Picks are not available for this date" (typical in preseason) -> [].
"""
from __future__ import annotations

import re

from .. import teams
from ..core import exhibition_aliases, match_game, pick

SOURCE = "cbs"
NAME = "CBS Sports expert picks"
URL = "https://www.cbssports.com/nba/expert-picks/{d:%Y%m%d}/"
AUTHOR = "CBS Sports Staff"


def _teams_of(html_row: str) -> list[str]:
    return re.findall(r'<span class="team"><a [^>]*>\s*([^<]+?)\s*</a>', html_row)


def _parse(html: str):
    """Yield (away_text, home_text, [button texts]) per grid row (regex split; the grid is flat and regular)."""
    body = html.split('class="picks-tbody"', 1)
    if len(body) < 2:
        return
    rows = re.split(r'<div class="picks-tr">', body[1])[1:]
    for r in rows:
        tm = _teams_of(r)
        btns = [" ".join(b.split()) for b in re.findall(r'BetButton-text">\s*([^<]*?)\s*</div>', r)]
        if len(tm) >= 2:
            yield tm[0], tm[1], [b for b in btns if b]


def fetch(f, date, games):
    html = f.get(URL.format(d=date))
    if "picks-tbody" not in html:  # "Picks are not available for this date"
        return []
    alias = exhibition_aliases(games)
    url = URL.format(d=date)
    out = []
    for away_t, home_t, btns in _parse(html):
        a, h = teams.resolve(away_t, alias), teams.resolve(home_t, alias)
        g = match_game(games, a, h)
        if not g or {g.away, g.home} != {a, h}:
            continue
        seen = set()
        for b in btns:
            m = re.fullmatch(r"([ou])\s*([\d.]+)", b, re.I)
            if m:
                if "total" in seen:
                    continue
                seen.add("total")
                out.append(pick(g, SOURCE, AUTHOR, "expert", "total", "over" if m.group(1).lower() == "o" else "under",
                                line=float(m.group(2)), url=url))
                continue
            m = re.fullmatch(r"(.+?)\s+([+-]?[\d.]+|PK|EVEN|pk)", b)
            if not m:
                continue
            t = teams.resolve(m.group(1), alias)
            side = g.side_of(t)
            if side is None or "spread" in seen:
                continue
            seen.add("spread")
            ln = 0.0 if not re.search(r"\d", m.group(2)) else float(m.group(2))
            out.append(pick(g, SOURCE, AUTHOR, "expert", "spread", side, line=ln, url=url))
    return out
