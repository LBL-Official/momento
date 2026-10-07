"""Chronological events the shadow engine consumes.

All events carry ``t`` (the collector's receipt wall clock, integer ns) and ``rec`` (the tape ``rec_idx``; the
tie-break inside one timestamp). The tape order (``rec``) is authoritative for one stream; ``t`` orders streams.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class Ev:
    t: int
    rec: int


@dataclass(slots=True)
class SnapshotEv(Ev):
    ticker: str = ""
    yes: dict = field(default_factory=dict)      # price_e4 -> qty_h
    no: dict = field(default_factory=dict)
    gen: int = 0
    reason: str = ""


@dataclass(slots=True)
class DeltaEv(Ev):
    ticker: str = ""
    side: str = ""                               # 'yes' | 'no'
    price: int = 0
    delta_h: int = 0
    gen: int = 0


@dataclass(slots=True)
class FaultEv(Ev):
    """The market's book generation ended (gap / reorder / corruption / disconnect): decisions stop until the next
    snapshot."""
    ticker: str = ""
    reason: str = ""


@dataclass(slots=True)
class TradeEv(Ev):
    ticker: str = ""
    yes_price: int = 0                           # price_e4 of the YES leg
    count_h: int = 0
    taker_side: str | None = None                # 'yes' = taker bought YES (hit asks); 'no' = taker sold YES (hit bids)
    trade_id: str | None = None
    src_ts_ms: int | None = None


@dataclass(slots=True)
class QualityEv(Ev):
    ev: str = ""
    ticker: str | None = None
    detail: str = ""


@dataclass(slots=True)
class StatusEv(Ev):
    ticker: str | None = None
    event_type: str = ""
    status: str | None = None
    result: str | None = None


@dataclass(slots=True)
class PollEv(Ev):
    """One ``live_data`` observation of a match (``state`` is the normalised phase, see ``phase.py``)."""
    milestone_id: str = ""
    state: str = ""
    status: str = ""
    widget_status: str = ""
    req_start_ns: int | None = None
    details: dict = field(default_factory=dict)


@dataclass(slots=True)
class FeedGapEv(Ev):
    """No WS frame of any market for longer than ``STALE_FEED_S``: every book is stale from ``t`` to ``t_end``."""
    t_end: int = 0


@dataclass(slots=True)
class EndEv(Ev):
    """End of data for a match (last record processed)."""


@dataclass(slots=True)
class BookCheckEv(Ev):
    """A REST ``/markets/{ticker}/orderbook`` response (recorded by the agent): ``t`` is the RECEIVE time. Compared with the
    replayed book to detect silent divergence; never used to decide or fill."""
    ticker: str = ""
    yes: dict = field(default_factory=dict)      # price_e4 -> qty_h
    no: dict = field(default_factory=dict)
    req_start_ns: int | None = None
