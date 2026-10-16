"""NBA liveData / staticData adapter.

Verified 2026-10-15 from this Mac:
  - stats.nba.com (every nba_api `stats` endpoint: PlayByPlayV3, GameRotation, BoxScore*V3, ShotChartDetail,
    LeagueDash*, CommonTeamRoster) hangs until timeout with or without the nba.com headers. STRYKE therefore does
    not depend on it. Its integration status is reported, not hidden (see status.py).
  - cdn.nba.com/static/json answers 403; the S3 origin behind it serves the same liveData JSON with no special
    headers, for every game back to 2024-25. That is the primary source. The feed carries per-action shot
    coordinates (xLegacy / yLegacy, tenths of feet from the basket), shot distance, the NBA's own area labels,
    shot sub-type (Jump Shot / Layup / DUNK / Hook), a descriptor (pullup, step back, driving floating, ...),
    qualifiers (fastbreak, 2ndchance, pointsinthepaint, fromturnover), the team in possession, substitutions,
    assists, blocks, steals and fouls. That is everything PlayByPlayV3 + ShotChartDetail would have given.
"""
from __future__ import annotations

from .. import config
from .http import SourceError, get_json

SOURCE_NAME = "nba_livedata_s3"


def live_json(path: str, timeout: float = 20) -> dict:
    errs = []
    for base in (config.S3, config.S3, config.CDN):
        try:
            return get_json(f"{base}/{path}", headers={"Referer": "https://www.nba.com/"} if base == config.CDN else None,
                            timeout=timeout, retries=0)
        except SourceError as e:
            errs.append(str(e))
    raise SourceError("; ".join(errs))


def scoreboard() -> dict:
    return live_json("liveData/scoreboard/todaysScoreboard_00.json")["scoreboard"]


def schedule() -> dict:
    return live_json("staticData/scheduleLeagueV2.json", timeout=90)["leagueSchedule"]


def boxscore(gid: str) -> dict:
    return live_json(f"liveData/boxscore/boxscore_{gid}.json")["game"]


def playbyplay(gid: str) -> list[dict]:
    return live_json(f"liveData/playbyplay/playbyplay_{gid}.json")["game"]["actions"]
