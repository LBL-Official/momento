"""FanDuel Sportsbook player props (public sbapi JSON the sportsbook site itself reads; `_ak` is the public app
key shipped in fanduel.com's own JavaScript, not an account credential).

NBA + NBA Preseason events from the nba custom page, then each event's player tabs. Main lines only
(PLAYER_x_TOTAL_<STAT>); alternates and "to score N+" milestones are skipped. Only events in the polling window
whose tip is within 36 h are requested (props post close to the game).
"""
from __future__ import annotations

import datetime as dt
import re

from .. import core, games as G

SOURCE = "fanduel"
NAME = "FanDuel Sportsbook"
KIND = "book"
EVERY = 30
AK = "FhMFpcPWXMeyZxOx"
BASE = "https://sbapi.nj.sportsbook.fanduel.com/api"
PAGE = BASE + "/content-managed-page?page=CUSTOM&customPageId=nba&_ak=" + AK + "&timezone=America%2FNew_York"
EVENT = BASE + "/event-page?_ak=" + AK + "&eventId={eid}&tab={tab}"
TABS = ("player-points", "player-rebounds", "player-assists", "player-threes", "player-combos", "player-defense")
COMPS = {10547864, 11428089}      # NBA, NBA Preseason (12687908 = eBasketball, virtual: never)
MT = re.compile(r"^PLAYER_[A-Z]_TOTAL_(.+)$")
FD_STAT = {"POINTS": "pts", "REBOUNDS": "reb", "ASSISTS": "ast", "MADE_3_POINT_FIELD_GOALS": "fg3m",
           "POINTS_+_REB_+_AST": "pra", "POINTS_+_REBOUNDS": "pr", "POINTS_+_ASSISTS": "pa",
           "REBOUNDS_+_ASSISTS": "ra", "STEALS": "stl", "BLOCKS": "blk", "STEALS_+_BLOCKS": "stl_blk",
           "TURNOVERS": "tov"}
HORIZON_H = 36


def parse_event(d: dict, g: dict, ctx: core.Ctx) -> list[dict]:
    out = []
    ev = next(iter((d.get("attachments", d).get("events") or {}).values()), {})
    teams = [G.tri(x) for x in (ev.get("name") or "").split(" @ ")]
    for m in (d.get("attachments", d).get("markets") or {}).values():
        mt = MT.match(m.get("marketType") or "")
        if not mt or "_ALT_" in m["marketType"] or m.get("marketStatus") not in (None, "OPEN"):
            continue
        stat = FD_STAT.get(mt.group(1)) or core.stat_code(mt.group(1).replace("_", " "))
        rs = {(r.get("result") or {}).get("type"): r for r in m.get("runners", [])}
        o, u = rs.get("OVER"), rs.get("UNDER")
        if not o or not u:
            continue
        name = (m.get("marketName") or "").split(" - ")[0].strip()

        def px(r):
            return core.american(((r.get("winRunnerOdds") or {}).get("americanDisplayOdds") or {}).get("americanOddsInt"))
        po, pu = px(o), px(u)
        pkey = ctx.reg.resolve(SOURCE, name, None, o.get("participantId"))
        out.append(core.line_rec("book:fanduel", KIND, g["game_id"], pkey, stat, o.get("handicap"), over=po, under=pu,
                                 p_over=core.devig2(core.prob_of(po), core.prob_of(pu)), name=name,
                                 site_pid=o.get("participantId"),
                                 note="live" if m.get("inPlay") else None))
    return out


def fetch(ctx: core.Ctx) -> dict:
    d = ctx.f.json(PAGE)
    evs = (d.get("attachments") or {}).get("events") or {}
    now = core.now_utc()
    out = []
    for e in evs.values():
        if e.get("competitionId") not in COMPS:
            continue
        t = (e.get("name") or "").split(" @ ")
        if len(t) != 2:
            continue
        when = core.parse_ts(e.get("openDate"))
        g = G.match_game(ctx.games, G.tri(t[0]), G.tri(t[1]), when)
        if not g or not when or when - now > dt.timedelta(hours=HORIZON_H) or now - when > dt.timedelta(hours=4):
            continue
        base = ctx.f.json(EVENT.format(eid=e["eventId"], tab="").replace("&tab=", ""))
        tabs = (base.get("layout") or {}).get("tabs") or {}
        have = {re.sub(r"[^a-z]+", "-", (t.get("title") or "").lower()).strip("-")
                for t in (tabs.values() if isinstance(tabs, dict) else tabs)}
        out += parse_event(base, g, ctx)
        for tab in TABS:
            if tab not in have:
                continue        # preseason events often carry no player tabs at all: one request, not seven
            try:
                out += parse_event(ctx.f.json(EVENT.format(eid=e["eventId"], tab=tab)), g, ctx)
            except Exception:  # noqa: BLE001
                continue
    return {"lines": out, "picks": []}
