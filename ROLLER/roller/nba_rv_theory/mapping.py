"""Kalshi event <-> ESPN game <-> BetOnline game join. Never fuzzy-by-name for Kalshi<->ESPN
(abbreviation alias table + date); BetOnline rows are joined by canonical team code derived from
the full team name through an explicit table + the same date window."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from roller.nba_rv_theory.contracts import EventKey, kalshi_code_from_espn

# Full BetOnline team names -> Kalshi codes (explicit; a miss means MAPPING_ERROR, never a guess).
BETONLINE_NAMES = {
    "atlanta hawks": "ATL", "boston celtics": "BOS", "brooklyn nets": "BKN", "charlotte hornets": "CHA", "chicago bulls": "CHI",
    "cleveland cavaliers": "CLE", "dallas mavericks": "DAL", "denver nuggets": "DEN", "detroit pistons": "DET",
    "golden state warriors": "GSW", "houston rockets": "HOU", "indiana pacers": "IND", "los angeles clippers": "LAC",
    "la clippers": "LAC", "los angeles lakers": "LAL", "la lakers": "LAL", "memphis grizzlies": "MEM", "miami heat": "MIA",
    "milwaukee bucks": "MIL", "minnesota timberwolves": "MIN", "new orleans pelicans": "NOP", "new york knicks": "NYK",
    "oklahoma city thunder": "OKC", "orlando magic": "ORL", "philadelphia 76ers": "PHI", "phoenix suns": "PHX",
    "portland trail blazers": "POR", "sacramento kings": "SAC", "san antonio spurs": "SAS", "toronto raptors": "TOR",
    "utah jazz": "UTA", "washington wizards": "WAS",
}


def betonline_code(name: Optional[str]) -> Optional[str]:
    return BETONLINE_NAMES.get(" ".join(str(name or "").lower().split()))


def _parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    t = ts.replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(t)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def kalshi_event_date(ek: EventKey) -> datetime:
    return datetime(2000 + ek.yy, ek.month, ek.day, tzinfo=timezone.utc)


def match_espn(ek: EventKey, espn_games: list, window_h: float = 30.0) -> tuple[Optional[object], str]:
    """Returns (EspnGame|None, reason). Kalshi dates are the US local game date; ESPN start is UTC, so a
    game on Kalshi date D starts between D 12:00Z and D+1 12:00Z (window widened by ``window_h``)."""
    base = kalshi_event_date(ek)
    cands = []
    for g in espn_games:
        hc, ac = kalshi_code_from_espn(g.home_abbr), kalshi_code_from_espn(g.away_abbr)
        if hc != ek.home or ac != ek.away:
            continue
        start = _parse_iso(g.start_utc)
        if start is None:
            continue
        if base - timedelta(hours=6) <= start <= base + timedelta(hours=window_h + 6):
            cands.append(g)
    if len(cands) == 1:
        return cands[0], "EXACT"
    if not cands:
        return None, "NO_MATCH"
    return None, "AMBIGUOUS"


def match_betonline(ek: EventKey, games: list, window_h: float = 30.0) -> tuple[Optional[dict], str]:
    base = kalshi_event_date(ek)
    cands = []
    for g in games:
        hc, ac = betonline_code(g.get("HomeTeam")), betonline_code(g.get("AwayTeam"))
        if hc != ek.home or ac != ek.away:
            continue
        cutoff = _parse_iso(_cutoff(g))
        if cutoff is None or base - timedelta(hours=6) <= cutoff <= base + timedelta(hours=window_h + 6):
            cands.append(g)
    if len(cands) == 1:
        return cands[0], "EXACT"
    if not cands:
        return None, "NO_MATCH"
    return None, "AMBIGUOUS"


def _cutoff(g: dict) -> Optional[str]:
    t = str(g.get("WagerCutOff") or "").strip()
    if not t or t.startswith("0001-"):
        return None
    return t if t.endswith("Z") or "+" in t[10:] else t + "Z"
