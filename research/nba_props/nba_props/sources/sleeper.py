"""Sleeper Picks (public lines feed). Lines carry only Sleeper's subject_id / game_id: names come from
/v1/players/nba (cached daily), teams and dates from /schedule/nba/<pre|regular>/<season>.

Sleeper prices each side as a payout multiplier ("x1.78"). Its pick_stats (how many Sleeper users took over vs
under) become one kind=public pick per line, author "sleeper-users", so the crowd is graded like an author.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from .. import core, games as G

SOURCE = "sleeper"
NAME = "Sleeper Picks"
KIND = "dfs"
EVERY = 30
URL = "https://api.sleeper.app/lines/available?dynamic=true&include_preseason=true&sports[]=nba"
PLAYERS_URL = "https://api.sleeper.app/v1/players/nba"
STATE_URL = "https://api.sleeper.app/v1/state/nba"
SCHED_URL = "https://api.sleeper.app/schedule/nba/{kind}/{season}"
MIN_PICKS = 20      # fewer Sleeper users than this on a line -> no public pick


def _cached(ctx, name, url, ttl):
    p = core.DATA / "ref" / f"sleeper_{name}.json"
    if p.exists() and time.time() - p.stat().st_mtime < ttl:
        return json.loads(p.read_text())
    d = ctx.f.json(url)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d))
    return d


def _schedule(ctx) -> dict:
    st = _cached(ctx, "state", STATE_URL, 6 * 3600)
    season = st.get("season") or str(dt.date.today().year)
    out = {}
    for kind in ("pre", "regular", "post"):
        try:
            for g in _cached(ctx, f"sched_{kind}_{season}", SCHED_URL.format(kind=kind, season=season), 6 * 3600) or []:
                out[str(g.get("game_id"))] = g
        except Exception:  # noqa: BLE001 - a season phase with no schedule yet
            continue
    return out


def parse(rows: list, ctx: core.Ctx, players: dict, sched: dict) -> tuple[list, list]:
    lines, picks = [], []
    for r in rows:
        opts = {o.get("outcome"): o for o in r.get("options", [])}
        ov, un = opts.get("over"), opts.get("under")
        if not ov or not un or r.get("subject_type") != "player":
            continue
        sg = sched.get(str(r.get("game_id")), {})
        away, home = G.tri((sg.get("away") or {}).get("team") if isinstance(sg.get("away"), dict) else sg.get("away")), \
            G.tri((sg.get("home") or {}).get("team") if isinstance(sg.get("home"), dict) else sg.get("home"))
        team = G.tri(ov.get("subject_team"))
        when = None
        if sg.get("date"):
            when = dt.datetime.fromisoformat(sg["date"][:10] + "T23:00:00+00:00")
        g = G.match_game(ctx.games, away or team, home, when, slack_h=14)
        if not g:
            continue
        sp = players.get(str(r.get("subject_id")), {})
        name = sp.get("full_name") or f'{sp.get("first_name", "")} {sp.get("last_name", "")}'.strip()
        if not name:
            continue
        pkey = ctx.reg.resolve(SOURCE, name, team, r.get("subject_id"))
        stat = core.stat_code(r.get("wager_type"))
        line = ov.get("outcome_value")
        lt = r.get("line_type") or "normal"
        lines.append(core.line_rec(SOURCE, KIND, g["game_id"], pkey, stat, line,
                                   variant="main" if lt == "normal" else lt,
                                   over=f'x{ov.get("payout_multiplier")}', under=f'x{un.get("payout_multiplier")}',
                                   name=name, team=team, site_pid=r.get("subject_id"),
                                   note=None if r.get("game_status") == "pre_game" else r.get("game_status")))
        c = (r.get("pick_stats") or {}).get("counts") or {}
        n = (c.get("over") or 0) + (c.get("under") or 0)
        if n >= MIN_PICKS and c.get("over") != c.get("under"):
            side = "over" if (c.get("over") or 0) > (c.get("under") or 0) else "under"
            picks.append(core.pick_rec(SOURCE, "sleeper-users", "public", g, pkey, stat, side, line=line, name=name,
                                       note=f'{c.get(side)}/{n} users', url="https://sleeper.com/picks"))
    return lines, picks


def fetch(ctx: core.Ctx) -> dict:
    rows = ctx.f.json(URL)
    players = _cached(ctx, "players", PLAYERS_URL, 24 * 3600)
    lines, picks = parse(rows, ctx, players, _schedule(ctx))
    return {"lines": lines, "picks": picks}
