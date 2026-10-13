"""PrizePicks board via the public partner API (partner-api.prizepicks.com; api.prizepicks.com is behind
DataDome and is not touched).

standard = the board line (variant main); goblin / demon are PrizePicks' easier / harder alternates at reduced /
boosted payouts (variants goblin / demon). PrizePicks prices nothing per pick, so over / under stay None.
"""
from __future__ import annotations

from .. import core, games as G

SOURCE = "prizepicks"
NAME = "PrizePicks"
KIND = "dfs"
EVERY = 30
URL = "https://partner-api.prizepicks.com/projections?league_id=7&per_page=1000"


def parse(d: dict, ctx: core.Ctx) -> list[dict]:
    inc = {(x["type"], x["id"]): x for x in d.get("included", [])}
    out = []
    for p in d.get("data", []):
        a = p["attributes"]
        rel = p.get("relationships", {})
        if a.get("is_promo") or a.get("projection_type") != "Single Stat":
            continue   # promos (free squares, flash sales) are not board lines; combos are two players
        pl = inc.get(("new_player", (rel.get("new_player", {}).get("data") or {}).get("id")))
        if not pl or pl["attributes"].get("combo"):
            continue
        pa = pl["attributes"]
        gm = inc.get(("game", (rel.get("game", {}).get("data") or {}).get("id")))
        teams = ((gm or {}).get("attributes", {}).get("metadata", {}).get("game_info", {}).get("teams", {}))
        away = G.tri((teams.get("away") or {}).get("abbreviation"))
        home = G.tri((teams.get("home") or {}).get("abbreviation"))
        team = G.tri(pa.get("team"))
        g = G.match_game(ctx.games, away or team, home, core.parse_ts(a.get("start_time")))
        if not g:
            continue
        dur = inc.get(("duration", (rel.get("duration", {}).get("data") or {}).get("id")))
        stat = a.get("stat_type") or a.get("stat_display_name")
        dname = (dur or {}).get("attributes", {}).get("name", "Full")
        if dname and dname not in ("Full", "Game"):
            stat = f"{dname} {stat}"     # "1Q Points", "1H Points"
        pkey = ctx.reg.resolve(SOURCE, pa.get("name") or pa.get("display_name"), team, pl["id"])
        ot = a.get("odds_type") or "standard"
        out.append(core.line_rec(SOURCE, KIND, g["game_id"], pkey, core.stat_code(stat), a.get("line_score"),
                                 variant="main" if ot == "standard" else ot, name=pa.get("name"), team=team,
                                 site_pid=pl["id"], note=None if a.get("status") == "pre_game" else a.get("status")))
    return out


def fetch(ctx: core.Ctx) -> dict:
    return {"lines": parse(ctx.f.json(URL), ctx), "picks": []}
