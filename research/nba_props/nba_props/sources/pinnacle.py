"""Pinnacle player props (public guest arcadia API the pinnacle.com site reads, no account).

Matchups with special.category "Player Props" ("Victor Wembanyama Total Points"), priced in markets/straight
(type total: Over / Under participant prices). Pinnacle is the sharp reference book; p_over is de-vigged."""
from __future__ import annotations

from .. import core, games as G

SOURCE = "pinnacle"
NAME = "Pinnacle"
KIND = "book"
EVERY = 30
BASE = "https://guest.api.arcadia.pinnacle.com/0.1/leagues/487"


def parse(matchups: list[dict], markets: list[dict], ctx: core.Ctx) -> list[dict]:
    price = {}
    for m in markets:
        if m.get("type") == "total" and m.get("period") == 0:
            price[m["matchupId"]] = {p.get("participantId"): p for p in m.get("prices", []) if p.get("participantId")}
    out = []
    for mu in matchups:
        sp = mu.get("special") or {}
        if sp.get("category") != "Player Props" or mu["id"] not in price:
            continue
        desc = sp.get("description") or ""
        if " Total " not in desc:
            continue
        name, stat_label = desc.split(" Total ", 1)
        if "(" in name:                      # "Jayson Tatum (BOS)"
            name = name.split("(")[0]
        parts = {p.get("name"): p.get("id") for p in mu.get("participants", [])}
        pr = price[mu["id"]]
        o, u = pr.get(parts.get("Over")), pr.get(parts.get("Under"))
        if not o or not u:
            continue
        par = mu.get("parent") or {}
        side = {p.get("alignment"): G.tri(p.get("name")) for p in par.get("participants", [])}
        g = G.match_game(ctx.games, side.get("away"), side.get("home"), core.parse_ts(mu.get("startTime")))
        if not g:
            continue
        po, pu = core.american(o.get("price")), core.american(u.get("price"))
        out.append(core.line_rec("book:pinnacle", KIND, g["game_id"], ctx.reg.resolve(SOURCE, name.strip(), None),
                                 core.stat_code(stat_label), o.get("points"), over=po, under=pu,
                                 p_over=core.devig2(core.prob_of(po), core.prob_of(pu)), name=name.strip()))
    return out


def fetch(ctx: core.Ctx) -> dict:
    return {"lines": parse(ctx.f.json(BASE + "/matchups?brandId=0"), ctx.f.json(BASE + "/markets/straight"), ctx),
            "picks": []}
