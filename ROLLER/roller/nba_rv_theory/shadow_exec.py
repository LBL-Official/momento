"""ShadowExecutionRouter: the ONLY sink for strategy orders. It has no network capability, no
venue client, and no credentials. It records hypothetical orders and resolves simulated fills
against the recorded book at the simulated arrival time.

Taker fills: ``book at (decision + latency)``, walking visible depth up to ``decision price +
max_slippage``. Maker fills: NEVER assumed; credited only when subsequent qualifying trade prints
at the resting price exceed the queue ahead (depth resting at that level when the order was
placed) plus the order size (conservative, documented).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from roller.nba_rv_theory import LIVE_EXECUTION, MODE
from roller.nba_rv_theory.book import Book
from roller.nba_rv_theory.config import ExecutionConfig
from roller.nba_rv_theory.fees import MAKER, TAKER, FeeModel, order_fee_centicents

assert MODE == "SHADOW" and LIVE_EXECUTION is False


class LiveSubmissionAttempted(RuntimeError):
    """Raised if anything ever asks the router to submit for real. There is no such path."""


@dataclass(slots=True)
class ShadowOrder:
    order_id: str
    episode_id: str
    signal_id: str
    game_key: str
    ticker: str
    side: str                  # YES | NO (NO buy is modelled as selling YES at the bid)
    liquidity: str             # TAKER | MAKER
    qty: int                   # contracts
    decision_wall_ns: int
    decision_price_c: float    # executable price at decision (YES ask for YES, NO ask for NO)
    limit_price_c: float
    book_at_decision: dict
    purpose: str               # ENTRY | EXIT | LOCK
    scenario_ms: Optional[int] = None   # for EXIT/LOCK orders bound to a position scenario


@dataclass(slots=True)
class ShadowFill:
    order_id: str
    scenario_ms: int
    arrival_wall_ns: int
    resolved_wall_ns: int
    filled_qty: int
    avg_price_c: Optional[float]
    fee_c: float
    slippage_c: Optional[float]
    book_at_arrival: dict
    status: str                # FILLED | PARTIAL | NO_FILL


@dataclass(slots=True)
class Position:
    position_id: str
    scenario_ms: int
    episode_id: str
    game_key: str
    ticker: str
    spec: object
    side: str
    qty: int
    entry_price_c: float       # price paid per contract for the side (YES price or NO price)
    entry_fee_c: float
    entry_wall_ns: int
    entry_fair: float
    entry_mid: float
    entry_z: float
    liquidity: str
    open: bool = True
    exit_price_c: Optional[float] = None
    exit_fee_c: float = 0.0
    exit_wall_ns: Optional[int] = None
    exit_reason: Optional[str] = None
    realized_c: Optional[float] = None       # total P&L in cents for the whole position
    locked_with: Optional[str] = None
    lock_profit_c: Optional[float] = None


@dataclass(slots=True)
class Pending:
    order: ShadowOrder
    scenario_ms: int
    arrival_wall_ns: int


@dataclass(slots=True)
class MakerWatch:
    order: ShadowOrder
    price_e4: int
    queue_ahead_h: int
    consumed_h: int = 0
    done: bool = False


class ShadowExecutionRouter:
    def __init__(self, cfg: ExecutionConfig, fees_for_ticker) -> None:
        self.cfg = cfg
        self._fees_for = fees_for_ticker
        self.pending: list[Pending] = []
        self.makers: list[MakerWatch] = []
        self._n = 0
        self.live_submission_calls = 0   # must stay 0 forever; asserted in tests

    # ---- barrier --------------------------------------------------------------------------
    def submit_live(self, *_args, **_kwargs):  # pragma: no cover - exists to be refused
        self.live_submission_calls += 1
        raise LiveSubmissionAttempted("NBA RV Theory is SHADOW ONLY; no live submission path exists")

    # ---- orders -----------------------------------------------------------------------------
    def new_order_id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}-{self._n:08d}"

    def place_taker(self, order: ShadowOrder, scenarios_ms) -> None:
        for ms in scenarios_ms:
            self.pending.append(Pending(order, int(ms), order.decision_wall_ns + int(ms) * 1_000_000))

    def place_maker(self, order: ShadowOrder, book: Book) -> None:
        """Join the best YES bid (YES buy) / best YES ask (NO buy == sell YES). Queue ahead = resting depth."""
        if order.side == "YES":
            price_e4 = int(round(order.decision_price_c * 100))
            resting = book.yes.get(price_e4, 0)
        else:
            price_e4 = int(round((100.0 - order.decision_price_c) * 100))  # YES-ask price for the NO buy
            resting = book.no.get(10_000 - price_e4, 0)
        self.makers.append(MakerWatch(order, price_e4, resting))

    # ---- resolution -------------------------------------------------------------------------
    def resolve_due(self, now_wall_ns: int, book_for: dict, fees_for) -> list[ShadowFill]:
        """Resolve pending taker fills whose arrival time has passed. ``book_for[ticker]`` is the
        book BEFORE applying the event that carries ``now_wall_ns`` (i.e. the book at arrival)."""
        if not self.pending:
            return []
        out: list[ShadowFill] = []
        keep: list[Pending] = []
        for p in self.pending:
            if p.arrival_wall_ns > now_wall_ns:
                keep.append(p)
                continue
            book = book_for.get(p.order.ticker)
            out.append(self._fill_taker(p, book, now_wall_ns, fees_for(p.order.ticker)))
        self.pending = keep
        return out

    def _fill_taker(self, p: Pending, book: Optional[Book], now_ns: int, fees: FeeModel) -> ShadowFill:
        o = p.order
        qty_h = o.qty * 100
        if book is None or not book.synced:
            return ShadowFill(o.order_id, p.scenario_ms, p.arrival_wall_ns, now_ns, 0, None, 0.0, None,
                              {} if book is None else book.top(), "NO_FILL")
        limit_e4 = int(round(o.limit_price_c * 100))
        if o.side == "YES":
            filled_h, cost = book.walk_buy_yes(qty_h, limit_e4)
        else:
            # buying NO at no_ask == selling YES into YES bids at (100 - no_ask)
            yes_limit = 10_000 - limit_e4
            filled_h, proceeds = book.walk_sell_yes(qty_h, yes_limit)
            cost = filled_h * 10_000 - proceeds
        if filled_h <= 0:
            return ShadowFill(o.order_id, p.scenario_ms, p.arrival_wall_ns, now_ns, 0, None, 0.0, None, book.top(), "NO_FILL")
        filled = filled_h // 100
        if filled <= 0:
            return ShadowFill(o.order_id, p.scenario_ms, p.arrival_wall_ns, now_ns, 0, None, 0.0, None, book.top(), "NO_FILL")
        avg_c = cost / filled_h / 100.0
        fee_c = order_fee_centicents(TAKER, filled, max(1, min(99, int(round(avg_c)))), fees) / 100.0
        status = "FILLED" if filled >= o.qty else "PARTIAL"
        return ShadowFill(o.order_id, p.scenario_ms, p.arrival_wall_ns, now_ns, filled, avg_c, fee_c,
                          avg_c - o.decision_price_c, book.top(), status)

    def on_trade(self, ticker: str, yes_price_e4: int, count_h: int, taker_side: Optional[str], wall_ns: int,
                 fees_for) -> list[ShadowFill]:
        """Maker credit: a YES buy resting at price P is hit by prints where the taker SOLD YES
        (``taker_side == 'no'``) at a price <= P; a NO buy (resting YES ask) by prints where the
        taker BOUGHT YES at a price >= P."""
        out = []
        for w in self.makers:
            if w.done or w.order.ticker != ticker:
                continue
            if w.order.side == "YES":
                qualifies = taker_side == "no" and yes_price_e4 <= w.price_e4
            else:
                qualifies = taker_side == "yes" and yes_price_e4 >= w.price_e4
            if not qualifies:
                continue
            w.consumed_h += count_h
            need = w.queue_ahead_h + w.order.qty * 100
            if w.consumed_h >= need:
                w.done = True
                price_c = w.order.decision_price_c
                fee_c = order_fee_centicents(MAKER, w.order.qty, max(1, min(99, int(round(price_c)))), fees_for(ticker)) / 100.0
                out.append(ShadowFill(w.order.order_id, -1, wall_ns, wall_ns, w.order.qty, price_c, fee_c, 0.0, {}, "FILLED"))
        self.makers = [w for w in self.makers if not w.done]
        return out

    def cancel_all_makers(self) -> int:
        n = len(self.makers)
        self.makers = []
        return n

    def cancel_makers(self, ticker: str) -> int:
        n = sum(1 for w in self.makers if w.order.ticker == ticker)
        self.makers = [w for w in self.makers if w.order.ticker != ticker]
        return n
