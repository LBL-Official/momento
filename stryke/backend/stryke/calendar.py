"""Season and competition calendar from the NBA's official schedule (staticData/scheduleLeagueV2.json).

The default competition is derived from real dates, not a hardcoded switch: before the first regular-season game
of the current season the default is that season's PRESEASON; from the first regular-season date onward it is
REGULAR SEASON (2026-27: 2026-10-20). The schedule is refreshed daily and cached on disk; when the network is
down, the cached copy (or, failing that, the game ids already in the store) drives the calendar.

Four concepts are kept separate everywhere in the API:
    season        '2026-27'            statistics season
    stype         'preseason'|'regular'|'playoffs'|...   competition type
    game          a gameId being analysed (pregame / live / completed)
    as_of         analysis cutoff: a UTC timestamp; only games with tip < as_of are visible
"""
from __future__ import annotations

import datetime as dt
import json
import time
from zoneinfo import ZoneInfo

from . import config
from .sources import livedata
from .sources.http import SourceError

ET = ZoneInfo("America/New_York")
STYPE_LABEL = {"preseason": "Preseason", "regular": "Regular Season", "playoffs": "Playoffs", "playin": "Play-In",
               "cup": "NBA Cup", "allstar": "All-Star"}


def load_schedule(max_age_s: float = 20 * 3600) -> dict | None:
    p = config.SCHEDULE
    fresh = p.exists() and time.time() - p.stat().st_mtime < max_age_s
    if not fresh:
        try:
            s = livedata.schedule()
            config.ensure_dirs()
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(s))
            tmp.replace(p)
            return s
        except SourceError:
            pass
    if p.exists():
        try:
            return json.loads(p.read_text())
        except ValueError:
            return None
    return None


def schedule_games(s: dict | None) -> list[dict]:
    out = []
    for d in (s or {}).get("gameDates", []):
        for g in d.get("games", []):
            gid = g["gameId"]
            out.append({"gid": gid, "season": config.season_of(gid), "stype": config.stype_of(gid),
                        "date_et": g.get("gameDateEst", "")[:10], "tip_utc": g.get("gameDateTimeUTC"),
                        "status": g.get("gameStatus"), "status_text": g.get("gameStatusText"),
                        "label": g.get("gameLabel"), "sub_label": g.get("gameSubLabel"),
                        "home": g["homeTeam"]["teamTricode"], "away": g["awayTeam"]["teamTricode"],
                        "home_id": g["homeTeam"]["teamId"], "away_id": g["awayTeam"]["teamId"],
                        "home_score": g["homeTeam"].get("score"), "away_score": g["awayTeam"].get("score"),
                        "arena": g.get("arenaName"), "neutral": g.get("isNeutral")})
    return out


def season_windows(games: list[dict]) -> dict:
    """{season: {stype: {first, last, n}}} from a game list (schedule or store)."""
    w: dict = {}
    for g in games:
        d = g.get("date_et") or g.get("date")
        if not d:
            continue
        x = w.setdefault(g["season"], {}).setdefault(g["stype"], {"first": d, "last": d, "n": 0})
        x["first"], x["last"], x["n"] = min(x["first"], d), max(x["last"], d), x["n"] + 1
    return w


def current_default(windows: dict, today_et: dt.date | None = None) -> tuple[str, str]:
    """(season, stype) the app opens on: the latest season whose preseason has started; regular from its first
    regular-season date (per the official schedule) onward."""
    today = (today_et or dt.datetime.now(ET).date()).isoformat()
    seasons = sorted(windows)
    if not seasons:
        return config.SUPPORTED_SEASONS[-1], "preseason"
    pick = seasons[0]
    for s in seasons:
        starts = [v["first"] for v in windows[s].values()]
        if starts and min(starts) <= today:
            pick = s
    reg = windows[pick].get("regular")
    if reg and reg["first"] <= today:
        return pick, "regular"
    if windows[pick].get("preseason"):
        return pick, "preseason"
    return pick, next(iter(windows[pick]))


def options(windows: dict) -> list[dict]:
    out = []
    for s in sorted(windows, reverse=True):
        for st in ("regular", "preseason", "playoffs", "playin", "cup"):
            if st in windows[s]:
                w = windows[s][st]
                out.append({"season": s, "stype": st, "label": f"{s} {STYPE_LABEL.get(st, st)}", **w})
    return out
