"""Canonical event and record schemas.

Events are the ONLY input to the engine (live or replay). Each event carries the local receive
wall clock (``wall_ns``, UTC) and monotonic clock (``mono_ns``) plus whatever source timestamps
exist. Records are the engine's outputs and are JSON-serialisable dicts produced by ``to_record``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Optional

# ----------------------------------------------------------------------------------------- events
EV_KALSHI_SNAPSHOT = "kalshi_snapshot"
EV_KALSHI_DELTA = "kalshi_delta"
EV_KALSHI_TRADE = "kalshi_trade"
EV_KALSHI_TICKER = "kalshi_ticker"
EV_KALSHI_LIFECYCLE = "kalshi_lifecycle"
EV_KALSHI_CONN = "kalshi_conn"          # connection state: connected / disconnected / resync
EV_MARKETS = "markets"                  # discovery: a game's executable market set
EV_BETONLINE = "betonline"
EV_GAME_STATE = "game_state"
EV_SETTLEMENT = "settlement"            # final result observed (ESPN final / Kalshi determined)
EV_TICK = "tick"                        # periodic timer; recorded so replay is identical
EV_PRIOR_RESTORE = "prior_restore"      # service start mid-game: the stored FROZEN_AT_TIP prior re-emitted as an event


@dataclass(slots=True)
class Event:
    kind: str
    wall_ns: int
    mono_ns: int
    game_key: Optional[str] = None
    payload: dict = field(default_factory=dict)
    seq_id: int = 0                      # service-assigned monotone id (ties broken by this in replay)

    def to_record(self) -> dict:
        return {"kind": self.kind, "wall_ns": self.wall_ns, "mono_ns": self.mono_ns, "game_key": self.game_key,
                "seq_id": self.seq_id, "payload": self.payload}

    @classmethod
    def from_record(cls, rec: dict) -> "Event":
        return cls(rec["kind"], int(rec["wall_ns"]), int(rec["mono_ns"]), rec.get("game_key"), rec.get("payload") or {},
                   int(rec.get("seq_id") or 0))


# ------------------------------------------------------------------------------------ game state
@dataclass(slots=True)
class GameState:
    status: str = "pre"                  # pre | in | post | unknown
    period: int = 0
    clock_s: Optional[float] = None      # seconds remaining in the period
    home_score: int = 0
    away_score: int = 0
    source_ts: Optional[str] = None
    wall_ns: int = 0
    version: int = 0
    final: bool = False
    anomaly: Optional[str] = None        # CLOCK_BACKWARD | SCORE_BACKWARD


@dataclass(slots=True)
class ExternalQuote:
    """One normalized BetOnline full-game observation (raw retained separately)."""
    family: str                         # spread | total | moneyline
    side: str                           # home | away | over | under
    line: Optional[float]
    american: Optional[int]
    implied: Optional[float]
    no_vig: Optional[float]
    status: str
    observed_wall_ns: int
    version: int


@dataclass(slots=True)
class ExternalState:
    """Latest BetOnline board for one game."""
    provider_event_id: Optional[str] = None
    spread_home_line: Optional[float] = None     # home line (negative = home favoured)
    spread_home_novig: Optional[float] = None    # P(home covers spread_home_line) de-vigged
    total_line: Optional[float] = None
    total_over_novig: Optional[float] = None
    ml_home_novig: Optional[float] = None
    overround_spread: Optional[float] = None
    overround_total: Optional[float] = None
    overround_ml: Optional[float] = None
    status: str = "UNAVAILABLE"                  # open | MARKET_SUSPENDED | UNAVAILABLE | ...
    observed_wall_ns: int = 0
    version: int = 0
    identical_since_wall_ns: int = 0             # how long the board has been unchanged
    poll_count: int = 0
    change_count: int = 0
    # V2 freshness model (feed-side states, see betonline_feed.py)
    state: str = "BETONLINE_MISSING"
    first_seen_wall_ns: int = 0
    last_change_wall_ns: int = 0
    consecutive_failures: int = 0
    request_start_ns: int = 0
    response_end_ns: int = 0
    league_key: Optional[str] = None
    post_tip: bool = False
    spread_home_american: Optional[int] = None
    spread_away_american: Optional[int] = None
    total_over_american: Optional[int] = None
    total_under_american: Optional[int] = None
    ml_home_american: Optional[int] = None
    ml_away_american: Optional[int] = None


@dataclass(slots=True)
class Prior:
    """PREGAME_PRIOR_INPUT. Frozen at tip-off."""
    mu_margin: float = 0.0               # expected home - away
    mu_total: float = 226.0
    sigma_margin: float = 13.0
    sigma_total: float = 20.0
    mu_margin_sd: float = 1.5
    mu_total_sd: float = 2.5
    source_margin: str = "NONE"          # BETONLINE_SPREAD | KALSHI_NONTARGET_LADDER | NONE
    source_total: str = "NONE"
    version: int = 0
    frozen: bool = False
    calibration: str = "UNCALIBRATED_PRIOR_DEFAULTS"
    external_version: Optional[int] = None
    prior_id: Optional[str] = None             # PREGAME_PRIOR_VERSION: "<game>|<version>|<hash>", set when frozen
    earliest_spread_home_line: Optional[float] = None
    earliest_total_line: Optional[float] = None
    latest_spread_home_line: Optional[float] = None
    latest_total_line: Optional[float] = None
    external_observations: int = 0


def rec(obj: Any) -> dict:
    return asdict(obj)
