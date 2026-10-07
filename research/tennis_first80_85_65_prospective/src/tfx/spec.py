"""Match metadata (``MatchSpec``) parsed from Kalshi events / milestones / series records.

Everything here is DESCRIPTIVE (tier, round, surface, best-of, names). The raw Kalshi fields are kept verbatim so
classification can be re-derived at report time. ``fee_type`` / ``fee_multiplier`` come from ``/series/{ticker}`` read
at discovery time and are the only fields the execution model consumes.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

from . import config as C
from . import fees as F


@dataclass
class MatchSpec:
    event_ticker: str
    series: str
    tickers: list[str]
    players: dict = field(default_factory=dict)          # ticker -> player name (Kalshi yes_sub_title)
    tour: str | None = None                              # milestone details.tour
    tournament_name: str | None = None                   # milestone details.tournament_name / event competition
    round: str | None = None
    best_of: int | None = None
    gender: str | None = None
    milestone_id: str | None = None
    competitor_ids: dict = field(default_factory=dict)   # ticker -> Kalshi competitor uuid
    fee_type: str | None = None
    fee_multiplier_milli: int | None = None
    occurrence_datetime: str | None = None               # descriptive only: NOT a start time (see phase.py)
    rules_primary: str | None = None
    first_seen_utc: str | None = None
    raw: dict = field(default_factory=dict)

    @property
    def market_pair_ok(self) -> bool:
        return len(self.tickers) == 2 and len(set(self.tickers)) == 2

    def opponent_of(self, ticker: str) -> str | None:
        o = [t for t in self.tickers if t != ticker]
        return self.players.get(o[0]) if len(o) == 1 else None

    def to_json(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_json(d: dict) -> "MatchSpec":
        known = {k: d[k] for k in MatchSpec.__dataclass_fields__ if k in d}
        return MatchSpec(**known)


def series_of(ticker: str) -> str:
    return ticker.split("-", 1)[0]


def spec_from_event(event: dict, *, series_info: dict | None = None, milestone: dict | None = None,
                    first_seen_utc: str | None = None) -> MatchSpec | None:
    """Kalshi ``/events/{ticker}?with_nested_markets=true`` object (+ optional ``/series`` and milestone objects)."""
    et = event.get("event_ticker")
    if not isinstance(et, str):
        return None
    series = event.get("series_ticker") or series_of(et)
    markets = [m for m in (event.get("markets") or []) if isinstance(m, dict) and isinstance(m.get("ticker"), str)]
    tickers = sorted(m["ticker"] for m in markets)
    players = {m["ticker"]: (m.get("yes_sub_title") or m.get("title")) for m in markets}
    comp_ids = {m["ticker"]: (m.get("custom_strike") or {}).get("tennis_competitor") for m in markets}
    md = (milestone or {}).get("details") or {}
    pm = event.get("product_metadata") or {}
    best_of = md.get("best_of")
    try:
        best_of = int(best_of) if best_of is not None else None
    except (TypeError, ValueError):
        best_of = None
    fee_type = (series_info or {}).get("fee_type")
    mult = F.multiplier_milli((series_info or {}).get("fee_multiplier"))
    first = markets[0] if markets else {}
    return MatchSpec(
        event_ticker=et, series=series, tickers=tickers, players=players,
        tour=md.get("tour"), tournament_name=md.get("tournament_name") or pm.get("competition"),
        round=md.get("round"), best_of=best_of, gender=md.get("gender"),
        milestone_id=(milestone or {}).get("id"), competitor_ids=comp_ids,
        fee_type=fee_type, fee_multiplier_milli=mult,
        occurrence_datetime=first.get("occurrence_datetime"), rules_primary=first.get("rules_primary"),
        first_seen_utc=first_seen_utc,
        raw={"event": {k: v for k, v in event.items() if k != "markets"}, "series": series_info or {},
             "milestone_details": md},
    )


def in_universe(series: str) -> bool:
    return series in C.SERIES
