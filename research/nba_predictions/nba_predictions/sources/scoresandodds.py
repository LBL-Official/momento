"""ScoresAndOdds consensus: public betting splits per side for spread / moneyline / total.

URL: https://www.scoresandodds.com/nba/consensus-picks?date=YYYY-MM-DD (date-specific; the page lists that day's
slate). Each game has three cards (moneyline / spread / total) with a % of bets bar and a % of money bar. The
pick is the majority side by bets (weight = share of bets, money share in note). Exact ties are skipped.

Expert picks (/nba/picks) are premium-only (roadblock redirect / "We do not yet have picks"), so no expert or
model rows are produced. Splits appear on the page only once the books post them, so an early run for a future
date can return [].
"""
from __future__ import annotations

import datetime as dt
import html
import re

from .. import teams
from ..core import ET, exhibition_aliases, match_game, pick

SOURCE = "scoresandodds"
NAME = "ScoresAndOdds (public consensus)"
URL = "https://www.scoresandodds.com/nba/consensus-picks?date={d}"

_LOCAL = {"was": "WSH", "wsh": "WSH", "nyk": "NY", "sas": "SA", "uta": "UTAH", "gsw": "GS", "nop": "NO", "no": "NO",
          "phx": "PHX", "bkn": "BKN"}


def _team(text, extra):
    key = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    return _LOCAL.get(key) or teams.resolve(text, extra)


def _pcts(card: str):
    """[(a_bets, b_bets), (a_money, b_money)] from the bar widths (the text of a very small side can be &nbsp;)."""
    bars = re.findall(r'percentage-([ab])" style="width:\s*(\d+(?:\.\d+)?)%', card)
    a = [float(w) for k, w in bars if k == "a"]
    b = [float(w) for k, w in bars if k == "b"]
    return list(zip(a, b))


def fetch(f, date, games):
    try:
        page = f.get(URL.format(d=date.isoformat()))
    except Exception:
        return []
    extra = exhibition_aliases(games)
    out = []
    for card in re.split(r'(?=<div class="trend-card consensus )', page)[1:]:
        mk = re.search(r'data-market="(moneyline|spread|total)"', card)
        tip = re.search(r'data-role="localtime" data-value="([^"]+)"', card)
        sides = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", x)).split())
                 for x in re.findall(r"<strong>(.*?)</strong>", card, re.S)[:2]]
        pc = _pcts(card)
        if not (mk and len(sides) == 2 and pc):
            continue
        if tip:  # the page can carry neighbouring days; keep this slate date only (ET)
            t = dt.datetime.fromisoformat(tip.group(1).replace("Z", "+00:00")).astimezone(ET)
            if t.date() != date:
                continue
        market = mk.group(1)
        bets = pc[0]
        money = pc[1] if len(pc) > 1 else None
        if market == "total":
            side = "over" if bets[0] > bets[1] else "under"
            ln = re.search(r"\(\s*[ou]?(\d+(?:\.\d+)?)\s*\)", sides[0])
            g = None
            # the total card has no team abbrs; take the game from the header's pennant names
            names = re.findall(r'<span class="team-name">\s*<span>([^<]+)</span>', card)
            ts = [_team(n, extra) for n in names[:2]]
            g = match_game(games, ts[0], ts[1]) if len(ts) == 2 else None
            if not g or not ln or bets[0] == bets[1]:
                continue
            idx = 0 if side == "over" else 1
            line = float(ln.group(1))
        else:
            t1, t2 = (_team(s.split("(")[0].strip(), extra) for s in sides)
            g = match_game(games, t1, t2)
            if not g or bets[0] == bets[1]:
                continue
            idx = 0 if bets[0] > bets[1] else 1
            side = g.side_of((t1, t2)[idx])
            line = None
            if market == "spread":
                m = re.search(r"\(([+-]?\d+(?:\.\d+)?)\)", sides[idx])
                if not m:
                    continue
                line = float(m.group(1))
        note = f"bets {bets[idx]:g}%"
        if money:
            note += f" / money {money[idx]:g}%"
        out.append(pick(g, SOURCE, "sao-consensus", "public", market, side, line=line,
                        weight=round(bets[idx] / 100, 4), note=note,
                        url=URL.format(d=date.isoformat())))
    return out
