"""Kalshi NBA full-game contracts as payoff regions of the terminal state (M, T).

``M = home - away`` final points, ``T = home + away``. Settlement predicates follow the market
``rules_primary`` text observed on 2026-10-07 (see docs/operations/NBA_RV_THEORY.md):

* winner (``KXNBAGAME-<date><AWAY><HOME>-<TEAM>``): "If <TEAM> wins ... resolves to Yes". No ties
  in the NBA (overtime), so there is no push.
* spread (``KXNBASPREAD-<date><AWAY><HOME>-<TEAM><N>``): "If <TEAM> wins by more than <K> points",
  ``strike_type = greater``, ``floor_strike = K`` (half points; integer strikes handled as strict
  ``>`` with the push case resolving NO, which is what "more than" means).
* total (``KXNBATOTAL-<date><AWAY><HOME>-<N>``): "If over <U> total points are scored",
  ``strike_type = greater``, ``floor_strike = U``; strict ``>``.

Only these three families are executable for the strategy. Everything else is information.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

FAMILY_WINNER = "winner"
FAMILY_SPREAD = "spread"
FAMILY_TOTAL = "total"
FAMILIES = (FAMILY_WINNER, FAMILY_SPREAD, FAMILY_TOTAL)
SERIES = {"KXNBAGAME": FAMILY_WINNER, "KXNBASPREAD": FAMILY_SPREAD, "KXNBATOTAL": FAMILY_TOTAL}

_EVENT_RE = re.compile(r"^(KXNBAGAME|KXNBASPREAD|KXNBATOTAL)-(\d{2})([A-Z]{3})(\d{2})([A-Z0-9]+)$")
_MONTHS = {"JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AUG": 8, "SEP": 9,
           "OCT": 10, "NOV": 11, "DEC": 12}
# Kalshi NBA abbreviations (3 letters) used in tickers. Mirrors research/vital/bots/nba-001/strategy/nba_teams_v1.json.
KALSHI_NBA_CODES = frozenset({
    "ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GSW", "HOU", "IND", "LAC", "LAL",
    "MEM", "MIA", "MIL", "MIN", "NOP", "NYK", "OKC", "ORL", "PHI", "PHX", "POR", "SAC", "SAS", "TOR",
    "UTA", "WAS",
})
# ESPN abbreviation -> Kalshi abbreviation (same table as research/kalshi_archive/python/momento_archive/teams.py).
ESPN_NBA_ALIASES = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}


def kalshi_code_from_espn(abbr: Optional[str]) -> Optional[str]:
    a = (abbr or "").upper()
    if not a:
        return None
    code = ESPN_NBA_ALIASES.get(a, a)
    return code if code in KALSHI_NBA_CODES else None


@dataclass(frozen=True)
class EventKey:
    series: str
    family: str
    yy: int
    month: int
    day: int
    away: str
    home: str
    event_ticker: str

    @property
    def game_key(self) -> str:
        """Venue-independent game key shared by the three families: ``26OCT07-MIN@IND``."""
        return f"{self.yy:02d}{_MONTH_NAMES[self.month]}{self.day:02d}-{self.away}@{self.home}"


_MONTH_NAMES = {v: k for k, v in _MONTHS.items()}


def split_team_pair(pair: str) -> Optional[tuple[str, str]]:
    """``MININD`` -> (``MIN``, ``IND``); away is listed first in Kalshi NBA event tickers."""
    for cut in range(2, min(5, len(pair) - 1)):
        a, b = pair[:cut], pair[cut:]
        if a in KALSHI_NBA_CODES and b in KALSHI_NBA_CODES:
            return a, b
    return None


def parse_event_ticker(event_ticker: str) -> Optional[EventKey]:
    m = _EVENT_RE.match(event_ticker)
    if not m:
        return None
    series, yy, mon, dd, pair = m.groups()
    teams = split_team_pair(pair)
    if teams is None or mon not in _MONTHS:
        return None
    return EventKey(series, SERIES[series], int(yy), _MONTHS[mon], int(dd), teams[0], teams[1], event_ticker)


@dataclass(frozen=True)
class MarketSpec:
    """One executable Kalshi contract and its settlement predicate."""

    ticker: str
    event_ticker: str
    game_key: str
    family: str          # winner | spread | total
    team: Optional[str]  # winner/spread: the YES team code; total: None
    is_home: Optional[bool]
    strike: Optional[float]  # spread: K (points, > means win by more than K); total: U
    home: str
    away: str

    # ---- predicate on the terminal state ----------------------------------------------------
    def settles_yes(self, m: int, t: int) -> bool:
        """Exact settlement predicate. ``m`` = home - away, ``t`` = home + away."""
        if self.family == FAMILY_WINNER:
            return m > 0 if self.is_home else m < 0
        if self.family == FAMILY_SPREAD:
            margin = m if self.is_home else -m
            return margin > self.strike
        if self.family == FAMILY_TOTAL:
            return t > self.strike
        raise ValueError(self.family)

    def payoff_yes(self, m: int, t: int) -> int:
        """Terminal payoff of one YES contract in cents."""
        return 100 if self.settles_yes(m, t) else 0

    # ---- normal-model view --------------------------------------------------------------------
    @property
    def variable(self) -> str:
        return "T" if self.family == FAMILY_TOTAL else "M"

    @property
    def home_threshold(self) -> Optional[float]:
        """Threshold ``K`` such that YES == ``M > K`` (home-margin orientation) or ``T > U``.
        For away-oriented contracts YES == ``M < -K``; see ``orientation``."""
        if self.family == FAMILY_WINNER:
            return 0.0
        return float(self.strike)

    @property
    def orientation(self) -> int:
        """+1 when YES is increasing in the variable (home margin / total), -1 when decreasing."""
        if self.family == FAMILY_TOTAL or self.is_home:
            return 1
        return -1

    @property
    def abs_strike(self) -> Optional[float]:
        return None if self.strike is None else abs(float(self.strike))


def market_from_api(market: dict, event: EventKey, home_codes: Optional[dict] = None) -> Optional[MarketSpec]:
    """Build a MarketSpec from a Kalshi ``/markets`` or nested event ``markets[]`` row.

    Spread/total team and strike come from the ticker suffix and ``floor_strike``; the title is
    cross-checked when present ("<Team> wins by over 18.5 points" / "Over 215.5 points").
    """
    ticker = str(market.get("ticker") or "")
    if not ticker.startswith(event.event_ticker + "-"):
        return None
    suffix = ticker[len(event.event_ticker) + 1:]
    family = event.family
    if family == FAMILY_WINNER:
        team = suffix
        if team not in (event.home, event.away):
            return None
        return MarketSpec(ticker, event.event_ticker, event.game_key, family, team, team == event.home, None,
                          event.home, event.away)
    strike = market.get("floor_strike")
    if strike is None:
        return None
    strike = float(strike)
    if market.get("strike_type") not in (None, "greater"):
        return None
    if family == FAMILY_SPREAD:
        mm = re.match(r"^([A-Z]{3})(\d+)$", suffix)
        if not mm:
            return None
        team = mm.group(1)
        if team not in (event.home, event.away):
            return None
        return MarketSpec(ticker, event.event_ticker, event.game_key, family, team, team == event.home, strike,
                          event.home, event.away)
    if family == FAMILY_TOTAL:
        if not suffix.isdigit():
            return None
        return MarketSpec(ticker, event.event_ticker, event.game_key, family, None, None, strike, event.home, event.away)
    return None


def complement_winner_ticker(spec: MarketSpec) -> Optional[str]:
    if spec.family != FAMILY_WINNER:
        return None
    other = spec.away if spec.is_home else spec.home
    return f"{spec.event_ticker}-{other}"
