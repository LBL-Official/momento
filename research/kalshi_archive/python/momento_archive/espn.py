"""ESPN public site API: honest clients and pure normalizers.

The clients identify themselves honestly and never imitate a browser. The normalizers are
pure functions of a parsed response, so normalized rows can always be regenerated from the
tape (see ``espn_capture.state_rows_from_tape``).

Verified response shapes (live smoke, 2026-10-06):

* ``/basketball/nba/scoreboard?dates=YYYYMMDD``: ``events[]`` with ``date`` (``2026-10-07T00:00Z``,
  no seconds), ``status{clock(float s remaining), displayClock, period, type{name,state,
  completed,detail,shortDetail}}``, ``competitions[0]{neutralSite, venue, competitors[{homeAway,
  score(str), team{id, abbreviation, displayName, shortDisplayName, location}}]}``. The ``dates``
  parameter groups by the America/New_York day (a 10 PM ET tip with a ``02:00Z`` UTC start
  appears under the previous date).
* ``/basketball/mens-college-basketball/scoreboard?dates=...&groups=50&limit=300`` returns every
  D1 game (149 on 2026-01-10) vs 19 without ``groups``.
* ``/summary?event=ID``: ``plays[]{id, sequenceNumber(str), type{id,text}, text, period{number,
  displayValue}, clock{displayValue}, awayScore, homeScore, scoringPlay, scoreValue, team{id},
  wallclock (UTC, seconds)}``, ``header{id, competitions[0]{date, neutralSite, status, competitors}}``,
  ``wallclockAvailable``, ``meta{lastUpdatedAt, firstPlayWallClock, lastPlayWallClock, gameState}``.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from typing import Any, Callable

from .config import ArchiveConfig
from .http_common import HttpFetcher, HttpResult, SharedTape, Transport
from .teams import ncaab_code_from_espn_abbr, nba_catalog
from .time_common import fmt_utc, parse_utc

ESPN_PATHS = {"NBA": "basketball/nba", "NCAAB": "basketball/mens-college-basketball"}

# registry state vocabulary
S_SCHEDULED, S_LIVE, S_FINAL, S_POSTPONED, S_CANCELLED = "scheduled", "live", "final", "postponed", "cancelled"
LIVE_STATES = frozenset({S_LIVE})
SEASON_TYPE_NAMES = {1: "PRESEASON", 2: "REGULAR", 3: "POSTSEASON"}


# ================================================================== rows


@dataclass(slots=True)
class StateRow:
    espn_game_id: str
    sport: str | None = None
    status_name: str | None = None       # STATUS_SCHEDULED, STATUS_IN_PROGRESS, STATUS_FINAL ...
    status_state: str | None = None      # pre | in | post
    status_detail: str | None = None
    status_short_detail: str | None = None
    completed: bool = False
    period: int | None = None
    clock_display: str | None = None
    clock_s: float | None = None         # seconds remaining in the period; None if unparseable
    home_team_id: str | None = None
    home_abbr: str | None = None         # ESPN's own abbreviation (NY, GS, UTAH ...)
    home_code: str | None = None         # canonical Kalshi-style code when resolvable
    home_name: str | None = None
    home_short: str | None = None
    home_location: str | None = None
    home_score: int | None = None
    away_team_id: str | None = None
    away_abbr: str | None = None
    away_code: str | None = None
    away_name: str | None = None
    away_short: str | None = None
    away_location: str | None = None
    away_score: int | None = None
    start_time_utc: str | None = None    # ``2026-10-07T00:00:00Z``
    neutral_site: bool | None = None
    venue_name: str | None = None
    season_type: int | None = None       # ESPN: 1 pre, 2 regular, 3 post
    # provenance, filled by the capture layer / tape rebuild
    source: str | None = None            # scoreboard | summary
    recv_wall_ns: int | None = None
    recv_mono_ns: int | None = None
    rec_idx: int | None = None

    def state_key(self) -> tuple:
        """Everything that describes the game state, excluding provenance."""
        return (self.status_name, self.status_state, self.period, self.clock_display, self.clock_s,
                self.home_score, self.away_score, self.start_time_utc, self.completed)

    def as_dict(self) -> dict:
        return asdict(self)

    @property
    def registry_state(self) -> str:
        return registry_state(self.status_name, self.status_state, self.completed)


@dataclass(slots=True)
class PlayRow:
    espn_game_id: str | None
    play_id: str
    sequence_number: int | None
    sequence_raw: str | None
    period: int | None
    period_display: str | None
    clock_display: str | None
    clock_s: float | None
    text: str | None
    type_id: str | None
    type_text: str | None
    home_score: int | None
    away_score: int | None
    scoring_play: bool | None
    score_value: int | None
    team_id: str | None
    wallclock_utc: str | None            # ESPN's per-play wall clock when given
    wallclock_ns: int | None
    shooting_play: bool | None = None
    recv_wall_ns: int | None = None
    recv_mono_ns: int | None = None
    rec_idx: int | None = None

    def as_dict(self) -> dict:
        return asdict(self)


# ================================================================== helpers

_CLOCK_MS = re.compile(r"^\s*(\d+):(\d{1,2})(?:\.(\d+))?\s*$")
_CLOCK_S = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*$")


def parse_clock(display: Any) -> float | None:
    """``'12:00'`` -> 720.0, ``'8.8'`` -> 8.8, ``'0:09'`` -> 9.0; None when unparseable."""
    if display is None:
        return None
    if isinstance(display, (int, float)) and not isinstance(display, bool):
        return float(display)
    s = str(display)
    m = _CLOCK_MS.match(s)
    if m:
        secs = int(m.group(1)) * 60 + int(m.group(2))
        if m.group(3):
            secs += float("0." + m.group(3))
        return float(secs)
    m = _CLOCK_S.match(s)
    if m:
        return float(m.group(1))
    return None


def _int(v: Any) -> int | None:
    try:
        if v is None or v == "":
            return None
        return int(float(v))
    except (TypeError, ValueError):
        return None


def registry_state(status_name: str | None, status_state: str | None, completed: bool = False) -> str:
    """Map an ESPN status to the registry vocabulary (scheduled|live|final|postponed|cancelled)."""
    name = (status_name or "").upper()
    state = (status_state or "").lower()
    if "POSTPONED" in name:
        return S_POSTPONED
    if "CANCEL" in name:
        return S_CANCELLED
    if completed or state == "post" or "FINAL" in name or "FORFEIT" in name:
        return S_FINAL
    if state == "in" or name in ("STATUS_IN_PROGRESS", "STATUS_HALFTIME", "STATUS_END_PERIOD"):
        return S_LIVE
    if "DELAY" in name or "SUSPEND" in name:
        # a delayed game that has not started stays scheduled; ESPN sets state=in once it has
        return S_LIVE if state == "in" else S_SCHEDULED
    return S_SCHEDULED


def _status_fields(status: dict | None) -> dict:
    status = status or {}
    typ = status.get("type") or {}
    period = _int(status.get("period"))
    state = typ.get("state")
    display = status.get("displayClock")
    clock_s = None
    raw_clock = status.get("clock")
    if period and period >= 1:
        if isinstance(raw_clock, (int, float)) and not isinstance(raw_clock, bool):
            clock_s = float(raw_clock)
        else:
            clock_s = parse_clock(display)
    return {
        "status_name": typ.get("name"), "status_state": state,
        "status_detail": typ.get("detail"), "status_short_detail": typ.get("shortDetail"),
        "completed": bool(typ.get("completed")), "period": period,
        "clock_display": display if display not in ("",) else None, "clock_s": clock_s,
    }


def _team_fields(prefix: str, comp: dict, sport: str | None) -> dict:
    team = comp.get("team") or {}
    abbr = team.get("abbreviation")
    tid = team.get("id", comp.get("id"))
    tid = str(tid) if tid is not None else None
    code = canonical_code(sport, tid, abbr)
    return {
        f"{prefix}_team_id": tid, f"{prefix}_abbr": abbr, f"{prefix}_code": code,
        f"{prefix}_name": team.get("displayName"), f"{prefix}_short": team.get("shortDisplayName"),
        f"{prefix}_location": team.get("location"), f"{prefix}_score": _int(comp.get("score")),
    }


def canonical_code(sport: str | None, team_id: str | None, abbr: str | None) -> str | None:
    """Kalshi-style code for an ESPN team: catalog (id) first for NBA, alias tables otherwise."""
    if sport == "NBA":
        cat = nba_catalog()
        row = cat.from_espn_id(team_id) or cat.from_espn_abbrev(abbr)
        return row.kalshi_abbrev if row else None
    if sport == "NCAAB":
        return ncaab_code_from_espn_abbr(abbr) or (abbr.upper() if abbr else None)
    return abbr.upper() if abbr else None


def _state_from_competition(ev_id: str, comp: dict, status: dict | None, start_raw: str | None,
                            sport: str | None, season_type: int | None, source: str) -> StateRow | None:
    comps = comp.get("competitors") or []
    home = next((c for c in comps if c.get("homeAway") == "home"), None)
    away = next((c for c in comps if c.get("homeAway") == "away"), None)
    if home is None or away is None:
        return None
    start = parse_utc(start_raw)
    venue = comp.get("venue") or {}
    row = StateRow(espn_game_id=str(ev_id), sport=sport, start_time_utc=fmt_utc(start),
                   neutral_site=comp.get("neutralSite") if isinstance(comp.get("neutralSite"), bool) else None,
                   venue_name=venue.get("fullName"), season_type=season_type, source=source)
    for k, v in {**_status_fields(status), **_team_fields("home", home, sport),
                 **_team_fields("away", away, sport)}.items():
        setattr(row, k, v)
    return row


# ================================================================== normalizers


def normalize_scoreboard(obj: dict | None, *, sport: str | None = None) -> list[StateRow]:
    """Scoreboard JSON -> one StateRow per usable event (two competitors with home/away)."""
    if not isinstance(obj, dict):
        return []
    league_type = None
    try:
        league_type = _int(obj["leagues"][0]["season"]["type"]["type"])
    except (KeyError, IndexError, TypeError):
        pass
    rows: list[StateRow] = []
    for ev in obj.get("events") or []:
        comps = ev.get("competitions") or []
        if not comps or ev.get("id") is None:
            continue
        c = comps[0]
        season = ev.get("season") or {}
        stype = _int(season.get("type")) if isinstance(season, dict) else None
        stype = stype if stype is not None else league_type
        status = c.get("status") or ev.get("status")
        row = _state_from_competition(ev["id"], c, status, c.get("date") or ev.get("date"), sport, stype,
                                      "scoreboard")
        if row is not None:
            rows.append(row)
    return rows


def normalize_summary_state(obj: dict | None, *, sport: str | None = None) -> StateRow | None:
    """State from a summary's ``header`` (also present in trimmed plays-delta bodies)."""
    if not isinstance(obj, dict):
        return None
    header = obj.get("header") or {}
    comps = header.get("competitions") or []
    if not comps or header.get("id") is None:
        return None
    season = header.get("season") or {}
    stype = _int(season.get("type")) if isinstance(season, dict) else None
    c = comps[0]
    return _state_from_competition(header["id"], c, c.get("status"), c.get("date"), sport, stype, "summary")


