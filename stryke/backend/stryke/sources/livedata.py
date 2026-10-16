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

# liveData `gameStatus` is 1 pre / 2 live / 3 final. Some older mirror files (2019-20: the last game before the
# 2020 suspension and every never-played game after it) carry the status *text* in that field ('finalbox',
# 'pregame'). The words below are the only ones mapped; anything else is None (unknown), never guessed.
STATUS_WORDS = {"pregame": 1, "ingame": 2, "live": 2, "halftime": 2, "final": 3, "finalbox": 3, "final/ot": 3}


def game_status(box: dict | None) -> int | None:
    """Normalised liveData game status (1 / 2 / 3) or None when the field is missing or not understood."""
    if not box:
        return None
    v = box.get("gameStatus")
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str):
        w = v.strip().lower()
        return int(w) if w.isdigit() else STATUS_WORDS.get(w)
    return None


def is_final(box: dict | None) -> bool:
    return game_status(box) == 3


def feed_variant(actions: list[dict] | None) -> str:
    """'current' = the liveData play-by-play schema the reconstruction supports. 'legacy_2020' = the older variant some
    2019-20 mirror files carry (2020-02-22 .. 2020-03-11): shotResult ': Made' / ': Missed' and no xLegacy / yLegacy.
    Reconstructing it with the current parser yields no made shots and minutes off by tens, so such games are refused,
    never stored. The one-action substitution form (`subsInPersonId`, early 2019-20) IS supported and is not a variant."""
    for a in actions or ():
        sr = a.get("shotResult")
        if isinstance(sr, str) and sr.startswith(":"):
            return "legacy_2020"
    return "current"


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
