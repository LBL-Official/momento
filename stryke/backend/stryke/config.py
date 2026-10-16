"""Paths and constants. Data lives OUTSIDE the repo (~/MomentoArchive/stryke) so the repo stays small and launchd
can read it if a scheduled job is ever added; the archive of raw liveData already collected by research/nba_rotations
is read (never written) as a second raw source."""
from __future__ import annotations

import os
from pathlib import Path

HOME = Path.home()
DATA = Path(os.environ.get("STRYKE_DATA", HOME / "MomentoArchive" / "stryke"))
RAW = DATA / "raw"                       # raw/<season>/<gid>_{box,pbp}.json.gz (fetched by STRYKE)
IMG = DATA / "img"                       # cached headshots / logos
DB_PATH = DATA / "stryke.duckdb"
STATE = DATA / "state"                   # ingest progress, calibration reports, model artifacts
MODELS = DATA / "models"
SCHEDULE = DATA / "schedule_v2.json"

# Read-only sibling archive (research/nba_rotations) with the same liveData file layout.
SIBLING_RAW = [Path(p) for p in filter(None, [os.environ.get("STRYKE_SIBLING_RAW")])] + [
    HOME / "MomentoArchive" / "rotations" / "data" / "raw"]
NEWS_LATEST = HOME / "MomentoArchive" / "news" / "data" / "latest.json"

HOST = os.environ.get("STRYKE_HOST", "127.0.0.1")
API_PORT = int(os.environ.get("STRYKE_API_PORT", "3001"))
WEB_PORT = int(os.environ.get("STRYKE_WEB_PORT", "3000"))

S3 = "https://nba-prod-us-east-1-mediaops-stats.s3.amazonaws.com/NBA"
CDN = "https://cdn.nba.com/static/json"
HEADSHOT = "https://cdn.nba.com/headshots/nba/latest/1040x760/{pid}.png"
LOGO = "https://cdn.nba.com/logos/nba/{team_id}/global/L/logo.svg"
UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/128.0.0.0 Safari/537.36")

# Seasons STRYKE knows how to serve. Adding a season is data, not code: it is derived from game ids present in the
# store plus the official schedule.
SUPPORTED_SEASONS = ("2015-16", "2016-17", "2017-18", "2018-19", "2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26", "2026-27")
LIVEDATA_FROM_SEASON = "2019-20"     # the NBA liveData mirror serves play-by-play from this season; earlier seasons come from ESPN
STYPES = {"1": "preseason", "2": "regular", "3": "allstar", "4": "playoffs", "5": "playin", "6": "cup"}

REG_PERIOD_S = 720
OT_PERIOD_S = 300
FT_POSSESSION_WEIGHT = 0.44   # conventional estimate of free-throw trips that end a possession


def ensure_dirs() -> None:
    for p in (DATA, RAW, IMG, STATE, MODELS):
        p.mkdir(parents=True, exist_ok=True)


def season_of(gid: str) -> str:
    """NBA ids: 0SSYYNNNNN (YY = season start year). ESPN-derived ids: E<yy><stype digit><espn id>."""
    if gid.startswith("E"):
        y = 2000 + int(gid[1:3])
    else:
        y = 2000 + int(gid[3:5])
    return f"{y}-{(y + 1) % 100:02d}"


def stype_of(gid: str) -> str:
    return STYPES.get(gid[3] if gid.startswith("E") else gid[2], "other")
