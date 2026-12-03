"""ESPN men's college basketball site-API endpoints (verified empirically 2026-11-02).

groups=50 is all of Division I. No paywall or bot wall is involved; these are the public site APIs, polled
politely (ncaab.stryke.http). The NBA liveData origin has no college equivalent, so ESPN is primary
(NCAAB_EXPANSION_PLAN.md §4).
"""

from __future__ import annotations

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball"


def scoreboard_url(yyyymmdd: str) -> str:
    return f"{BASE}/scoreboard?dates={yyyymmdd}&groups=50&limit=500"


def summary_url(event_id: str) -> str:
    return f"{BASE}/summary?event={event_id}"


def teams_url() -> str:
    return f"{BASE}/teams?limit=500&groups=50"


def team_url(team_id: str) -> str:
    return f"{BASE}/teams/{team_id}"


def roster_url(team_id: str) -> str:
    return f"{BASE}/teams/{team_id}/roster"


def conferences_url() -> str:
    return f"{BASE}/scoreboard/conferences"


def injuries_url() -> str:
    return f"{BASE}/injuries"
