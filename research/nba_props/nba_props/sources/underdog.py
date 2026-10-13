"""Underdog Fantasy pick'em board (public v1 over_under_lines; the beta/v3+ routes demand an app version).

The feed carries every sport (~17 MB); only the NBA games' appearances, players and lines are kept, and that
filtered copy is what is stored raw. "balanced" is the board line (variant main). Underdog prices each side
(american_price, e.g. -103 / -121); p_over is the de-vigged over probability from those two prices.
"""
from __future__ import annotations

import json

from .. import core, games as G

SOURCE = "underdog"
NAME = "Underdog Fantasy"
KIND = "dfs"
EVERY = 30
URL = "https://api.underdogfantasy.com/v1/over_under_lines"


def filter_nba(d: dict) -> dict:
    gms = [g for g in d.get("games", []) if g.get("sport_id") == "NBA"]
    ids = {g["id"] for g in gms}
    apps = [a for a in d.get("appearances", []) if a.get("match_id") in ids]
    aids = {a["id"] for a in apps}
    pids = {a["player_id"] for a in apps}
    lines = [x for x in d.get("over_under_lines", [])
             if ((x.get("over_under") or {}).get("appearance_stat") or {}).get("appearance_id") in aids]
    return {"games": gms, "appearances": apps, "players": [p for p in d.get("players", []) if p["id"] in pids],
            "over_under_lines": lines}


def parse(d: dict, ctx: core.Ctx) -> list[dict]:
    gm = {g["id"]: g for g in d["games"]}
    app = {a["id"]: a for a in d["appearances"]}
    pl = {p["id"]: p for p in d["players"]}
    teamtri = {}
    for g in d["games"]:
        t = (g.get("abbreviated_title") or "").replace(" vs ", " @ ").split(" @ ")
        if len(t) == 2:
            teamtri[g["away_team_id"]], teamtri[g["home_team_id"]] = G.tri(t[0]), G.tri(t[1])
    out = []
    for x in d["over_under_lines"]:
        ast = x["over_under"]["appearance_stat"]
        a = app.get(ast["appearance_id"])
        if not a or a.get("type") not in (None, "Player"):
            continue
        ugame = gm.get(a["match_id"])
        if not ugame:
            continue
        t = (ugame.get("abbreviated_title") or "").replace(" vs ", " @ ").split(" @ ")
        away, home = (G.tri(t[0]), G.tri(t[1])) if len(t) == 2 else (None, None)
        g = G.match_game(ctx.games, away, home, core.parse_ts(ugame.get("scheduled_at")))
        if not g:
            continue
        p = pl.get(a["player_id"], {})
        name = f'{p.get("first_name", "")} {p.get("last_name", "")}'.strip()
        team = teamtri.get(a.get("team_id"))
        opts = {o.get("choice"): o for o in x.get("options", [])}
        ov, un = opts.get("higher", {}), opts.get("lower", {})
        po, pu = core.american(ov.get("american_price")), core.american(un.get("american_price"))
        lt = x.get("line_type") or "balanced"
        out.append(core.line_rec(SOURCE, KIND, g["game_id"], ctx.reg.resolve(SOURCE, name, team, a["player_id"]),
                                 core.stat_code(ast.get("stat") or ast.get("display_stat")), x.get("stat_value"),
                                 variant="main" if lt == "balanced" else lt, over=po, under=pu,
                                 p_over=core.devig2(core.prob_of(po), core.prob_of(pu)), name=name, team=team,
                                 site_pid=a["player_id"],
                                 note=None if x.get("status") == "active" else x.get("status")))
    return out


def fetch(ctx: core.Ctx) -> dict:
    d = filter_nba(ctx.f.json(URL, keep=False, timeout=60))
    ctx.f.save(URL, json.dumps(d, separators=(",", ":")).encode())
    return {"lines": parse(d, ctx), "picks": []}
