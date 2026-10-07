"""ESPN public scoreboard poller (same endpoint and fields as apps/nba-001/src/v1/espn.rs and the
archive's momento_archive/espn.py). Honest user agent. Pure normalizer + raw retention."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Optional

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={yyyymmdd}"
USER_AGENT = "momento-nba-rv-theory/0.1 (research; shadow-only)"
_CLOCK = re.compile(r"^(\d+):(\d{2})(?:\.(\d))?$")


@dataclass(slots=True)
class EspnGame:
    espn_id: str
    start_utc: str
    status_state: str          # pre | in | post
    status_name: str
    completed: bool
    period: int
    clock_display: Optional[str]
    clock_s: Optional[float]
    home_abbr: str
    away_abbr: str
    home_id: str
    away_id: str
    home_score: int
    away_score: int
    season_type: Optional[int]
    neutral_site: bool


def parse_clock(display: Optional[str], clock_val: Optional[float]) -> Optional[float]:
    if isinstance(clock_val, (int, float)) and clock_val >= 0:
        return float(clock_val)
    if not display:
        return None
    m = _CLOCK.match(str(display).strip())
    if m:
        return int(m.group(1)) * 60 + int(m.group(2)) + (int(m.group(3)) / 10.0 if m.group(3) else 0.0)
    try:
        return float(display)
    except ValueError:
        return None


def normalize(payload: dict) -> list[EspnGame]:
    out = []
    for e in payload.get("events") or []:
        comps = e.get("competitions") or []
        if not comps:
            continue
        c = comps[0]
        st = (c.get("status") or e.get("status") or {})
        typ = st.get("type") or {}
        home = away = None
        for t in c.get("competitors") or []:
            if t.get("homeAway") == "home":
                home = t
            elif t.get("homeAway") == "away":
                away = t
        if not home or not away:
            continue
        def score(t):
            try:
                return int(float(t.get("score") or 0))
            except (TypeError, ValueError):
                return 0
        season = (e.get("season") or {}).get("type")
        out.append(EspnGame(
            espn_id=str(e.get("id")), start_utc=str(e.get("date") or c.get("date") or ""),
            status_state=str(typ.get("state") or "pre"), status_name=str(typ.get("name") or ""),
            completed=bool(typ.get("completed")), period=int(st.get("period") or 0),
            clock_display=st.get("displayClock"), clock_s=parse_clock(st.get("displayClock"), st.get("clock")),
            home_abbr=str((home.get("team") or {}).get("abbreviation") or ""), away_abbr=str((away.get("team") or {}).get("abbreviation") or ""),
            home_id=str((home.get("team") or {}).get("id") or ""), away_id=str((away.get("team") or {}).get("id") or ""),
            home_score=score(home), away_score=score(away), season_type=None if season is None else int(season),
            neutral_site=bool(c.get("neutralSite")),
        ))
    return out


class EspnClient:
    def __init__(self, timeout_s: float = 15.0) -> None:
        self.timeout_s = timeout_s
        self.calls = 0
        self.errors = 0

    def scoreboard(self, yyyymmdd: str) -> tuple[dict, int, int]:
        """(payload, request_start_ns, response_end_ns)."""
        req = urllib.request.Request(SCOREBOARD.format(yyyymmdd=yyyymmdd), headers={"user-agent": USER_AGENT, "accept": "application/json"})
        t0 = time.time_ns()
        self.calls += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                raw = r.read()
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
            self.errors += 1
            raise
        t1 = time.time_ns()
        return json.loads(raw.decode("utf-8")), t0, t1
