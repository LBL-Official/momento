"""Polymarket NBA player props (public gamma API). Prop markets carry sportsMarketType points / rebounds /
assists / ... and a question "Player: Points O/U 30.5"; p_over = the YES price (best bid/ask mid when quoted)."""
from __future__ import annotations

import json

from .. import core, games as G

SOURCE = "polymarket"
NAME = "Polymarket player props"
KIND = "exchange"
EVERY = 30
URL = "https://gamma-api.polymarket.com/events?tag_slug=nba&closed=false&limit=200&offset={o}"
TYPES = {"points": "pts", "rebounds": "reb", "assists": "ast", "threes": "fg3m", "three_pointers": "fg3m",
         "pra": "pra", "steals": "stl", "blocks": "blk"}


def parse(events: list[dict], ctx: core.Ctx) -> list[dict]:
    out = []
    for e in events:
        tm = e.get("teams") or []
        away = next((G.tri(t.get("abbreviation")) for t in tm if t.get("ordering") == "away"), None)
        home = next((G.tri(t.get("abbreviation")) for t in tm if t.get("ordering") == "home"), None)
        props = [m for m in e.get("markets", []) if (m.get("sportsMarketType") or "") in TYPES]
        if not props or not (away or home):
            continue
        g = G.match_game(ctx.games, away or home, home if away else None, core.parse_ts(e.get("startTime")))
        if not g:
            continue
        for m in props:
            q = m.get("question") or ""
            name = q.split(":")[0].strip()
            stat = TYPES[m["sportsMarketType"]]
            line = m.get("line")
            if line is None:
                try:
                    line = float(q.rsplit(" ", 1)[-1])
                except ValueError:
                    continue
            try:
                bb, ba = float(m.get("bestBid")), float(m.get("bestAsk"))
                p = (bb + ba) / 2 if 0 < ba and ba >= bb else None
            except (TypeError, ValueError):
                p = None
            if p is None:
                try:
                    p = float(json.loads(m.get("outcomePrices") or "[]")[0])
                except (ValueError, IndexError, TypeError):
                    p = None
            out.append(core.line_rec(SOURCE, KIND, g["game_id"], ctx.reg.resolve(SOURCE, name, None), stat, line,
                                     p_over=p, over=None if p is None else f"c{p * 100:.0f}", name=name,
                                     note=m.get("slug")))
    return out


def fetch(ctx: core.Ctx) -> dict:
    evs, o = [], 0
    while True:
        page = ctx.f.json(URL.format(o=o))
        evs += page
        if len(page) < 200 or o >= 800:
            break
        o += 200
    return {"lines": parse(evs, ctx), "picks": []}
