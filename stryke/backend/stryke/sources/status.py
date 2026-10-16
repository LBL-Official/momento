"""Integration status: which sources work, which are blocked, when they were last checked. Shown in Settings."""
from __future__ import annotations

import datetime as dt
import json
import socket
import time
import urllib.request

from .. import config

SOURCES = [
    {"id": "nba_livedata_s3", "name": "NBA liveData (S3 origin mirror)", "url": f"{config.S3}/liveData/scoreboard/todaysScoreboard_00.json",
     "used_for": "schedule, scoreboard, boxscores, play-by-play (shots, subs, fouls, possession)", "required": True},
    {"id": "cdn_nba_json", "name": "cdn.nba.com liveData", "url": f"{config.CDN}/liveData/scoreboard/todaysScoreboard_00.json",
     "used_for": "fallback for the same JSON", "required": False},
    {"id": "stats_nba", "name": "stats.nba.com (nba_api stats endpoints)", "url": "https://stats.nba.com/stats/commonteamroster?TeamID=1610612738&Season=2025-26",
     "used_for": "NOT USED: GameRotation / BoxScoreAdvancedV3 / ShotChartDetail / LeagueDash* are replaced by reconstruction from liveData", "required": False,
     "headers": {"Referer": "https://www.nba.com/", "Origin": "https://www.nba.com", "x-nba-stats-origin": "stats", "x-nba-stats-token": "true"}},
    {"id": "cdn_headshots", "name": "cdn.nba.com headshots", "url": config.HEADSHOT.format(pid=1628983),
     "used_for": "player imagery (official NBA headshot PNG, transparent background), cached locally", "required": False},
    {"id": "cdn_logos", "name": "cdn.nba.com team logos", "url": config.LOGO.format(team_id=1610612738),
     "used_for": "team logos (SVG), cached locally", "required": False},
    {"id": "news_feed", "name": "research/nba_news feed (local file)", "url": str(config.NEWS_LATEST),
     "used_for": "confirmed / expected starters (NBA.com lineups, RotoWire) and injury status, with attribution", "required": False},
]

_cache: dict = {"at": 0.0, "result": None}


def probe(timeout: float = 6.0, max_age: float = 300.0) -> dict:
    now = time.time()
    if _cache["result"] and now - _cache["at"] < max_age:
        return _cache["result"]
    out = []
    for s in SOURCES:
        row = {k: s[k] for k in ("id", "name", "used_for", "required")}
        t0 = time.time()
        if s["id"] == "news_feed":
            p = config.NEWS_LATEST
            if p.exists():
                try:
                    d = json.loads(p.read_text())
                    row.update(ok=True, detail=f"generated_at {d.get('generated_at')}, {len(d.get('items', []))} items")
                except ValueError as e:
                    row.update(ok=False, detail=f"unreadable: {e}")
            else:
                row.update(ok=False, detail="file not present")
        else:
            try:
                req = urllib.request.Request(s["url"], headers={"User-Agent": config.UA, **s.get("headers", {})})
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    r.read(2048)
                    row.update(ok=True, detail=f"HTTP {r.status}")
            except Exception as e:  # noqa: BLE001 - we want the text of any failure
                row.update(ok=False, detail=f"{type(e).__name__}: {str(e)[:120]}")
        row["ms"] = int((time.time() - t0) * 1000)
        out.append(row)
    result = {"checked_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "host": socket.gethostname(),
              "sources": out}
    _cache.update(at=now, result=result)
    return result
