"""Dabble pick'em (public api.dabble.com): active competitions -> NBA fixtures -> each fixture's DFS player props.

One request per NBA fixture per poll. Dabble shows one line per player stat with a flat price (2.0 on every
line seen), so over / under stay None.
"""
from __future__ import annotations

from .. import core, games as G

SOURCE = "dabble"
NAME = "Dabble"
KIND = "dfs"
EVERY = 30
COMPS = "https://api.dabble.com/competitions/active"
FIXTURES = "https://api.dabble.com/competitions/{cid}/sport-fixtures"
DETAILS = "https://api.dabble.com/sportfixtures/details/{fid}?filter=dfs-enabled"


def _stat(stats: list[str]) -> str:
    return core.stat_code("".join(s.replace("_", "") for s in stats)) if stats else "x:"


def parse_details(d: dict, g: dict, ctx: core.Ctx) -> list[dict]:
    seen, out = set(), []
    for p in d.get("playerProps", []):
        k = (p.get("playerId"), p.get("marketId"))
        if k in seen or not p.get("isDisplayed", True):
            continue
        seen.add(k)
        team = G.tri(p.get("teamAbbreviation") or p.get("teamName"))
        name = p.get("playerName")
        out.append(core.line_rec(SOURCE, KIND, g["game_id"], ctx.reg.resolve(SOURCE, name, team, p.get("playerId")),
                                 _stat(p.get("stats") or []), p.get("value"), name=name, team=team,
                                 site_pid=p.get("playerId")))
    return out


def fetch(ctx: core.Ctx) -> dict:
    comps = ctx.f.json(COMPS).get("data", {}).get("activeCompetitions", [])
    nba = [c for c in comps if c.get("code") == "NBA" and "future" not in (c.get("name") or "").lower()]
    out = []
    for c in nba:
        for fx in ctx.f.json(FIXTURES.format(cid=c["id"])).get("data", []):
            name = fx.get("name") or ""
            t = name.split(" @ ") if " @ " in name else name.split(" vs ")
            if len(t) != 2:
                continue
            g = G.match_game(ctx.games, G.tri(t[0]), G.tri(t[1]), core.parse_ts(fx.get("advertisedStart")))
            if not g:
                continue
            out += parse_details(ctx.f.json(DETAILS.format(fid=fx["id"])).get("data", {}), g, ctx)
    return {"lines": out, "picks": []}
