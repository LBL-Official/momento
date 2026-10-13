"""The slate (NBA schedule, cdn.nba.com) and team identity.

Canonical game key = NBA gameId ("0012600045"); canonical team = NBA tricode (GSW, NYK, SAS, NOP, UTA, WAS...).
Team spellings from the sites are resolved through research/nba_predictions/teams.py (ESPN abbrs) and mapped
to tricodes here, so the alias table lives in one place.
"""
from __future__ import annotations

import datetime as dt
import json
import time

from nba_predictions import teams as pteams

from . import core

SCHEDULE_URL = "https://cdn.nba.com/static/json/staticData/scheduleLeagueV2.json"
SCHEDULE_TTL = 3 * 3600
SEASON_TYPE = {"001": "preseason", "002": "regular", "003": "allstar", "004": "postseason", "005": "play-in", "006": "cup"}
ESPN_TO_TRI = {"GS": "GSW", "NY": "NYK", "NO": "NOP", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}
TRICODES = {ESPN_TO_TRI.get(a, a) for a in pteams.TEAMS}


def tri(text: str | None) -> str | None:
    """NBA tricode for any team spelling (abbr, city, nickname, full name), or None."""
    if not text:
        return None
    t = text.strip().upper()
    if t in TRICODES:
        return t
    a = pteams.resolve(text)
    return ESPN_TO_TRI.get(a, a) if a else None


def _schedule(f: core.Fetcher) -> dict:
    p = core.DATA / "ref" / "schedule.json"
    if p.exists() and time.time() - p.stat().st_mtime < SCHEDULE_TTL:
        return json.loads(p.read_text())
    d = f.json(SCHEDULE_URL, core.NBA_HEADERS, keep=False)   # 5 MB, refreshed every 3 h; the file is its own raw copy
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d))
    return d


def game_row(g: dict) -> dict:
    gid = g["gameId"]
    tip = g.get("gameDateTimeUTC") or ""
    et_date = (g.get("gameDateEst") or "")[:10]
    return {"game_id": gid, "game_date": et_date, "tip": tip.replace(".000", ""),
            "away": g["awayTeam"]["teamTricode"], "home": g["homeTeam"]["teamTricode"],
            "away_name": f'{g["awayTeam"].get("teamCity", "")} {g["awayTeam"].get("teamName", "")}'.strip(),
            "home_name": f'{g["homeTeam"].get("teamCity", "")} {g["homeTeam"].get("teamName", "")}'.strip(),
            "season_type": SEASON_TYPE.get(gid[:3], "other"), "status": g.get("gameStatus"),
            "status_text": g.get("gameStatusText")}


def slate(f: core.Fetcher, first: dt.date, last: dt.date) -> list[dict]:
    """Every game with an ET date in [first, last]."""
    d = _schedule(f)
    out = []
    for day in d["leagueSchedule"]["gameDates"]:
        for g in day["games"]:
            r = game_row(g)
            if r["game_date"] and first.isoformat() <= r["game_date"] <= last.isoformat():
                out.append(r)
    out.sort(key=lambda r: r["tip"])
    return out


def match_game(games: list[dict], t1: str | None, t2: str | None = None, when: dt.datetime | None = None,
               slack_h: float = 18) -> dict | None:
    """The game featuring tricode t1 (and t2 when given), nearest to `when` (within slack_h hours) if given."""
    best, best_d = None, None
    for g in games:
        pair = {g["away"], g["home"]}
        if t1 not in pair or (t2 is not None and t2 not in pair):
            continue
        if when is None:
            return g
        tip = core.parse_ts(g["tip"])
        d_ = abs((tip - when).total_seconds()) / 3600 if tip else 1e9
        if d_ <= slack_h and (best_d is None or d_ < best_d):
            best, best_d = g, d_
    return best
