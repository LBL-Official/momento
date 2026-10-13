"""Action Network player props: one call per stat per slate date returns every book's line (DraftKings, BetMGM,
Caesars, bet365, BetRivers...). Each book becomes its own site "book:<name>". FanDuel is skipped here (polled
directly), and AN's own consensus / open rows are skipped (not books). NBA props appear close to game day.

Also: AN's public ticket / money % on a prop (bet_info), when present, becomes a kind=public pick
"actionnet-public" on the majority side."""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

from .. import core, games as G

SOURCE = "actionnet"
NAME = "Action Network (DK / MGM / Caesars / bet365 / BetRivers)"
KIND = "book"
EVERY = 30
URL = ("https://api.actionnetwork.com/web/v2/scoreboard/nba/markets?customPickTypes={types}"
       "&bookIds=68,71,75,79,123,972&date={d:%Y%m%d}")
TYPES = {"core_bet_type_27_points": "pts", "core_bet_type_23_rebounds": "reb", "core_bet_type_26_assists": "ast",
         "core_bet_type_21_3fgm": "fg3m", "core_bet_type_85_points_rebounds_assists": "pra",
         "core_bet_type_86_points_rebounds": "pr", "core_bet_type_87_points_assists": "pa",
         "core_bet_type_88_rebounds_assists": "ra", "core_bet_type_24_steals": "stl",
         "core_bet_type_25_blocks": "blk", "core_bet_type_580_turnovers": "tov"}
BOOKS = {68: "draftkings", 71: "betrivers", 75: "betmgm", 79: "bet365", 123: "caesars", 972: "betrivers-ny"}
TEAM = {"WAS": "WAS", "NY": "NYK", "SA": "SAS", "NO": "NOP", "GS": "GSW", "UTAH": "UTA"}


def parse(d: dict, ctx: core.Ctx) -> tuple[list, list]:
    gm = {}
    team_of = {}
    for ag in d.get("games", []):
        h, a = ag.get("home_team") or {}, ag.get("away_team") or {}
        for t in (h, a):
            team_of[t.get("id")] = G.tri(TEAM.get(t.get("abbr"), t.get("abbr")))
        gm[ag["id"]] = G.match_game(ctx.games, team_of.get(a.get("id")), team_of.get(h.get("id")),
                                    core.parse_ts(ag.get("start_time")))
    pl = {p["id"]: p for p in d.get("players", [])}
    pairs: dict[tuple, dict] = defaultdict(dict)
    for bid, bm in (d.get("markets") or {}).items():
        book = BOOKS.get(int(bid))
        if not book:
            continue
        for typ, outs in (bm.get("event") or {}).items():
            if typ not in TYPES:
                continue
            for o in outs:
                if o.get("is_alt_market") or o.get("is_live"):
                    continue
                pairs[(book, typ, o.get("market_id"), o.get("player_id"))][o.get("side")] = o
    lines, picks, pub = [], [], {}
    for (book, typ, _, pid), sides in pairs.items():
        o, u = sides.get("over"), sides.get("under")
        g = gm.get((o or u or {}).get("event_id"))
        p = pl.get(pid)
        if not g or not p or not o:
            continue
        team = team_of.get(p.get("team_id"))
        pkey = ctx.reg.resolve(SOURCE, p.get("full_name"), team, pid)
        po, pu = core.american(o.get("odds")), core.american((u or {}).get("odds"))
        lines.append(core.line_rec(f"book:{book}", KIND, g["game_id"], pkey, TYPES[typ], o.get("value"), over=po,
                                   under=pu, p_over=core.devig2(core.prob_of(po), core.prob_of(pu)),
                                   name=p.get("full_name"), team=team, site_pid=pid))
        t = {s: ((x.get("bet_info") or {}).get("tickets") or {}).get("percent") or 0 for s, x in sides.items()}
        if sum(t.values()) and (g["game_id"], pkey, typ) not in pub:
            side = max(t, key=t.get)
            pub[(g["game_id"], pkey, typ)] = core.pick_rec(SOURCE, "actionnet-public", "public", g, pkey, TYPES[typ],
                                                           side, line=o.get("value"), name=p.get("full_name"),
                                                           note=f"tickets {t[side]}%",
                                                           url="https://www.actionnetwork.com/nba/props")
    return lines, list(pub.values())


def fetch(ctx: core.Ctx) -> dict:
    lines, picks = [], []
    dates = sorted({g["game_date"] for g in ctx.games if core.parse_ts(g["tip"]) and
                    dt.timedelta(hours=-4) < core.parse_ts(g["tip"]) - core.now_utc() < dt.timedelta(hours=48)})
    for ds in dates:
        d = ctx.f.json(URL.format(types=",".join(TYPES), d=dt.date.fromisoformat(ds)))
        a, b = parse(d, ctx)
        lines += a
        picks += b
    return {"lines": lines, "picks": picks}
