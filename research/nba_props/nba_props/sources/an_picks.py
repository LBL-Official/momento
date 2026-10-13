"""Action Network expert picks (public scoreboard/picks feed, the free picks shown on actionnetwork.com): every
expert's NBA player-prop picks ("T.Maxey u6.5 Ast") with line, price and the expert's name. PRO-only content is
not requested. Names are abbreviated, so players resolve through the game's two rosters."""
from __future__ import annotations

import datetime as dt
import re

from .. import core, games as G
from . import _names

SOURCE = "an_picks"
NAME = "Action Network expert picks"
KIND = "picks"
EVERY = 300
URL = "https://api.actionnetwork.com/web/v2/scoreboard/picks/nba?date={d:%Y%m%d}"
TEAM = {"NY": "NYK", "SA": "SAS", "NO": "NOP", "GS": "GSW", "UTAH": "UTA", "WSH": "WAS"}
PLAY = re.compile(r"^(.*?)\s+[ou]\d")
STAT = {"core_bet_type_27_points": "pts", "core_bet_type_23_rebounds": "reb", "core_bet_type_26_assists": "ast",
        "core_bet_type_21_3fgm": "fg3m", "core_bet_type_85_points_rebounds_assists": "pra",
        "core_bet_type_86_points_rebounds": "pr", "core_bet_type_87_points_assists": "pa",
        "core_bet_type_88_rebounds_assists": "ra", "core_bet_type_24_steals": "stl", "core_bet_type_25_blocks": "blk",
        "core_bet_type_580_turnovers": "tov"}


def parse(d: dict, ctx: core.Ctx) -> list[dict]:
    out = []
    for ag in d.get("games", []):
        tm = {t["id"]: G.tri(TEAM.get(t.get("abbr"), t.get("abbr"))) for t in ag.get("teams", [])}
        g = G.match_game(ctx.games, tm.get(ag.get("away_team_id")), tm.get(ag.get("home_team_id")),
                         core.parse_ts(ag.get("start_time")))
        if not g:
            continue
        for ex in ag.get("experts", []):
            for p in ex.get("picks", []):
                if p.get("type") != "custom" or not p.get("player_id") or p.get("is_live"):
                    continue
                rules = p.get("custom_pick_rules") or {}
                opt = (rules.get("options") or {}).get(str((p.get("meta") or {}).get("option_type_id"))) or {}
                side = (opt.get("option_type") or "").lower()
                if side not in ("over", "under"):
                    continue
                stat = STAT.get(p.get("custom_pick_type")) or core.stat_code(rules.get("full_name"))
                m = PLAY.match(p.get("play") or "")
                name = m.group(1).strip() if m else (p.get("play") or "")
                pkey = _names.in_game(ctx, SOURCE, name, g, p.get("player_id"))
                proj = p.get("current_projection")
                created = core.parse_ts(p.get("created_at"))
                out.append(core.pick_rec(SOURCE, ex.get("name"), "expert", g, pkey, stat, side, line=p.get("value"),
                                         name=name,
                                         note=f'{p.get("play")} {p.get("odds") or ""} · {p.get("units") or "?"}u'
                                              + (f" · AN proj {proj}" if proj not in (None, "") else "")
                                              + ("" if ex.get("is_internal_expert") else " · contributor"),
                                         url="https://www.actionnetwork.com/nba/picks",
                                         captured=created))   # the expert's own posting time
    return out


def fetch(ctx: core.Ctx) -> dict:
    out = []
    now = core.now_utc()
    dates = sorted({g["game_date"] for g in ctx.games
                    if -dt.timedelta(hours=6) < core.parse_ts(g["tip"]) - now < dt.timedelta(hours=40)})
    for ds in dates:
        out += parse(ctx.f.json(URL.format(d=dt.date.fromisoformat(ds)),
                                {"Referer": "https://www.actionnetwork.com/"}), ctx)
    return {"lines": [], "picks": out}