def normalize_plays(obj: dict | None, *, espn_game_id: str | None = None) -> list[PlayRow]:
    """Summary (or trimmed plays-delta) JSON -> PlayRow list in ESPN order."""
    if not isinstance(obj, dict):
        return []
    gid = espn_game_id
    if gid is None:
        h = obj.get("header") or {}
        gid = str(h["id"]) if h.get("id") is not None else None
    out: list[PlayRow] = []
    for p in obj.get("plays") or []:
        pid = p.get("id")
        if pid is None:
            continue
        period = p.get("period") or {}
        clock = p.get("clock") or {}
        typ = p.get("type") or {}
        team = p.get("team") or {}
        seq_raw = p.get("sequenceNumber")
        wc = p.get("wallclock")
        wdt = parse_utc(wc)
        out.append(PlayRow(
            espn_game_id=gid, play_id=str(pid), sequence_number=_int(seq_raw),
            sequence_raw=str(seq_raw) if seq_raw is not None else None,
            period=_int(period.get("number")), period_display=period.get("displayValue"),
            clock_display=clock.get("displayValue"), clock_s=parse_clock(clock.get("displayValue")),
            text=p.get("text"), type_id=str(typ["id"]) if typ.get("id") is not None else None,
            type_text=typ.get("text"), home_score=_int(p.get("homeScore")), away_score=_int(p.get("awayScore")),
            scoring_play=p.get("scoringPlay") if isinstance(p.get("scoringPlay"), bool) else None,
            score_value=_int(p.get("scoreValue")),
            team_id=str(team["id"]) if team.get("id") is not None else None,
            wallclock_utc=wc if isinstance(wc, str) else None,
            wallclock_ns=int(wdt.timestamp() * 1_000_000_000) if wdt else None,
            shooting_play=p.get("shootingPlay") if isinstance(p.get("shootingPlay"), bool) else None,
        ))
    return out


