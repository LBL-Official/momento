"""SHADOW execution lifecycle (``SHADOW_QUEUE_V1``) for one canonical FIRST80 signal.

SHADOW means: no order is ever sent anywhere. The lifecycle replays what a post-only maker bid, a resting 85 sell
and a 65-midpoint taker stop WOULD have done against the captured L2 book and trade tape, with explicit latency and
a queue model, and labels every fill ``SHADOW`` (never ``ACTUAL``). A recorded-fills venue can replace the
simulated one later (``ACTUAL``); the accounting below is the same.

Ordering contract (the engine calls these in this order for every market event of the signal ticker):

    pre_event(t, book)       -> scheduled actions due at or before t run against the PRE-event book
    <book is updated by the engine>
    on_book(...) / on_trade(...)  -> fills and mid-driven decisions against the POST-event state

Frozen behaviour (see PREREGISTRATION.md):

* trigger: signal-ticker mid >= 79; entry = post-only BUY YES at 79 (80 as soon as mid >= 80, never above 80);
  the 79 -> 80 climb is a cancel-replace that loses queue priority;
* an order becomes live ``submit_ms`` after the decision; a cancel is effective ``cancel_ms`` after the decision and
  fills inside that window still count (``CANCEL_RACE_FILL``);
* a post-only order whose price would cross the best ask is rejected (``POST_ONLY_REJECT``) and retried no faster
  than ``RETRY_MIN_S`` while the plan is open;
* target-before-fill: mid >= 85 before any fill cancels the entry (NO TRADE); with a partial fill only the filled
  quantity is a position; the remainder is cancelled and never backfilled;
* every entry fill spawns an immediate resting SELL YES @ 85 for exactly that quantity;
* stop: mid <= 65 with an open position cancels targets and entry, then (after the cancel acknowledgement) SELLS the
  remainder through the displayed bid book with no price floor; an unfilled remainder retries on each book change;
* the 85 maker exit and the 65 stop are separate objects: reaching 85 in the midpoint is not a fill.
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass, field

from . import config as C
from . import fees as F
from .book import Book, ONE

# order states
PENDING, LIVE, REJECTED, CANCELLED, FILLED = "PENDING", "LIVE", "REJECTED", "CANCELLED", "FILLED"
BUY, SELL = "BUY", "SELL"
ENTRY, TARGET, STOP = "ENTRY", "TARGET", "STOP"

# scheduled-action priorities at one instant: cancels first (a cancel decided no later than the submit means the
# order never goes live), amends before activations, the stop sell after the cancels it depends on
P_CANCEL, P_AMEND, P_STOP, P_ACTIVATE, P_RETRY, P_TTL = 0, 1, 2, 3, 4, 1

# exit / entry labels
NO_FILL, PARTIAL_FILL, FULL_FILL = "NO_FILL", "PARTIAL_FILL", "FULL_FILL"

# post-fill ANALYSIS constants (amendment 8; never read by a decision): the reference mid is the first observation REF_DELAY_S after the
# first fill, so the price impact of the fill-causing print is complete; mark-outs are read at these horizons after the fill
REF_DELAY_S = 1.0
MARKOUT_HORIZONS_S = (1, 5, 30, 60)


@dataclass
class LCConfig:
    label: str
    size_h: int
    variant: str = C.PRIMARY_QUEUE_VARIANT
    submit_ms: int = C.SUBMIT_LATENCY_MS
    cancel_ms: int = C.CANCEL_LATENCY_MS
    ttl_s: float = C.ENTRY_TTL_S
    fee_type: str | None = "quadratic_with_maker_fees"
    mult_milli: int | None = 1000
    # SENSITIVITY ONLY (amendments 8 / 9): also credit a QUOTE-DRIVEN cross, i.e. new displayed sell volume at or below our live bid (or new
    # displayed buy volume at or above our live 85 sell) that no print explains. The primary model credits prints only.
    #   cross_scope: BOTH | ENTRY | TARGET   which of our orders a cross may fill (entry and target credit are measured separately)
    #   cross_queue: EFFECTIVE | STALE       EFFECTIVE (amendment 9): the queue ahead of us is capped by what the post-event book still displays
    #                at our price (an uncrossed book showing a sell at or below our bid proves every displayed bid at or above it is gone, so
    #                nothing is ahead of the incoming sell); STALE: the amendment-8 rule, the never-shrinking PESSIMISTIC queue
    cross_aware: bool = False
    cross_scope: str = "BOTH"
    cross_queue: str = "EFFECTIVE"

    @property
    def variant_label(self) -> str:
        if not self.cross_aware:
            return self.variant
        tag = {"BOTH": "CROSS_AWARE", "ENTRY": "CROSS_ENTRY", "TARGET": "CROSS_TARGET"}[self.cross_scope]
        return f"{self.variant}+{tag}" + ("_STALE_QUEUE" if self.cross_queue == "STALE" else "")

    @property
    def submit_ns(self) -> int:
        return self.submit_ms * C.NS_PER_MS

    @property
    def cancel_ns(self) -> int:
        return self.cancel_ms * C.NS_PER_MS


@dataclass
class Order:
    oid: int
    kind: str
    side: str
    price: int
    qty_h: int
    remaining_h: int
    state: str = PENDING
    t_decide: int = 0
    t_live: int | None = None
    cancel_eff: int | None = None
    cancel_reason: str | None = None
    ahead_h: int = 0
    amend_pending: bool = False


@dataclass
class Fill:
    t: int
    rec: int
    oid: int
    kind: str                   # ENTRY | TARGET | STOP | SETTLE
    price: int
    qty_h: int
    liquidity: str              # MAKER | TAKER | SETTLEMENT
    basis: str                  # TRADE_THROUGH | QUEUE_EXHAUSTED | BOOK_WALK | SETTLEMENT
    cancel_race: bool = False


class FlagSet(set):
    """A set of data-quality / operational flags that remembers WHEN each was first raised (the lifecycle's own clock), so a flag
    can be assigned to the entry side (at or before the first fill / plan end: information available to the fill decision) or the
    position side (after the fill)."""

    def __init__(self, owner: "Lifecycle"):
        super().__init__()
        self.owner = owner
        self.first_t: dict[str, int] = {}
        self.first_ord: dict[str, int] = {}      # event ordinal at which it was raised: breaks ties between events with the SAME timestamp

    def add(self, flag) -> None:
        if flag not in self:
            self.first_t[flag] = self.owner._now
            self.first_ord[flag] = self.owner.cur_ord
        super().add(flag)


def _bs(book: Book | None) -> dict:
    """Queue-relevant book state for the audit log."""
    if book is None:
        return {}
    bb, ba = book.best_bid(), book.best_ask()
    return {"bb": bb[0] if bb else None, "bq": bb[1] if bb else None, "ba": ba[0] if ba else None,
            "aq": ba[1] if ba else None, "d3b": book.depth_bid(3), "d3a": book.depth_ask(3), "trusted": book.trusted}


class Lifecycle:
    def __init__(self, cfg: LCConfig, ticker: str):
        self.cfg = cfg
        self.ticker = ticker
        self._oid = 0
        self.orders: dict[int, Order] = {}
        self.fills: list[Fill] = []
        self.log: list[dict] = []
        self._heap: list[tuple] = []
        self._seq = 0
        self._now = 0
        self.cur_ord = 0                  # ordinal of the event being processed (set by the engine; ties on time are broken by it)
        self.start_ord = 0
        self.first_fill_ord: int | None = None
        self.entry_end_ord: int | None = None
        self.flags: FlagSet = FlagSet(self)
        self.entry_first_live_t: int | None = None
        self.t_trigger: int | None = None
        # entry plan
        self.entry_open = False
        self.entry_price_target = C.ENTRY_E4_LOW
        self.entry_end_reason: str | None = None
        self.entry_end_t: int | None = None
        self.entry_first_submit_t: int | None = None
        self.entry_prices_used: list[int] = []
        self.n_amend = 0
        self.n_reject = 0
        self.entry_filled_h = 0
        self.last_reject_t: int | None = None
        # position
        self.pos_h = 0
        self.target_filled_h = 0
        self.stop_filled_h = 0
        self.settle_filled_h = 0
        self.stop_triggered_t: int | None = None
        self.stop_trigger_state: dict = {}
        self.stop_first_fill_t: int | None = None
        self.stop_pending_h = 0
        self.stop_taken: dict[int, int] = {}
        self.target_pending_since: dict[int, int] = {}
        self.first_fill_t: int | None = None
        self.last_fill_t: int | None = None
        self.target_first_fill_t: int | None = None
        self.target_submit_latency_ns: list[int] = []
        # path after first fill
        self.first_mid_target_t: int | None = None
        self.first_mid_stop_t: int | None = None
        self.min_mid2: int | None = None
        self.max_mid2: int | None = None
        self.mae_touch: dict[int, int] = {}
        self.target_mid_reached_no_fill_t: int | None = None
        self.last_mid2: int | None = None
        # fill-progress times
        self.fill_progress_t: dict[float, int] = {}
        # queue bookkeeping (PRO_RATA / OPTIMISTIC): recent prints at a price, for explaining book decrements
        self._credit: dict[tuple[str, int], list[list[int]]] = {}
        # market end
        self.ended = False
        self.end_t: int | None = None
        self.result: str | None = None
        self.settle_unknown = False
        self.n_trades_seen = 0
        self.n_trades_no_side = 0
        # DIAGNOSTIC quote-cross counters (every config, never change behaviour): displayed new sell volume at or below a live entry
        # bid / new buy volume at or above a live target sell, with the quantity the primary (print-only) model did NOT credit
        self.diag_cross_entry_events = 0
        self.diag_cross_entry_h = 0
        self.diag_cross_target_events = 0
        self.diag_cross_target_h = 0
        self.diag_cross_snapshot_events = 0
        # data-integrity diagnostics (every config, never change behaviour)
        self.diag_replica_crossed_events = 0       # the displayed replica itself shows best bid >= best ask (the cross rule assumes it never does)
        self.diag_stale_queue_events = 0           # a level we queue at emptied while our (never-shrinking, PESSIMISTIC) ahead_h was still > 0
        self._stale_flagged: set[int] = set()
        # post-fill reference path (ANALYSIS only; never read by any decision): the mid at the fill event, the first mid observed
        # REF_DELAY_S after it (the fill-causing print's own price impact is complete by then), mark-outs from it, and the first
        # barrier (>=85 / <=65 mid) observed from the reference on with the mid at which it was observed
        self.fill_mid2: int | None = None
        self.ref_t: int | None = None
        self.ref_mid2: int | None = None
        self.ref_barrier: str | None = None
        self.ref_barrier_mid2: int | None = None
        self.ref_barrier_t: int | None = None
        self.ref_spread_e4: int | None = None      # best ask - best bid displayed at the reference time
        self._post_obs: list[tuple[int, int, int | None]] = []

    # ------------------------------------------------------------------ helpers
    def _log(self, t: int, ev: str, **kw) -> None:
        d = {"t": t, "ev": ev}
        d.update(kw)
        self.log.append(d)

    def _new_order(self, kind: str, side: str, price: int, qty_h: int, t: int) -> Order:
        self._oid += 1
        o = Order(self._oid, kind, side, price, qty_h, qty_h, t_decide=t)
        self.orders[o.oid] = o
        return o

    def _push(self, t: int, prio: int, kind: str, payload) -> None:
        self._seq += 1
        heapq.heappush(self._heap, (t, prio, self._seq, kind, payload))

    def _live_orders(self, kind: str):
        return [o for o in self.orders.values() if o.kind == kind and o.state == LIVE]

    def _open_entry_orders(self):
        return [o for o in self.orders.values() if o.kind == ENTRY and o.state in (PENDING, LIVE)]

    @property
    def stop_active(self) -> bool:
        return self.stop_triggered_t is not None

    # ------------------------------------------------------------------ start
    def start(self, t: int, rec: int, mid2: int | None, book: Book) -> None:
        self._now = t
        self.t_trigger = t
        self.start_ord = self.cur_ord
        self.entry_open = True
        self._log(t, "TRIGGER", mid2=mid2, **_bs(book))
        self.entry_price_target = C.ENTRY_E4_MAX if (mid2 is not None and mid2 >= C.MID2_80) else C.ENTRY_E4_LOW
        self._submit_entry(t)
        self._push(t + int(self.cfg.ttl_s * C.NS_PER_S), P_TTL, "TTL", None)
        if mid2 is not None:
            self.last_mid2 = mid2
            self._check_mid(t, rec, mid2, book)

    def _submit_entry(self, t: int) -> None:
        need = self.cfg.size_h - self.entry_filled_h - sum(o.remaining_h for o in self._open_entry_orders())
        if need <= 0 or not self.entry_open:
            return
        o = self._new_order(ENTRY, BUY, self.entry_price_target, need, t)
        if self.entry_first_submit_t is None:
            self.entry_first_submit_t = t
        self.entry_prices_used.append(o.price)
        self._log(t, "SUBMIT", oid=o.oid, kind=ENTRY, side=BUY, price=o.price, qty_h=o.qty_h)
        self._push(t + self.cfg.submit_ns, P_ACTIVATE, "ACTIVATE", o.oid)

    # ------------------------------------------------------------------ scheduled actions
    def pre_event(self, t: int, book: Book) -> None:
        """Run scheduled actions due at or before ``t`` against the (pre-event) book."""
        self._now = t
        while self._heap and self._heap[0][0] <= t:
            ta, _prio, _s, kind, payload = heapq.heappop(self._heap)
            self._now = ta
            if kind == "ACTIVATE":
                self._activate(ta, payload, book)
            elif kind == "CANCEL":
                self._cancel_effective(ta, payload)
            elif kind == "AMEND":
                self._amend(ta, payload, book)
            elif kind == "TTL":
                if self.entry_open:
                    self._close_entry(ta, "ENTRY_TTL_EXPIRED", book)
            elif kind == "STOP_SELL":
                self._stop_sell(ta, book)

    def _activate(self, t: int, oid: int, book: Book) -> None:
        o = self.orders[oid]
        if o.state != PENDING:
            return
        o.t_live = t
        if o.kind == ENTRY:
            if not self.entry_open:
                o.state, o.cancel_reason = CANCELLED, "ENTRY_CLOSED_BEFORE_LIVE"
                self._log(t, "CANCEL_EFFECTIVE", oid=oid, reason=o.cancel_reason)
                return
            ba = book.best_ask() if book.trusted else None
            if not book.trusted:
                self.flags.add("ENTRY_SEQUENCE_UNCERTAIN")
                o.state = LIVE
                if self.entry_first_live_t is None:
                    self.entry_first_live_t = t
                o.ahead_h = book.bid_qty_at(o.price)
                self._log(t, "ACK", oid=oid, kind=ENTRY, price=o.price, ahead_h=o.ahead_h, uncertain=True, **_bs(book))
                return
            if ba is not None and ba[0] <= o.price:
                o.state = REJECTED
                self.n_reject += 1
                self.last_reject_t = t
                self.flags.add("POST_ONLY_REJECT")
                self._log(t, "REJECT", oid=oid, kind=ENTRY, price=o.price, reason="POST_ONLY_WOULD_CROSS", **_bs(book))
                return
            o.state = LIVE
            o.ahead_h = book.bid_qty_at(o.price)
            if self.entry_first_live_t is None:
                self.entry_first_live_t = t
            self._log(t, "ACK", oid=oid, kind=ENTRY, price=o.price, qty_h=o.remaining_h, ahead_h=o.ahead_h, **_bs(book))
        elif o.kind == TARGET:
            if self.stop_active:
                o.state, o.cancel_reason = CANCELLED, "STOP_ACTIVE"
                return
            bids, left = book.walk_bids(o.remaining_h, floor_e4=C.TARGET_E4) if book.trusted else ([], o.remaining_h)
            if bids:
                for price, q in bids:                                  # marketable at activation: taker exit
                    self._record_fill(Fill(t, -1, oid, TARGET, price, q, F.TAKER, "BOOK_WALK"), o)
                self._log(t, "TARGET_MARKETABLE", oid=oid, filled_h=o.qty_h - left, **_bs(book))
            if o.remaining_h > 0:
                o.state = LIVE
                o.ahead_h = book.ask_qty_at(o.price)
                self._log(t, "ACK", oid=oid, kind=TARGET, price=o.price, qty_h=o.remaining_h, ahead_h=o.ahead_h, **_bs(book))
                if not book.trusted:
                    self.flags.add("TARGET_SEQUENCE_UNCERTAIN")

    def _request_cancel(self, t: int, o: Order, reason: str) -> None:
        if o.state not in (PENDING, LIVE) or o.cancel_eff is not None:
            return
        o.cancel_eff = t + self.cfg.cancel_ns
        o.cancel_reason = reason
        self._log(t, "CANCEL_REQUEST", oid=o.oid, kind=o.kind, reason=reason)
        self._push(o.cancel_eff, P_CANCEL, "CANCEL", o.oid)

    def _cancel_effective(self, t: int, oid: int) -> None:
        o = self.orders[oid]
        if o.state in (PENDING, LIVE):
            o.state = CANCELLED
            self._log(t, "CANCEL_EFFECTIVE", oid=oid, kind=o.kind, reason=o.cancel_reason, remaining_h=o.remaining_h)

    def _amend(self, t: int, oid: int, book: Book) -> None:
        o = self.orders.get(oid)
        if o is None or o.state not in (PENDING, LIVE) or not self.entry_open:
            return
        new_price = self.entry_price_target
        o.amend_pending = False
        if o.price >= new_price:
            return
        if o.state == PENDING:
            o.price = new_price
            self.n_amend += 1
            self.entry_prices_used.append(new_price)
            self._log(t, "AMEND", oid=oid, new_price=new_price, pending=True)
            return
        if not book.trusted:
            self.flags.add("ENTRY_SEQUENCE_UNCERTAIN")
            self._log(t, "AMEND_DEFERRED_UNTRUSTED_BOOK", oid=oid)
            return
        ba = book.best_ask()
        if ba is not None and ba[0] <= new_price:
            self.n_reject += 1
            self.last_reject_t = t
            self.flags.add("POST_ONLY_REJECT")
            self._log(t, "AMEND_REJECT", oid=oid, new_price=new_price, reason="POST_ONLY_WOULD_CROSS", **_bs(book))
            return
        old_remaining = o.remaining_h
        o.state, o.cancel_reason = CANCELLED, "AMENDED"
        self.n_amend += 1
        self._log(t, "AMEND", oid=oid, new_price=new_price, remaining_h=old_remaining)
        if old_remaining > 0:
            n = self._new_order(ENTRY, BUY, new_price, old_remaining, t)
            n.state, n.t_live = LIVE, t
            n.ahead_h = book.bid_qty_at(new_price)             # replaced order joins the BACK of the new level
            self.entry_prices_used.append(new_price)
            self._log(t, "ACK", oid=n.oid, kind=ENTRY, price=new_price, qty_h=n.remaining_h, ahead_h=n.ahead_h,
                      replaced=oid, **_bs(book))

    # ------------------------------------------------------------------ entry plan control
    def _close_entry(self, t: int, reason: str, book: Book | None) -> None:
        if not self.entry_open:
            return
        self.entry_open = False
        self.entry_end_reason = reason
        self.entry_end_t = t
        self.entry_end_ord = self.cur_ord
        self._log(t, "ENTRY_CLOSED", reason=reason, filled_h=self.entry_filled_h, **_bs(book))
        for o in self._open_entry_orders():
            self._request_cancel(t, o, reason)

    def _climb(self, t: int) -> None:
        if self.entry_price_target >= C.ENTRY_E4_MAX:
            return
        self.entry_price_target = C.ENTRY_E4_MAX
        self._log(t, "CLIMB_TO_80")
        for o in self._open_entry_orders():
            if o.price < C.ENTRY_E4_MAX and not o.amend_pending and o.cancel_eff is None:
                o.amend_pending = True
                self._push(t + self.cfg.cancel_ns, P_AMEND, "AMEND", o.oid)

    # ------------------------------------------------------------------ market events
    def on_book(self, t: int, rec: int, book: Book, ev) -> None:
        """Post-event hook for a SnapshotEv / DeltaEv / FaultEv on the signal ticker."""
        self._now = t
        if self.ended:
            return
        kind = type(ev).__name__
        if kind == "FaultEv":
            for o in self.orders.values():
                if o.state == LIVE:
                    if o.kind == ENTRY:
                        self.flags.add("ENTRY_SEQUENCE_UNCERTAIN")
                    elif o.kind == TARGET:
                        self.flags.add("TARGET_SEQUENCE_UNCERTAIN")
            if self.stop_active and (self.stop_pending_h > 0 or self.pos_h > 0):
                self.flags.add("STOP_SEQUENCE_UNCERTAIN")
            self._log(t, "BOOK_FAULT", reason=getattr(ev, "reason", ""))
            self.last_mid2 = None
            return
        if kind == "SnapshotEv":
            # the queue is unknown after a resync: everything displayed at our price is conservatively ahead of us
            for o in self.orders.values():
                if o.state == LIVE:
                    o.ahead_h = book.bid_qty_at(o.price) if o.side == BUY else book.ask_qty_at(o.price)
            self._log(t, "BOOK_RESYNC")
            self._diag_cross_state(book)
        elif kind == "DeltaEv":
            self._queue_on_delta(t, ev, book)
            self._cross_on_delta(t, rec, ev, book)
        self._diag_book_integrity(book)
        mid2 = book.mid2()
        self.last_mid2 = mid2
        if mid2 is not None:
            self._check_mid(t, rec, mid2, book)
        self._retry_if_needed(t, book)

    def _queue_on_delta(self, t: int, ev, book: Book) -> None:
        if self.cfg.variant == "PESSIMISTIC" or ev.delta_h == 0:
            return
        for o in self.orders.values():
            if o.state != LIVE:
                continue
            if o.side == BUY and ev.side == "yes" and ev.price == o.price:
                post = book.yes.q.get(o.price, 0)
            elif o.side == SELL and ev.side == "no" and ev.price == ONE - o.price:
                post = book.no.q.get(ev.price, 0)
            else:
                continue
            if post == 0:
                o.ahead_h = 0
                continue
            if ev.delta_h < 0:
                key = (BUY if o.side == BUY else SELL, o.price)
                explained = self._take_credit(key, t, -ev.delta_h)
                unexplained = -ev.delta_h - explained
                if self.cfg.variant == "OPTIMISTIC":
                    # every cancel not explained by a print is assumed to have been AHEAD of us
                    o.ahead_h = min(max(0, o.ahead_h - unexplained), post)
                elif self.cfg.variant == "PRO_RATA" and unexplained > 0:
                    pre = post - ev.delta_h
                    if pre > 0:
                        o.ahead_h = max(0, o.ahead_h - int(unexplained * min(o.ahead_h, pre) / pre))

    def _diag_cross_state(self, book: Book) -> None:
        """After a resync the displayed book may already sit through one of our live prices. That is a STATE, not a flow: the quantity
        that traded is unknowable, so it is only counted (never credited, in any config)."""
        if not book.trusted:
            return
        ba, bb = book.best_ask(), book.best_bid()
        for o in self.orders.values():
            if o.state != LIVE:
                continue
            if o.kind == ENTRY and ba is not None and ba[0] <= o.price:
                self.diag_cross_snapshot_events += 1
            elif o.kind == TARGET and bb is not None and bb[0] >= o.price:
                self.diag_cross_snapshot_events += 1

    def _cross_ahead_h(self, o: Order, book: Book) -> int:
        """Queue ahead of an INCOMING cross against order ``o``. STALE = the PESSIMISTIC never-shrinking queue. EFFECTIVE = that queue capped by what
        the post-event book still displays at our price: an uncrossed book that shows a sell at or below our bid has no displayed bid at or above
        it, so nothing is ahead of the incoming sell (bids that left by a cancel or by a print are gone; a print is credited by ``on_trade``)."""
        if self.cfg.cross_queue == "STALE":
            return o.ahead_h
        shown = book.bid_qty_at(o.price) if o.kind == ENTRY else book.ask_qty_at(o.price)
        return min(o.ahead_h, shown)

    def _cross_on_delta(self, t: int, rec: int, ev, book: Book) -> None:
        """A QUOTE-DRIVEN cross. A newly displayed sell at or below our live bid could not have rested next to our bid: in the counterfactual book it
        would have traded against us first, at OUR price. Credited quantity = min(remaining, new displayed volume not already needed by the queue ahead
        of us). Counted for every config; credited only when ``cfg.cross_aware`` and the scope allows that order."""
        if ev.delta_h <= 0 or not book.trusted:
            return
        if ev.side == "no":                                   # new SELL volume at YES price ONE - ev.price
            px = ONE - ev.price
            orders = sorted((o for o in self.orders.values() if o.kind == ENTRY and o.state == LIVE and px <= o.price),
                            key=lambda o: o.oid)
            kind = "entry"
        elif ev.side == "yes":                                # new BUY volume at YES price ev.price
            px = ev.price
            orders = sorted((o for o in self.orders.values() if o.kind == TARGET and o.state == LIVE and px >= o.price),
                            key=lambda o: o.oid)
            kind = "target"
        else:
            return
        credit = self.cfg.cross_aware and self.cfg.cross_scope in ("BOTH", kind.upper())
        avail = ev.delta_h
        for o in orders:
            ahead = self._cross_ahead_h(o, book)
            take = min(ahead, avail)
            avail -= take
            q = min(o.remaining_h, avail)
            if kind == "entry":
                self.diag_cross_entry_events += 1
                self.diag_cross_entry_h += ev.delta_h
            else:
                self.diag_cross_target_events += 1
                self.diag_cross_target_h += ev.delta_h
            if credit:
                o.ahead_h = ahead - take
                if q > 0:
                    self._fill_order(o, q, t, rec, "QUOTE_CROSS", book)
                    avail -= q

    def _diag_book_integrity(self, book: Book) -> None:
        """Every config, behaviour unchanged. (a) the displayed replica is crossed (best bid >= best ask): the effective-queue cross rule assumes it
        never is. (b) a level we queue at has emptied while our PESSIMISTIC ahead_h is still positive (the frozen model keeps waiting for it)."""
        if not book.trusted:
            return
        bb, ba = book.best_bid(), book.best_ask()
        if bb is not None and ba is not None and bb[0] >= ba[0]:
            self.diag_replica_crossed_events += 1
        for o in self.orders.values():
            if o.state != LIVE or o.kind != ENTRY:
                continue
            shown = book.bid_qty_at(o.price)
            if shown == 0 and o.ahead_h > 0:
                if o.oid not in self._stale_flagged:
                    self._stale_flagged.add(o.oid)
                    self.diag_stale_queue_events += 1
            elif shown > 0:
                self._stale_flagged.discard(o.oid)

    def _add_credit(self, key, t: int, qty_h: int) -> None:
        if self.cfg.variant == "PESSIMISTIC":
            return
        self._credit.setdefault(key, []).append([t, qty_h])

    def _take_credit(self, key, t: int, want_h: int) -> int:
        lst = self._credit.get(key)
        if not lst:
            return 0
        horizon = t - int(C.TRADE_CREDIT_WINDOW_S * C.NS_PER_S)
        got = 0
        keep = []
        for ts, q in lst:
            if ts < horizon:
                continue
            use = min(q, want_h - got)
            got += use
            if q - use > 0:
                keep.append([ts, q - use])
        self._credit[key] = keep
        return got

    def on_trade(self, t: int, rec: int, ev, book: Book) -> None:
        """Print on the signal ticker: may fill resting entry / target orders. Never fills an order placed AFTER the
        print (orders become live at ``t_live``; events at an earlier time were already processed)."""
        self._now = t
        if self.ended:
            return
        self.n_trades_seen += 1
        if ev.taker_side not in ("yes", "no"):
            self.n_trades_no_side += 1
            self.flags.add("TRADE_SIDE_MISSING")
            return
        if not book.trusted:
            self.flags.add("TRADE_ON_UNTRUSTED_BOOK_NOT_CREDITED")
            return
        y, c = ev.yes_price, ev.count_h
        if ev.taker_side == "no":                         # taker SOLD YES into resting YES bids
            self._add_credit((BUY, y), t, c)
            orders = sorted((o for o in self.orders.values() if o.kind == ENTRY and o.state == LIVE and y <= o.price),
                            key=lambda o: o.oid)
            by_price: dict[int, list[Order]] = {}
            for o in orders:
                by_price.setdefault(o.price, []).append(o)
            for p, group in sorted(by_price.items(), reverse=True):
                if y < p:                                  # the print went THROUGH our price: the whole level was hit
                    for o in group:
                        self._fill_order(o, o.remaining_h, t, rec, "TRADE_THROUGH", book)
                else:                                      # y == p : FIFO at our price
                    ahead_total = group[0].ahead_h
                    avail = c
                    for o in group:
                        take = min(o.ahead_h, avail)
                        o.ahead_h -= take
                        spill = avail - take if o.ahead_h == 0 else 0
                        if spill > 0 and o.remaining_h > 0:
                            q = min(o.remaining_h, spill)
                            self._fill_order(o, q, t, rec, "QUEUE_EXHAUSTED", book)
                            avail = spill - q
                        else:
                            avail = 0
        else:                                              # taker BOUGHT YES into resting asks
            self._add_credit((SELL, y), t, c)
            orders = sorted((o for o in self.orders.values() if o.kind == TARGET and o.state == LIVE and y >= o.price),
                            key=lambda o: o.oid)
            if not orders:
                return
            if y > orders[0].price:
                for o in orders:
                    self._fill_order(o, o.remaining_h, t, rec, "TRADE_THROUGH", book)
            else:
                avail = c
                for o in orders:
                    take = min(o.ahead_h, avail)
                    o.ahead_h -= take
                    spill = avail - take if o.ahead_h == 0 else 0
                    if spill > 0 and o.remaining_h > 0:
                        q = min(o.remaining_h, spill)
                        self._fill_order(o, q, t, rec, "QUEUE_EXHAUSTED", book)
                        avail = spill - q
                    else:
                        avail = 0
        mid2 = book.mid2()
        if mid2 is not None:
            self._check_mid(t, rec, mid2, book)

    # ------------------------------------------------------------------ fills & accounting
    def _fill_order(self, o: Order, qty_h: int, t: int, rec: int, basis: str, book: Book) -> None:
        if qty_h <= 0:
            return
        race = o.cancel_eff is not None
        f = Fill(t, rec, o.oid, o.kind, o.price, qty_h, F.MAKER, basis, cancel_race=race)
        first_entry = o.kind == ENTRY and self.first_fill_t is None
        self._record_fill(f, o)
        if first_entry:
            self.fill_mid2 = book.mid2()
        if race:
            self.flags.add("CANCEL_RACE_FILL")
        if o.kind == ENTRY:
            self._log(t, "FILL", oid=o.oid, kind=ENTRY, price=o.price, qty_h=qty_h, basis=basis, cancel_race=race,
                      cum_h=self.entry_filled_h, **_bs(book))
            if not self.stop_active:
                self._spawn_target(t, qty_h)
            else:
                self._push(t + self.cfg.submit_ns, P_STOP, "STOP_SELL", None)
        else:
            self._log(t, "FILL", oid=o.oid, kind=o.kind, price=o.price, qty_h=qty_h, basis=basis, **_bs(book))

    def _record_fill(self, f: Fill, o: Order) -> None:
        self.fills.append(f)
        o.remaining_h -= f.qty_h
        if o.remaining_h <= 0:
            o.remaining_h = 0
            o.state = FILLED
        if f.kind == ENTRY:
            self.entry_filled_h += f.qty_h
            self.pos_h += f.qty_h
            if self.entry_filled_h >= self.cfg.size_h and self.entry_open:
                self.entry_open = False
                self.entry_end_reason = "FILLED_COMPLETELY"
                self.entry_end_t = f.t
                self.entry_end_ord = self.cur_ord
            if self.first_fill_t is None:
                self.first_fill_t = f.t
                self.first_fill_ord = self.cur_ord
            self.last_fill_t = f.t
            for frac in C.FILL_FRACTIONS:
                if frac not in self.fill_progress_t and self.entry_filled_h >= frac * self.cfg.size_h - 1e-9:
                    self.fill_progress_t[frac] = f.t
        elif f.kind == TARGET:
            self.target_filled_h += f.qty_h
            self.pos_h -= f.qty_h
            if self.target_first_fill_t is None:
                self.target_first_fill_t = f.t
        elif f.kind == STOP:
            self.stop_filled_h += f.qty_h
            self.pos_h -= f.qty_h
            self.stop_pending_h = max(0, self.stop_pending_h - f.qty_h)
            if self.stop_first_fill_t is None:
                self.stop_first_fill_t = f.t
        elif f.kind == "SETTLE":
            self.settle_filled_h += f.qty_h
            self.pos_h -= f.qty_h

    def _spawn_target(self, t: int, qty_h: int) -> None:
        o = self._new_order(TARGET, SELL, C.TARGET_E4, qty_h, t)
        self._log(t, "TARGET_SUBMIT", oid=o.oid, price=o.price, qty_h=qty_h)
        self.target_submit_latency_ns.append(self.cfg.submit_ns)
        self._push(t + self.cfg.submit_ns, P_ACTIVATE, "ACTIVATE", o.oid)

    # ------------------------------------------------------------------ midpoint-driven decisions
    def _track_post_fill(self, t: int, mid2: int, spread_e4: int | None = None) -> None:
        """Analysis only: the post-fill reference mid, mark-out observations and the first barrier seen from the reference on.

        The reference is the mid DISPLAYED at fill + REF_DELAY_S, i.e. the last observation at or before that time. (Taking the first
        observation after it lands on the first delta of an update cluster, a half-updated book, and measured a +0.4c upward bias in a
        simulated driftless world.)"""
        if t <= self.first_fill_t + int(MARKOUT_HORIZONS_S[-1] * C.NS_PER_S):
            self._post_obs.append((t, mid2, spread_e4))
        ref_time = self.first_fill_t + int(REF_DELAY_S * C.NS_PER_S)
        if self.ref_t is None and t > ref_time and len(self._post_obs) >= 2:
            # the first observation strictly after the reference time: the reference is the observation before it (carried forward)
            prev = [o for o in self._post_obs if o[0] <= ref_time]
            if prev:
                self.ref_t, self.ref_mid2, self.ref_spread_e4 = ref_time, prev[-1][1], prev[-1][2]
                self._barrier_check(ref_time, self.ref_mid2)
        if self.ref_t is not None and self.ref_barrier is None:
            self._barrier_check(t, mid2)

    def _barrier_check(self, t: int, mid2: int) -> None:
        if self.ref_barrier is not None:
            return
        if mid2 >= C.MID2_TARGET:
            self.ref_barrier, self.ref_barrier_mid2, self.ref_barrier_t = "85", mid2, t
        elif mid2 <= C.MID2_STOP:
            self.ref_barrier, self.ref_barrier_mid2, self.ref_barrier_t = "65", mid2, t

    def mid2_at(self, horizon_s: float) -> int | None:
        """Mid at the last observation at or before ``first_fill + horizon``; None when no fill or the clock never got that far."""
        if self.first_fill_t is None:
            return None
        tt = self.first_fill_t + int(horizon_s * C.NS_PER_S)
        if self._now < tt:
            return None
        last = None
        for t, m, _spr in self._post_obs:
            if t > tt:
                break
            last = m
        return last

    def _check_mid(self, t: int, rec: int, mid2: int, book: Book) -> None:
        self.last_mid2 = mid2
        if self.first_fill_t is not None:
            bb_, ba_ = book.best_bid(), book.best_ask()
            self._track_post_fill(t, mid2, (ba_[0] - bb_[0]) if (bb_ and ba_) else None)
        if self.first_fill_t is not None and self.pos_h > 0:
            if self.min_mid2 is None or mid2 < self.min_mid2:
                self.min_mid2 = mid2
            if self.max_mid2 is None or mid2 > self.max_mid2:
                self.max_mid2 = mid2
            for lvl in C.MAE_LEVELS_C:
                if lvl not in self.mae_touch and mid2 <= 2 * C.c2e4(lvl) and self.target_first_fill_t is None:
                    self.mae_touch[lvl] = t
            if self.first_mid_target_t is None and mid2 >= C.MID2_TARGET:
                self.first_mid_target_t = t
                if self.target_first_fill_t is None and self.stop_triggered_t is None:
                    self.target_mid_reached_no_fill_t = t
            if self.first_mid_stop_t is None and mid2 <= C.MID2_STOP:
                self.first_mid_stop_t = t
        if self.entry_open:
            if mid2 >= C.MID2_TARGET:
                self._close_entry(t, "TARGET_REACHED_BEFORE_ENTRY_FILL" if self.entry_filled_h == 0
                                  else "TARGET_REACHED_AFTER_PARTIAL_FILL", book)
            elif mid2 <= C.MID2_STOP:
                self._close_entry(t, "STOP_REACHED_BEFORE_ENTRY_FILL" if self.entry_filled_h == 0
                                  else "STOP_REACHED_AFTER_PARTIAL_FILL", book)
            elif mid2 >= C.MID2_80:
                self._climb(t)
        if self.pos_h > 0 and not self.stop_active and mid2 <= C.MID2_STOP:
            self._trigger_stop(t, book)

    def _heap_has(self, kind: str) -> bool:
        return any(h[3] == kind for h in self._heap)

    def _trigger_stop(self, t: int, book: Book) -> None:
        self.stop_triggered_t = t
        self.stop_trigger_state = _bs(book)
        self._log(t, "STOP_TRIGGER", pos_h=self.pos_h, **_bs(book))
        had = False
        for o in self.orders.values():
            if o.kind in (TARGET, ENTRY) and o.state in (PENDING, LIVE):
                self._request_cancel(t, o, "STOP_TRIGGERED")
                had = True
        self.entry_open = False
        if self.entry_end_reason is None:
            self.entry_end_reason = "STOP_REACHED_AFTER_PARTIAL_FILL"
            self.entry_end_t = t
            self.entry_end_ord = self.cur_ord
        delay = (self.cfg.cancel_ns if had else 0) + self.cfg.submit_ns
        self._push(t + delay, P_STOP, "STOP_SELL", None)

    def _stop_sell(self, t: int, book: Book) -> None:
        """Taker liquidation of the open position through the displayed bid book (no price floor)."""
        qty = self.pos_h
        if qty <= 0 or self.ended:
            return
        if not book.trusted:
            self.flags.add("STOP_SEQUENCE_UNCERTAIN")
            self._log(t, "STOP_SELL_DEFERRED_UNTRUSTED_BOOK")
            self._push(t + int(C.RETRY_MIN_S * C.NS_PER_S), P_RETRY, "STOP_SELL", None)
            return
        walk, left = book.walk_bids(qty, taken=self.stop_taken)
        so = self._new_order(STOP, SELL, 0, qty, t)
        so.state = LIVE
        so.t_live = t
        self.stop_pending_h = qty
        for price, q in walk:
            self._record_fill(Fill(t, -1, so.oid, STOP, price, q, F.TAKER, "BOOK_WALK"), so)
            self.stop_taken[price] = self.stop_taken.get(price, 0) + q
        self._log(t, "STOP_SELL", qty_h=qty, filled_h=qty - left, levels=walk, left_h=left, **_bs(book))
        so.state = FILLED if left == 0 else CANCELLED
        so.cancel_reason = None if left == 0 else "IOC_REMAINDER"
        if left > 0:
            self.flags.add("STOP_PARTIAL_DEPTH")
            self.stop_pending_h = 0

    def _retry_if_needed(self, t: int, book: Book) -> None:
        # entry re-submit after a post-only rejection
        if self.entry_open and book.trusted and not self._open_entry_orders():
            need = self.cfg.size_h - self.entry_filled_h
            ba = book.best_ask()
            ok_time = self.last_reject_t is None or (t - self.last_reject_t) >= int(C.RETRY_MIN_S * C.NS_PER_S)
            if need > 0 and ok_time and ba is not None and ba[0] > self.entry_price_target:
                self._submit_entry(t)
        # stop remainder: retry on every book change until the timeout
        if (self.stop_active and self.pos_h > 0 and not self._heap_has("STOP_SELL")
                and self.stop_triggered_t is not None
                and (t - self.stop_triggered_t) <= int(C.STOP_RETRY_TIMEOUT_S * C.NS_PER_S) and book.trusted
                and book.best_bid() is not None):
            self._push(t + self.cfg.submit_ns, P_STOP, "STOP_SELL", None)

    # ------------------------------------------------------------------ market end
    def on_status(self, t: int, status: str | None, result: str | None, event_type: str | None = None) -> None:
        """Kalshi ``market_lifecycle_v2``: ``event_type`` (``determined`` / ``settled`` end a market; ``deactivated`` is a pause,
        not an end) with an optional ``status`` and ``result``."""
        s = (status or "").lower()
        et = (event_type or "").lower()
        self._now = t
        if s in ("closed", "settled", "determined", "finalized") or et in ("determined", "settled") \
                or (result or "") in ("yes", "no"):
            self.on_market_end(t, result)

    def on_market_end(self, t: int, result: str | None, book: Book | None = None) -> None:
        self._now = t
        if self.ended:
            if result in ("yes", "no") and self.result is None:
                self._settle(t, result)
            return
        self.ended = True
        self.end_t = t
        for o in self.orders.values():
            if o.state in (PENDING, LIVE):
                o.state = CANCELLED
                o.cancel_reason = o.cancel_reason or "MARKET_CLOSED"
        if self.entry_open:
            self.entry_open = False
            self.entry_end_reason = self.entry_end_reason or "MARKET_CLOSED_BEFORE_FILL"
            self.entry_end_t = t
            self.entry_end_ord = self.cur_ord
        self._heap.clear()
        self._log(t, "MARKET_END", result=result, pos_h=self.pos_h)
        if result in ("yes", "no"):
            self._settle(t, result)
        elif self.pos_h > 0:
            self.settle_unknown = True
            self.flags.add("SETTLEMENT_UNKNOWN")

    def _settle(self, t: int, result: str) -> None:
        self.result = result
        self.settle_unknown = False
        self.flags.discard("SETTLEMENT_UNKNOWN")
        if self.pos_h > 0:
            q = self.pos_h
            price = ONE if result == "yes" else 0
            so = self._new_order(STOP, SELL, price, q, t)
            so.state = LIVE
            self._record_fill(Fill(t, -1, so.oid, "SETTLE", price, q, "SETTLEMENT", "SETTLEMENT"), so)
            self._log(t, "SETTLE", qty_h=q, price=price, result=result)
            self.flags.add("CLOSED_WITH_OPEN_POSITION")

    def flush_end(self, t: int, result: str | None = None) -> None:
        """End of recorded data for the match."""
        self.on_market_end(t, result)

    # ------------------------------------------------------------------ results
    @property
    def entry_outcome(self) -> str:
        if self.entry_filled_h <= 0:
            return NO_FILL
        return FULL_FILL if self.entry_filled_h >= self.cfg.size_h else PARTIAL_FILL

    def entry_vwap(self) -> float | None:
        q = sum(f.qty_h for f in self.fills if f.kind == ENTRY)
        if not q:
            return None
        return sum(f.qty_h * f.price for f in self.fills if f.kind == ENTRY) / q

    def pnl(self) -> dict:
        """Contract-level economics. All arithmetic in integer micro-dollars (qty_h * price_e4)."""
        ent = [f for f in self.fills if f.kind == ENTRY]
        ext = [f for f in self.fills if f.kind in (TARGET, STOP, "SETTLE")]
        q_in = sum(f.qty_h for f in ent)
        out = {"entry_qty_h": q_in, "exit_qty_h": sum(f.qty_h for f in ext), "open_qty_h": self.pos_h}
        if q_in == 0:
            return {**out, "gross_micro": 0, "fee_micro": 0, "net_micro": 0, "entry_cost_micro": 0,
                    "fee_unverified": False, "resolved": True}
        cost = sum(f.qty_h * f.price for f in ent)
        proceeds = sum(f.qty_h * f.price for f in ext)
        try:
            fee = sum(F.fee_micro(f.liquidity, f.qty_h, f.price, self.cfg.fee_type, self.cfg.mult_milli)
                      for f in ent + ext if f.liquidity in (F.MAKER, F.TAKER))
            unverified = False
        except F.FeeUnverified:
            fee, unverified = 0, True
        resolved = self.pos_h == 0
        gross = proceeds - cost if resolved else None
        return {**out, "entry_cost_micro": cost, "proceeds_micro": proceeds, "gross_micro": gross,
                "fee_micro": fee, "net_micro": (gross - fee) if (resolved and not unverified) else None,
                "fee_unverified": unverified, "resolved": resolved}


# ---------------------------------------------------------------------- trade-level classification
INVALID_ENTRY_END = ("TARGET_REACHED_BEFORE_ENTRY_FILL", "STOP_REACHED_BEFORE_ENTRY_FILL")


def _first_fill_after_close(lc: "Lifecycle") -> bool:
    """True when the plan was abandoned (target / stop reached before ANY fill) and a fill still arrived inside
    the cancel window. Such fills are real (hypothetical) positions but violate the frozen no-trade rule, so they
    are excluded from the strategy sample and reported on their own (``CANCEL_RACE_NO_TRADE_FILL``)."""
    return lc.entry_filled_h > 0 and lc.entry_end_reason in INVALID_ENTRY_END


def strategy_trade(lc: "Lifecycle") -> bool:
    return lc.entry_filled_h > 0 and not _first_fill_after_close(lc)


def barrier_outcome(lc: "Lifecycle") -> str:
    """Trade-level barrier outcome (one label per filled position; NO_TRADE if nothing filled)."""
    if lc.entry_filled_h <= 0:
        return "NO_TRADE"
    if _first_fill_after_close(lc):
        return "CANCEL_RACE_NO_TRADE_FILL"
    if lc.pos_h > 0 and not lc.ended:
        return "OPEN_UNRESOLVED"
    if lc.pos_h > 0 and lc.settle_unknown:
        return "SETTLEMENT_UNKNOWN"
    t, s, st = lc.target_filled_h, lc.stop_filled_h, lc.settle_filled_h
    if t > 0 and s == 0 and st == 0:
        return "TARGET_ALL"
    if t > 0 and s > 0:
        return "PARTIAL_TARGET_THEN_STOP"
    if t > 0 and st > 0:
        return "PARTIAL_TARGET_THEN_SETTLED"
    if t == 0 and s > 0 and st == 0:
        return "TARGET_MID_REACHED_NO_FILL_THEN_STOP" if lc.first_mid_target_t is not None else "STOP_ALL"
    if t == 0 and s > 0 and st > 0:
        return "STOP_THEN_SETTLED"
    if st > 0 and t == 0 and s == 0:
        return "SETTLED_WIN" if lc.result == "yes" else "SETTLED_LOSS"
    return "UNRESOLVED"


def exec_first_barrier(lc: "Lifecycle") -> str:
    """Which came first for the filled position: a resting-85 fill (TARGET) or the 65 stop trigger (STOP)."""
    if lc.entry_filled_h <= 0:
        return "NONE"
    ts, tt = lc.stop_triggered_t, lc.target_first_fill_t
    if tt is not None and (ts is None or tt <= ts):
        return "TARGET"
    if ts is not None:
        return "STOP"
    return "NONE"


def contract_attribution(lc: "Lifecycle") -> dict:
    """Net cents per contract split by HOW each contract exited, with fees (entry fee pro rata, exit fee per exit fill). Includes
    contracts of partial-target-then-stop trades, so a breakeven built from it counts partial fills and slippage exactly."""
    ent = [f for f in lc.fills if f.kind == ENTRY]
    q_in = sum(f.qty_h for f in ent)
    out = {"entry_qty_h": q_in, "target_qty_h": 0, "stop_qty_h": 0, "settle_qty_h": 0, "net_target_micro": 0,
           "net_stop_micro": 0, "net_settle_micro": 0, "ok": True}
    if q_in <= 0:
        return out
    try:
        entry_fee = sum(F.fee_micro(f.liquidity, f.qty_h, f.price, lc.cfg.fee_type, lc.cfg.mult_milli) for f in ent)
    except F.FeeUnverified:
        out["ok"] = False
        return out
    vwap = sum(f.qty_h * f.price for f in ent) / q_in
    for f in lc.fills:
        if f.kind == ENTRY:
            continue
        gross = f.qty_h * (f.price - vwap)                      # micro-dollars (qty_h * price_e4 units)
        fee_in = entry_fee * f.qty_h / q_in
        try:
            fee_out = F.fee_micro(f.liquidity, f.qty_h, f.price, lc.cfg.fee_type, lc.cfg.mult_milli) if f.liquidity in (F.MAKER, F.TAKER) else 0
        except F.FeeUnverified:
            out["ok"] = False
            return out
        net = gross - fee_in - fee_out
        key = {"TARGET": "target", "STOP": "stop", "SETTLE": "settle"}[f.kind]
        out[f"{key}_qty_h"] += f.qty_h
        out[f"net_{key}_micro"] += net
    return out