def trim_summary_for_delta(obj: dict, seen_play_ids: set[str]) -> dict:
    """Body stored for a non-snapshot summary poll: new plays (verbatim) + header, nothing else."""
    plays = [p for p in (obj.get("plays") or []) if str(p.get("id")) not in seen_play_ids]
    return {"_body_kind": "PLAYS_DELTA", "header": obj.get("header"), "plays": plays,
            "meta": obj.get("meta"), "wallclockAvailable": obj.get("wallclockAvailable")}


# ================================================================== client


class EspnClient:
    """Honest ESPN site-API client (scoreboard + summary) with retry, rate limit and tape."""

    def __init__(self, config: ArchiveConfig, *, transport: Transport | None = None,
                 tape: SharedTape | None = None, sleep: Callable[[float], None] = time.sleep,
                 mono: Callable[[], float] = time.monotonic):
        self.config = config
        self.fetcher = HttpFetcher(
            source="espn", user_agent=config.user_agent, transport=transport, rps=config.espn_max_rps,
            burst=2.0, timeout_s=config.http_timeout_s, max_attempts=3, backoff_base_s=config.http_backoff_base_s,
            backoff_cap_s=config.http_backoff_cap_s, sleep=sleep, mono=mono, tape=tape)

    def scoreboard_url(self, sport: str, d: date | str) -> str:
        ds = d.strftime("%Y%m%d") if isinstance(d, (date, datetime)) else str(d).replace("-", "")
        base = f"{self.config.espn_base_url}/{ESPN_PATHS[sport]}/scoreboard?dates={ds}"
        if sport == "NCAAB":
            base += "&groups=50&limit=300"      # all of D1; without groups ESPN returns ~19 games
        return base

    def summary_url(self, sport: str, event_id: str) -> str:
        return f"{self.config.espn_base_url}/{ESPN_PATHS[sport]}/summary?event={event_id}"

    def scoreboard(self, sport: str, d: date | str, *, dedupe: bool = True, max_attempts: int | None = None,
                   record: bool = True) -> HttpResult:
        return self.fetcher.get(self.scoreboard_url(sport, d), max_attempts=max_attempts, record=record,
                                dedupe=dedupe)

    def summary(self, sport: str, event_id: str, *, max_attempts: int | None = None) -> HttpResult:
        """Fetch only; the caller decides what body to record (FULL snapshot or PLAYS_DELTA)."""
        return self.fetcher.get(self.summary_url(sport, event_id), max_attempts=max_attempts, record=False)

    def scoreboard_rows(self, sport: str, d: date | str, **kw) -> tuple[list[StateRow], HttpResult]:
        res = self.scoreboard(sport, d, **kw)
        return (normalize_scoreboard(res.json(), sport=sport) if res.ok else []), res
