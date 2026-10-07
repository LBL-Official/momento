"""Per-match driver: in-play gate -> canonical FIRST80 signal -> shadow lifecycles -> ledger rows.

One ``MatchEngine`` consumes the chronological events of ONE match (two YES tickers) and produces:

* ``match_row``      one row for every match seen (disposition + data-quality accounting, including no-signal matches);
* ``signal_row``     one row per canonical FIRST80 candidate (every candidate, including no-fills and ineligible ones);
* ``capacity_rows``  one row per (signal, shadow configuration): sizes x queue variants x latency sensitivity;
* ``trade_row``      the primary shadow lifecycle's position (only for strategy trades).

Canonical FIRST80 (frozen, PREREGISTRATION section 4)
-----------------------------------------------------
* a candidate is the FIRST time either player's YES midpoint rises from below 79 to >= 79; the match then has no
  other candidate (a recross, the opponent's later touch, another set or game never creates one);
* the market must be observed from before the match starts (live-feed phase PRE at the first observation) and its
  first decidable midpoint must be below 79 for BOTH tickers (``STARTED_IN_REGION`` otherwise: no signal, no search
  for a later touch);
* a pre-match crossing of 79 is ``PREMATCH_IN_REGION``: no signal;
* the crossing must be INPLAY_CONFIRMED by the live feed (``phase.classify_time``); other classes consume the match's
  canonical candidate and make it ineligible (a candidate that cannot be placed in play is not searched around);
* a crossing across a book sequence gap is ``CROSSING_ACROSS_DATA_GAP`` (ineligible).

Nothing in this module reads the outcome before it decides: lifecycle decisions use only events at or before ``t``.
"""
from __future__ import annotations

import json
from collections import deque
from dataclasses import dataclass, field

from . import candles as CD
from . import fillability as FA
from . import classify as CL
from . import config as C
from . import fees as F
from . import lifecycle as L
from . import phase as PH
from . import pathtrack as PT
from .book import Book
from .events import (BookCheckEv, DeltaEv, EndEv, FaultEv, FeedGapEv, PollEv, QualityEv, SnapshotEv, StatusEv, TradeEv)
from .micro import MicroRecorder, depth_imbalance
from .aggregate import EXCLUSION_FLAGS
from .spec import MatchSpec

NS = C.NS_PER_S

# eligibility labels of a candidate
ELIGIBLE = "ELIGIBLE"
PENDING_PHASE = "PENDING_PHASE"
PREMATCH_TOUCH = "PREMATCH_TOUCH"
CROSSING_ACROSS_DATA_GAP = "CROSSING_ACROSS_DATA_GAP"

QUALITY_FLAG_MAP = {
    "SEQ_GAP": "BAD_SEQUENCE_NUMBER", "SEQ_REORDER": "BAD_SEQUENCE_NUMBER", "REC_IDX_HOLE": "BAD_SEQUENCE_NUMBER",
    "DUPLICATE_FRAME": "DUPLICATE_EVENT", "WS_DISCONNECT": "TRADE_FEED_GAP", "DROPPED_BACKPRESSURE": "TRADE_FEED_GAP",
    "PROCESS_RESTART": "TRADE_FEED_GAP", "CLOCK_STEP": "CLOCK/TIMESTAMP_GAP", "HOST_SLEEP_GAP": "CLOCK/TIMESTAMP_GAP",
    "STALE_FEED": "STALE_BOOK", "BOOK_CORRUPTION": "ORDERBOOK_GAP", "NEGATIVE_QTY": "ORDERBOOK_GAP",
    "BOOK_RECONCILE_MISMATCH": "BOOK_RECONCILE_MISMATCH",
    "DELTA_BEFORE_SNAPSHOT": "ORDERBOOK_GAP", "SNAPSHOT_MISMATCH": "ORDERBOOK_GAP",
}


def iso_ns(ns: int | None) -> str | None:
    if ns is None:
        return None
    from datetime import datetime, timedelta, timezone
    sec, rem = divmod(int(ns), 1_000_000_000)
    dt = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=sec)
    return f"{dt:%Y-%m-%dT%H:%M:%S}.{rem // 1000:06d}Z"


def _sec(t: int | None, base: int | None) -> float | None:
    return None if t is None or base is None else (t - base) / NS


def default_configs(fee_type: str | None, mult_milli: int | None) -> list[L.LCConfig]:
    """Primary + capacity ladder + queue-variant and latency sensitivities (independent shadow orders)."""
    cfgs = []
    P = C.PRIMARY_CONTRACTS * C.H_PER_CONTRACT
    for variant in C.QUEUE_VARIANTS:
        cfgs.append(L.LCConfig(label=f"s{C.PRIMARY_CONTRACTS}_{variant}_L{C.SUBMIT_LATENCY_MS}", size_h=P, variant=variant,
                               fee_type=fee_type, mult_milli=mult_milli))
    for n in C.CAPACITY_CONTRACTS:
        if n == C.PRIMARY_CONTRACTS:
            continue
        cfgs.append(L.LCConfig(label=f"s{n}_{C.PRIMARY_QUEUE_VARIANT}_L{C.SUBMIT_LATENCY_MS}", size_h=n * C.H_PER_CONTRACT,
                               fee_type=fee_type, mult_milli=mult_milli))
    for ms in C.LATENCY_SENSITIVITY_MS:
        if ms == C.SUBMIT_LATENCY_MS:
            continue
        cfgs.append(L.LCConfig(label=f"s{C.PRIMARY_CONTRACTS}_{C.PRIMARY_QUEUE_VARIANT}_L{ms}", size_h=P,
                               submit_ms=ms, cancel_ms=ms, fee_type=fee_type, mult_milli=mult_milli))
    for label, scope, queue in CROSS_CONFIGS:
        cfgs.append(L.LCConfig(label=label, size_h=P, fee_type=fee_type, mult_milli=mult_milli, cross_aware=True, cross_scope=scope,
                               cross_queue=queue))
    return cfgs


PRIMARY_LABEL = f"s{C.PRIMARY_CONTRACTS}_{C.PRIMARY_QUEUE_VARIANT}_L{C.SUBMIT_LATENCY_MS}"
# amendment 8 SENSITIVITY (never the primary): the primary shadow model credits fills from PRINTS only; this independent order on the
# same stream also credits a quote-driven cross (displayed sell volume at or below our bid / buy volume at or above our 85 sell)
CROSS_LABEL = f"s{C.PRIMARY_CONTRACTS}_{C.PRIMARY_QUEUE_VARIANT}_CROSS_L{C.SUBMIT_LATENCY_MS}"
CROSS_ENTRY_LABEL = f"s{C.PRIMARY_CONTRACTS}_{C.PRIMARY_QUEUE_VARIANT}_CROSSENTRY_L{C.SUBMIT_LATENCY_MS}"
CROSS_TARGET_LABEL = f"s{C.PRIMARY_CONTRACTS}_{C.PRIMARY_QUEUE_VARIANT}_CROSSTARGET_L{C.SUBMIT_LATENCY_MS}"
CROSS_STALE_LABEL = f"s{C.PRIMARY_CONTRACTS}_{C.PRIMARY_QUEUE_VARIANT}_CROSSSTALE_L{C.SUBMIT_LATENCY_MS}"
# (label, scope, queue rule); the signal-row prefix of each: xa = CROSS_AWARE (entry + target, effective queue), xe = entry credit only,
# xt = target credit only, xs = CROSS_AWARE with the stricter amendment-8 stale queue
CROSS_CONFIGS = ((CROSS_LABEL, "BOTH", "EFFECTIVE"), (CROSS_ENTRY_LABEL, "ENTRY", "EFFECTIVE"), (CROSS_TARGET_LABEL, "TARGET", "EFFECTIVE"),
                 (CROSS_STALE_LABEL, "BOTH", "STALE"))
CROSS_PREFIXES = {"xa": CROSS_LABEL, "xe": CROSS_ENTRY_LABEL, "xt": CROSS_TARGET_LABEL, "xs": CROSS_STALE_LABEL}


@dataclass
class TickerState:
    ticker: str
    book: Book = field(default_factory=Book)
    first_obs_t: int | None = None
    last_obs_t: int | None = None
    prev_mid2: int | None = None
    seen_mid: bool = False
    gap_since_prev: bool = False
    untrusted_since: int | None = None
    trusted_ns: int = 0
    untrusted_ns: int = 0
    trusted_since: int | None = None
    status: str | None = None
    result: str | None = None
    n_snapshots: int = 0
    n_deltas: int = 0
    n_trades: int = 0
    n_nomid: int = 0
    bars: CD.MinuteBars = field(default_factory=CD.MinuteBars)
    micro: MicroRecorder = field(default_factory=MicroRecorder)
    prev_quote: tuple | None = None
    first_poll_phase_ok: bool | None = None
    mid_hist: deque = field(default_factory=deque)     # (t_ns, mid2) of the last 300 s of decidable midpoints (pre-entry features)
    change_times: deque = field(default_factory=lambda: deque(maxlen=48))   # recent book-change times (reconciliation)
    n_checks: int = 0
    n_check_ok: int = 0
    n_check_mismatch: int = 0
    n_check_busy: int = 0
    n_check_skipped: int = 0
    check_samples: list = field(default_factory=list)
    gaps: list = field(default_factory=list)          # [start_ns, end_ns | None] book-untrusted intervals
    nomid_since: int | None = None
    nomid_spans: list = field(default_factory=list)   # (start_ns, end_ns) trusted-but-no-decidable-midpoint spans


@dataclass
class MatchResult:
    spec: MatchSpec
    match_row: dict
    signal_row: dict | None = None
    capacity_rows: list = field(default_factory=list)
    trade_row: dict | None = None
    trace: list = field(default_factory=list)


class MatchEngine:
    def __init__(self, spec: MatchSpec, study_start_ns: int, *, configs: list[L.LCConfig] | None = None,
                 trace: bool = False, simulate_ineligible: bool = False):
        self.spec = spec
        self.study_start_ns = study_start_ns
        self.ts: dict[str, TickerState] = {t: TickerState(t) for t in spec.tickers}
        self.phase = PH.PhaseTimeline()
        self.stage = "WATCH"            # WATCH -> SIGNALED | DONE
        self.disposition: str | None = None
        self.candidate: dict | None = None
        self.signal_ticker: str | None = None
        self.eligibility: str | None = None
        self.lcs: dict[str, L.Lifecycle] = {}
        self.path: PT.StructPath | None = None
        self.trace_on = trace
        self.trace: list[dict] = []
        self.cfgs = configs if configs is not None else default_configs(spec.fee_type, spec.fee_multiplier_milli)
        self.simulate_ineligible = simulate_ineligible
        self.quality: list[tuple[int, str, str | None]] = []
        self.feed_gaps: list[tuple[int, int]] = []
        self.n_events = 0
        self.first_t: int | None = None
        self.last_t: int | None = None
        self.first_rec: int | None = None
        self.last_rec: int | None = None
        self.trigger_rec: int | None = None
        self.cand_first_rec: int | None = None
        self._finished = False
        self.micro_armed = False
        self.t_resolved_hint: int | None = None
        self.first_poll: PH.Poll | None = None
        self.observed_from_prematch: bool | None = None
        self.prematch_touch_t: int | None = None
        self.complete = False
        self.complete_reason: str | None = None
        self.pending_checks: list = []
        self.over_t: int | None = None          # the match is OVER from here (live feed FINISHED / CANCELLED or a market result)

    # ------------------------------------------------------------------ intake
    def _tr(self, t: int, ev: str, **kw) -> None:
        if self.trace_on:
            d = {"t": t, "iso": iso_ns(t), "ev": ev}
            d.update(kw)
            self.trace.append(d)

    def feed(self, ev) -> None:
        if self._finished:
            return
        t = ev.t
        self.n_events += 1
        if self.first_t is None:
            self.first_t, self.first_rec = t, ev.rec
        self.last_t, self.last_rec = t, ev.rec
        if self.pending_checks:
            self._eval_checks(t)
        sig_book = self.ts[self.signal_ticker].book if self.signal_ticker else None
        if self.lcs and sig_book is not None:
            for lc in self.lcs.values():
                lc.cur_ord = self.n_events
                lc.pre_event(t, sig_book)
        k = type(ev)
        if k is PollEv:
            p = PH.Poll(ev.t, ev.state, ev.status, ev.widget_status, ev.req_start_ns, ev.details)
            self.phase.add(p)
            if ev.state in (PH.FINISHED, PH.CANCELLED):
                self._match_over(t)
            if self.first_poll is None or p.t < self.first_poll.t:
                self.first_poll = p
            self._tr(t, "POLL", state=ev.state, status=ev.status)
        elif k is QualityEv:
            self.quality.append((t, ev.ev, ev.ticker))
        elif k is FeedGapEv:
            self.feed_gaps.append((ev.t, ev.t_end))
            self._tr(t, "FEED_GAP", t_end=ev.t_end)
        elif k is StatusEv:
            self._on_status(ev)
        elif k is EndEv:
            pass
        elif k is BookCheckEv:
            ts = self.ts.get(ev.ticker)
            if ts is not None:
                self._queue_check(ts, ev)
        else:
            ts = self.ts.get(ev.ticker)
            if ts is None:
                return
            if k is SnapshotEv:
                self._on_snapshot(ts, ev)
            elif k is DeltaEv:
                self._on_delta(ts, ev)
            elif k is FaultEv:
                self._on_fault(ts, ev)
            elif k is TradeEv:
                self._on_trade(ts, ev)

    # ------------------------------------------------------------------ REST reconciliation
    def _queue_check(self, ts: TickerState, ev: BookCheckEv) -> None:
        """Judge a REST order book against the replayed book. The verdict is deferred by ``RECONCILE_QUIET_S`` so changes just
        after the response can be seen; only a QUIET book (no change within +/- that window of the request) can convict."""
        ts.n_checks += 1
        if not ts.book.trusted or not ts.book.ever_snapshot:
            ts.n_check_skipped += 1
            return
        mine = (dict(ts.book.yes.q), dict(ts.book.no.q))
        self.pending_checks.append((ev.t, ts.ticker, ev.req_start_ns if ev.req_start_ns is not None else ev.t, ev.yes, ev.no, mine))

    def _eval_checks(self, now: int, final: bool = False) -> None:
        quiet = int(C.RECONCILE_QUIET_S * NS)
        keep = []
        for chk in self.pending_checks:
            t, tk, req, ryes, rno, mine = chk
            if not final and now <= t + quiet:
                keep.append(chk)
                continue
            ts = self.ts[tk]
            busy = any(req - quiet <= c <= t + quiet for c in ts.change_times)
            if busy:
                ts.n_check_busy += 1
            elif mine == (ryes, rno):
                ts.n_check_ok += 1
            else:
                ts.n_check_mismatch += 1
                self.quality.append((t, "BOOK_RECONCILE_MISMATCH", tk))
                if len(ts.check_samples) < 3:
                    diff = {"yes": sorted(set(mine[0].items()) ^ set(ryes.items()))[:6],
                            "no": sorted(set(mine[1].items()) ^ set(rno.items()))[:6]}
                    ts.check_samples.append({"t": iso_ns(t), "diff": diff})
        self.pending_checks = keep

    def _match_over(self, t: int) -> None:
        """Freeze the coverage clock: faults on a shared subscription AFTER the match ended (its books are idle / being
        closed) are not data gaps of this match and must not flag its signal or turn its structural label UNCERTAIN."""
        if self.over_t is not None:
            return
        self.over_t = t
        for ts in self.ts.values():
            if ts.trusted_since is not None:
                ts.trusted_ns += t - ts.trusted_since
                ts.trusted_since = None
            if ts.untrusted_since is not None:
                ts.untrusted_ns += t - ts.untrusted_since
                ts.untrusted_since = None
                if ts.gaps and ts.gaps[-1][1] is None:
                    ts.gaps[-1][1] = t

    # ------------------------------------------------------------------ book events
    def _mark_trusted_start(self, ts: TickerState, t: int) -> None:
        if self.over_t is not None:
            return
        if ts.untrusted_since is not None:
            ts.untrusted_ns += t - ts.untrusted_since
            ts.untrusted_since = None
            if ts.gaps and ts.gaps[-1][1] is None:
                ts.gaps[-1][1] = t
        if ts.trusted_since is None:
            ts.trusted_since = t

    def _mark_untrusted_start(self, ts: TickerState, t: int) -> None:
        if self.over_t is not None:
            return
        if ts.trusted_since is not None:
            ts.trusted_ns += t - ts.trusted_since
            ts.trusted_since = None
        if ts.untrusted_since is None and ts.first_obs_t is not None:
            ts.untrusted_since = t
            ts.gaps.append([t, None])

    def _on_snapshot(self, ts: TickerState, ev: SnapshotEv) -> None:
        ts.book.load(ev.yes.items(), ev.no.items(), ev.gen)
        ts.n_snapshots += 1
        ts.change_times.append(ev.t)
        if ts.first_obs_t is None:
            ts.first_obs_t = ev.t
        ts.last_obs_t = ev.t
        self._mark_trusted_start(ts, ev.t)
        self._after_book(ts, ev)

    def _on_delta(self, ts: TickerState, ev: DeltaEv) -> None:
        if not ts.book.apply(ev.side, ev.price, ev.delta_h):
            ts.book.fault()
            self._mark_untrusted_start(ts, ev.t)
            self.quality.append((ev.t, "NEGATIVE_QTY", ts.ticker))
            self._after_book(ts, FaultEv(ev.t, ev.rec, ticker=ts.ticker, reason="NEGATIVE_QTY"))
            return
        ts.n_deltas += 1
        ts.change_times.append(ev.t)
        ts.last_obs_t = ev.t
        self._micro_delta(ts, ev)
        self._after_book(ts, ev)

    def _on_fault(self, ts: TickerState, ev: FaultEv) -> None:
        ts.book.fault()
        self._mark_untrusted_start(ts, ev.t)
        if self.over_t is not None and ev.t >= self.over_t:
            return
        ts.gap_since_prev = True
        if self.path is not None and self.signal_ticker == ts.ticker:
            self.path.on_gap()
        self._tr(ev.t, "FAULT", ticker=ts.ticker, reason=ev.reason)
        self._after_book(ts, ev)

    def _micro_delta(self, ts: TickerState, ev: DeltaEv) -> None:
        ts.micro.add(ev.t, "D", ev.side, ev.price, ev.delta_h)

    def _after_book(self, ts: TickerState, ev) -> None:
        book = ts.book
        bb, ba = book.best_bid(), book.best_ask()
        bid = bb[0] if bb else None
        ask = ba[0] if ba else None
        if bid is not None or ask is not None:
            ts.bars.on_quote(ev.t, bid, ask)
        mid2 = book.mid2()
        quote = (bid, ask)
        if quote != ts.prev_quote:
            ts.prev_quote = quote
            ts.micro.add(ev.t, "Q", bid, ask, depth_imbalance(book) if book.trusted else None)
        if mid2 is None and book.trusted:
            ts.n_nomid += 1
            if ts.nomid_since is None:
                ts.nomid_since = ev.t
        elif mid2 is not None and ts.nomid_since is not None:
            ts.nomid_spans.append((ts.nomid_since, ev.t))
            ts.nomid_since = None
        if mid2 is not None:
            h = ts.mid_hist
            if not h or h[-1][1] != mid2:
                h.append((ev.t, mid2))
            while h and h[0][0] < ev.t - int(FA.HIST_CAP_S * NS):
                h.popleft()
        if self.stage == "WATCH":
            self._watch(ts, ev, mid2)
        elif self.stage == "SIGNALED" and ts.ticker == self.signal_ticker:
            if mid2 is not None and self.path is not None:
                self.path.on_mid(ev.t, mid2, bid, ord=self.n_events)
            for lc in self.lcs.values():
                lc.on_book(ev.t, ev.rec, book, ev)
        if mid2 is not None:
            ts.prev_mid2 = mid2
            ts.seen_mid = True
            ts.gap_since_prev = False

    # ------------------------------------------------------------------ canonical signal
    def _first_obs_is_prematch(self) -> bool | None:
        """Was the market first observed while the match was confirmed NOT started? The poll immediately BEFORE the first book
        observation must be PRE and fresh, and the next poll must not already show play (otherwise the first observation sits in
        the PRE -> LIVE boundary). Independent of when polling began, so a poller that started hours before the collector (or a
        collector restart) never excludes a match. Recomputed on every call (the next poll may not have arrived yet)."""
        fo = [ts.first_obs_t for ts in self.ts.values() if ts.first_obs_t is not None]
        if not fo or self.first_poll is None:
            return None
        t0 = min(fo)
        prev = self.phase.last_at(t0)
        if prev is None:
            return False
        nxt = self.phase.next_after(t0)
        fresh = (t0 - prev.t) <= C.LIVE_STATE_MAX_AGE_S * NS
        boundary = nxt is not None and nxt.state in (PH.LIVE, PH.INTERRUPT, PH.FINISHED)
        return prev.state == PH.PRE and fresh and not boundary

    def _watch(self, ts: TickerState, ev, mid2: int | None) -> None:
        if mid2 is None:
            return
        t = ev.t
        if not ts.seen_mid:
            if mid2 >= C.MID2_ARM:
                self._done("STARTED_IN_REGION", t)
                return
            return
        prev = ts.prev_mid2
        if prev is None or not (prev < C.MID2_ARM <= mid2):
            return
        # --- first crossing in the match: this is THE canonical candidate (eligible or not) ---
        cls = self.phase.classify_time(t)            # sees only polls at or before t (no look-ahead here)
        crossing_gap = ts.gap_since_prev
        bb, ba = ts.book.best_bid(), ts.book.best_ask()
        self.candidate = {"ticker": ts.ticker, "t": t, "rec": ev.rec, "mid2": mid2, "prev_mid2": prev,
                          "phase_class": cls, "crossing_gap": crossing_gap,
                          "bb": bb[0] if bb else None, "bq": bb[1] if bb else None,
                          "ba": ba[0] if ba else None, "aq": ba[1] if ba else None,
                          "d3b": ts.book.depth_bid(3), "d3a": ts.book.depth_ask(3),
                          "bid79_h": ts.book.bid_qty_at(C.ENTRY_E4_LOW), "bid80_h": ts.book.bid_qty_at(C.ENTRY_E4_MAX),
                          "ask85_h": ts.book.ask_qty_at(C.TARGET_E4)}
        spread_c = ((ba[0] - bb[0]) / 100.0) if (bb and ba) else None
        feats = FA.pre_entry_features(
            t, list(ts.mid_hist), list(ts.micro.buf), spread_c=spread_c, bid_depth_best_h=(bb[1] if bb else 0),
            bid79_h=ts.book.bid_qty_at(C.ENTRY_E4_LOW), bid80_h=ts.book.bid_qty_at(C.ENTRY_E4_MAX),
            ask_depth3_h=ts.book.depth_ask(3), requested_h=C.PRIMARY_CONTRACTS * C.H_PER_CONTRACT)
        self.candidate["pre"] = feats
        self.candidate["pre_class"] = FA.classify_pre_entry(feats)
        self.signal_ticker = ts.ticker
        self.trigger_rec = ev.rec
        if cls == PH.PREMATCH:
            # last poll says PRE: whether this is a pre-match touch or the very start of play depends on the NEXT poll,
            # which has not arrived. Simulate tentatively; ``finish`` resolves it with the full poll timeline.
            self.eligibility = PENDING_PHASE
        elif cls != PH.INPLAY_CONFIRMED:
            self.eligibility = f"INELIGIBLE_{cls}"
        else:
            self.eligibility = self._eligibility_after_phase(crossing_gap)
        self.stage = "SIGNALED"
        self.path = PT.StructPath(t, mid2)
        if bb and bb[0] > C.ENTRY_E4_MAX:
            self.path.t_escape_above_80 = t                     # the best bid is ALREADY above the maximum entry at the trigger
            self.path.esc_ord = self.n_events
        self._tr(t, "TRIGGER", ticker=ts.ticker, mid2=mid2, prev_mid2=prev, phase=cls, eligibility=self.eligibility)
        ts.micro.arm(t)
        if self.eligibility in (ELIGIBLE, PENDING_PHASE) or self.simulate_ineligible:
            for cfg in self.cfgs:
                self.lcs[cfg.label] = L.Lifecycle(cfg, ts.ticker)
            for lc in self.lcs.values():
                lc.cur_ord = self.n_events
                lc.start(t, ev.rec, mid2, ts.book)

    def _eligibility_after_phase(self, crossing_gap: bool) -> str:
        pre_ok = self._first_obs_is_prematch()
        if crossing_gap:
            return CROSSING_ACROSS_DATA_GAP
        if pre_ok is False:
            return "INELIGIBLE_DISCOVERED_AFTER_START"
        if pre_ok is None:
            return "INELIGIBLE_NO_PREMATCH_OBSERVATION"
        return ELIGIBLE

    def _finalize_phase(self) -> None:
        """Resolve a PENDING_PHASE candidate now that the whole live-state timeline is known."""
        cand = self.candidate
        cls = self.phase.classify_time(cand["t"])
        cand["phase_class"] = cls
        if cls == PH.PREMATCH:
            self.disposition = "PREMATCH_IN_REGION"
            self.prematch_touch_t = cand["t"]
            self.candidate = None
            self.lcs = {}
            self.path = None
            return
        if cls == PH.INPLAY_CONFIRMED:
            self.eligibility = self._eligibility_after_phase(cand["crossing_gap"])
        else:
            self.eligibility = f"INELIGIBLE_{cls}"

    def _done(self, disposition: str, t: int) -> None:
        self.stage = "DONE"
        self.disposition = disposition
        self._tr(t, "DONE", disposition=disposition)

    # ------------------------------------------------------------------ trades / status
    def _on_trade(self, ts: TickerState, ev: TradeEv) -> None:
        ts.n_trades += 1
        ts.last_obs_t = ev.t
        ts.bars.on_trade(ev.t, ev.yes_price, ev.count_h)
        ts.micro.add(ev.t, "T", ev.taker_side, ev.yes_price, ev.count_h)
        if self.stage == "SIGNALED" and ts.ticker == self.signal_ticker:
            for lc in self.lcs.values():
                lc.on_trade(ev.t, ev.rec, ev, ts.book)
            if self.trace_on and ev.t - (self.candidate["t"]) < 600 * NS:
                self._tr(ev.t, "TRADE", price=ev.yes_price, count_h=ev.count_h, taker=ev.taker_side)

    def _on_status(self, ev: StatusEv) -> None:
        tk = ev.ticker
        targets = [self.ts[tk]] if tk in self.ts else list(self.ts.values()) if tk is None else []
        for ts in targets:
            if ev.status:
                ts.status = ev.status
            if ev.result in ("yes", "no"):
                ts.result = ev.result
                self._match_over(ev.t)
        if self.stage == "SIGNALED" and (tk == self.signal_ticker or tk is None) and self.signal_ticker:
            res = self.ts[self.signal_ticker].result
            for lc in self.lcs.values():
                lc.on_status(ev.t, ev.status, res if res else ev.result, ev.event_type)

    # ------------------------------------------------------------------ finish
    def finish(self, t_end: int | None = None) -> MatchResult:
        if self._finished:
            raise RuntimeError("finish called twice")
        self._finished = True
        t_end = t_end if t_end is not None else (self.last_t or 0)
        self._eval_checks(t_end, final=True)
        horizon = self.over_t if self.over_t is not None else t_end
        for ts in self.ts.values():
            if ts.trusted_since is not None:
                ts.trusted_ns += max(0, horizon - ts.trusted_since)
                ts.trusted_since = None
            if ts.untrusted_since is not None:
                ts.untrusted_ns += max(0, horizon - ts.untrusted_since)
        if self.stage == "WATCH":
            self.disposition = self._no_signal_disposition()
        elif self.candidate is not None and self.eligibility == PENDING_PHASE:
            self._finalize_phase()
        if self.candidate is not None:
            self.disposition = "SIGNAL_ELIGIBLE" if self.eligibility == ELIGIBLE else f"SIGNAL_{self.eligibility}"
            if self.eligibility != ELIGIBLE and not self.simulate_ineligible:
                self.lcs = {}                                  # tentative simulation of an ineligible candidate is dropped
        self.complete, self.complete_reason = self._completeness(t_end)
        res_for_sig = self.ts[self.signal_ticker].result if self.signal_ticker else None
        for lc in self.lcs.values():
            lc.flush_end(t_end, res_for_sig)
        return self._build(t_end)

    ABANDONED_AFTER_NS = 24 * 3600 * NS

    def _completeness(self, t_end: int) -> tuple[bool, str]:
        """A match enters the results only when it is OVER: the live feed said FINISHED / CANCELLED, or a market carries its
        result, or no event has arrived for 24 h (abandoned: counted, never silently dropped). A match still in progress would
        be judged on a partial path (open positions unresolved, barriers unreached), which biases toward fast outcomes."""
        if self.phase.first_state_time(PH.FINISHED) is not None or self.phase.first_state_time(PH.CANCELLED) is not None:
            return True, "LIVE_FEED_FINISHED"
        if any(ts.result in ("yes", "no") for ts in self.ts.values()):
            return True, "MARKET_RESULT_SEEN"
        if self.last_t is not None and t_end - self.last_t > self.ABANDONED_AFTER_NS:
            return True, "ABANDONED_NO_EVENTS_24H"
        return False, "IN_PROGRESS"

    def _no_signal_disposition(self) -> str:
        if not any(ts.first_obs_t is not None for ts in self.ts.values()):
            return "NO_BOOK_DATA"
        if not any(ts.seen_mid for ts in self.ts.values()):
            return "MIDPOINT_UNAVAILABLE"
        if self.first_poll is None:
            return "NEVER_REACHED_REGION_NO_LIVE_STATE"
        if self._first_obs_is_prematch() is False:
            return "DISCOVERED_AFTER_START"
        return "NEVER_REACHED_REGION"

    # ------------------------------------------------------------------ rows
    def _window_flags(self, t0: int, t1: int, ticker: str, end_inclusive: bool = True) -> list[str]:
        """Quality flags in [t0, t1]. With ``end_inclusive=False`` an event at EXACTLY t1 is not in the window: the ENTRY window ends at
        the first fill / plan end, and an event at the same nanosecond but LATER in order must not be able to change that entry's class
        (it is assigned to the position side instead)."""
        flags: set[str] = set()
        le = (lambda a, b: a <= b) if end_inclusive else (lambda a, b: a < b)
        for (t, ev, tk) in self.quality:
            if t0 <= t and le(t, t1) and (tk is None or tk == ticker):
                f = QUALITY_FLAG_MAP.get(ev)
                if f:
                    flags.add(f)
        for (a, b) in self.feed_gaps:
            if a < t1 and b > t0:                  # strict: a silence that ENDS at the trigger frame is not inside the window
                flags.add("STALE_BOOK")
        ts = self.ts[ticker]
        for a, b in ts.gaps:
            if le(a, t1) and (b is None or b >= t0):
                flags.add("ORDERBOOK_GAP")
        for a, b in ts.nomid_spans + ([(ts.nomid_since, t1)] if ts.nomid_since is not None else []):
            if b - a >= 30 * NS and le(a, t1) and b >= t0:
                flags.add("MIDPOINT_UNAVAILABLE")
        return sorted(flags)

    def _match_row(self, t_end: int) -> dict:
        s = self.spec
        fo = [ts.first_obs_t for ts in self.ts.values() if ts.first_obs_t is not None]
        first_obs = min(fo) if fo else None
        tier, tier_detail = CL.classify_tier(s.tour, s.tournament_name, s.series)
        row = {
            "match_id": s.event_ticker, "series": s.series, "tickers": json.dumps(s.tickers),
            "tour": s.tour, "tournament": s.tournament_name, "tier": tier, "tier_detail": tier_detail,
            "round": s.round, "best_of": s.best_of, "gender": s.gender,
            "surface": CL.surface_for(s.tournament_name), "fee_type": s.fee_type,
            "fee_multiplier_milli": s.fee_multiplier_milli,
            "first_obs_ts": iso_ns(first_obs), "first_obs_ns": first_obs,
            "last_event_ns": self.last_t, "n_events": self.n_events,
            # no book yet (first_obs is None) is NOT pre-study: the match belongs to the study period and simply has no data
            "sample": ("PRE_STUDY_EXPLORATORY" if (first_obs is not None and first_obs < self.study_start_ns) else "PROSPECTIVE"),
            "disposition": self.disposition if self.complete else "INCOMPLETE_PENDING",
            "provisional_disposition": self.disposition, "complete": self.complete,
            "complete_reason": self.complete_reason, "n_polls": len(self.phase.polls),
            "first_poll_state": self.first_poll.state if self.first_poll else None,
            "observed_from_prematch": self._first_obs_is_prematch(),
            "first_live_ts": iso_ns(self.phase.first_state_time(PH.LIVE)),
            "first_finished_ts": iso_ns(self.phase.first_state_time(PH.FINISHED)),
            "n_quality_events": len(self.quality), "n_feed_gaps": len(self.feed_gaps),
            "quality_counts": json.dumps(_count([q[1] for q in self.quality])),
            "had_signal": self.candidate is not None, "result_a": None, "result_b": None,
            "rec_first": self.first_rec, "rec_last": self.last_rec,
        }
        for i, tk in enumerate(self.spec.tickers[:2]):
            ts = self.ts[tk]
            tot = ts.trusted_ns + ts.untrusted_ns
            key = "ab"[i]
            row[f"ticker_{key}"] = tk
            row[f"coverage_{key}"] = (ts.trusted_ns / tot) if tot > 0 else None
            row[f"n_snapshots_{key}"] = ts.n_snapshots
            row[f"n_deltas_{key}"] = ts.n_deltas
            row[f"n_trades_{key}"] = ts.n_trades
            row[f"result_{key}"] = ts.result
            row[f"reconcile_{key}"] = json.dumps({"checks": ts.n_checks, "ok": ts.n_check_ok, "mismatch": ts.n_check_mismatch,
                                                   "busy": ts.n_check_busy, "skipped": ts.n_check_skipped,
                                                   "samples": ts.check_samples})
        return row

    def _build(self, t_end: int) -> MatchResult:
        mrow = self._match_row(t_end)
        if self.candidate is None:
            return MatchResult(self.spec, mrow, trace=self.trace)
        cand = self.candidate
        ts = self.ts[self.signal_ticker]
        tier, tier_detail = CL.classify_tier(self.spec.tour, self.spec.tournament_name, self.spec.series)
        t0 = cand["t"]
        prim = self.lcs.get(PRIMARY_LABEL)
        srow = self._signal_row(cand, ts, tier, tier_detail, prim, t_end, mrow)
        caps, trade = [], None
        for label, lc in self.lcs.items():
            caps.append(self._capacity_row(label, lc, cand, srow))
        if prim is not None and L.strategy_trade(prim):
            trade = self._trade_row(prim, cand, srow)
        mrow["had_signal"] = True
        return MatchResult(self.spec, mrow, srow, caps, trade, self.trace)

    def _signal_row(self, cand, ts: TickerState, tier, tier_detail, prim: L.Lifecycle | None, t_end: int,
                    mrow: dict) -> dict:
        s = self.spec
        t0 = cand["t"]
        sample = mrow["sample"]
        primary_signal = (self.eligibility == ELIGIBLE and sample == "PROSPECTIVE" and self.complete)
        path = self.path.as_row() if self.path else {}
        row = {
            "match_id": s.event_ticker, "ticker": self.signal_ticker, "event_ticker": s.event_ticker,
            "series": s.series, "date_utc": iso_ns(t0)[:10], "tournament": s.tournament_name, "tour": s.tour,
            "tier": tier, "tier_detail": tier_detail, "round": s.round, "best_of": s.best_of,
            "surface": CL.surface_for(s.tournament_name), "player_yes": s.players.get(self.signal_ticker),
            "opponent": s.opponent_of(self.signal_ticker), "fee_type": s.fee_type,
            "sample": sample, "eligibility": self.eligibility, "in_signal_primary": primary_signal,
            "complete": self.complete, "complete_reason": self.complete_reason,
            "phase_class": cand["phase_class"], "candidate_ts": iso_ns(t0), "candidate_ns": t0,
            "prior_mid_c": cand["prev_mid2"] / 200.0, "trigger_mid_c": cand["mid2"] / 200.0,
            "first_79_ts": iso_ns(t0),
            "spread_at_trigger_c": ((cand["ba"] - cand["bb"]) / 100.0) if cand["bb"] is not None and cand["ba"] is not None else None,
            "bid_qty_at_trigger": (cand["bq"] or 0) / C.H_PER_CONTRACT,
            "depth3_bid_at_trigger": cand["d3b"] / C.H_PER_CONTRACT, "depth3_ask_at_trigger": cand["d3a"] / C.H_PER_CONTRACT,
            "depth_at_79_at_trigger": cand["bid79_h"] / C.H_PER_CONTRACT, "depth_at_80_at_trigger": cand["bid80_h"] / C.H_PER_CONTRACT,
            "ask_depth_at_85_at_trigger": cand["ask85_h"] / C.H_PER_CONTRACT,
            "cross_through_flag": cand["mid2"] >= 2 * C.c2e4(81),
            "tape_rec_trigger": self.trigger_rec, "tape_rec_first": self.first_rec, "tape_rec_last": self.last_rec,
        }
        row.update(path)
        row["first_80_struct_ts"] = iso_ns(self.path.t80) if self.path else None
        row["first_mid85_ts"] = iso_ns(self.path.t85) if self.path else None
        row["first_mid65_ts"] = iso_ns(self.path.t65) if self.path else None
        # naive candle comparison on the same stream
        bars = ts.bars.ordered()
        row.update(CD.naive_candle_verdict(bars))
        entry_bar = None
        if row.get("naive_entry_minute") is not None:
            entry_bar = ts.bars.bars.get(row["naive_entry_minute"])
        row["candle_only_class"] = CD.candle_only_class(None, entry_bar)
        # pre-entry-only features (every one is available at or before the trigger: see fillability.py)
        pre = cand.get("pre") or {}
        for k, v in pre.items():
            if k.endswith("_h"):
                row["pre_" + k[:-2]] = v / C.H_PER_CONTRACT
            elif k not in ("requested_h",):
                row["pre_" + k] = v
        row["pre_entry_fillability"] = cand.get("pre_class")
        # fast-candle audit: the one-minute bar that contains the trigger (an AUDIT field, never a classifier input)
        tb = ts.bars.bars.get(t0 // CD.NS_MIN)
        hi_c = None
        if tb is not None:
            cs = [x for x in (tb.mid_high / 200.0 if tb.mid_high is not None else None,
                              tb.px_high / 100.0 if tb.px_high is not None else None) if x is not None]
            hi_c = max(cs) if cs else None
        row["trigger_bar_high_c"] = hi_c
        for lvl in (85, 87, 90):
            row[f"trigger_bar_high_ge{lvl}"] = bool(hi_c is not None and hi_c >= lvl)
        # microstructure
        row["micro_json"] = json.dumps(ts.micro.stats(), sort_keys=True)
        if prim is not None:
            row.update(self._exec_fields(prim, cand, t_end))
            row["data_quality_flags"] = json.dumps(self._signal_flags(prim, cand, t_end))
            for pre, lab in CROSS_PREFIXES.items():
                xl = self.lcs.get(lab)
                if xl is None:
                    continue
                xf = self._exec_fields(xl, cand, t_end)
                for k in ("entry_class", "strategy_trade", "filled_contracts", "barrier_outcome", "exec_first_barrier", "net_pnl_usd",
                          "outcome_censored", "fill_basis", "target_fill_basis", "entry_outcome", "target_fill_qty", "stop_fill_qty"):
                    row[pre + "_" + k] = xf.get(k)
        else:
            row["execution_outcome"] = "NOT_SIMULATED_INELIGIBLE"
            row["entry_outcome"] = "NOT_SIMULATED"
            row["data_quality_flags"] = json.dumps([])
        return row

    def _t_resolved(self, lc: L.Lifecycle, cand, t_end: int) -> int:
        cands = [cand["t"]]
        for f in lc.fills:
            cands.append(f.t)
        for x in (lc.entry_end_t, lc.stop_triggered_t, lc.end_t):
            if x is not None:
                cands.append(x)
        if self.path is not None:
            for x in (self.path.t85, self.path.t65):
                if x is not None:
                    cands.append(x)
        return min(max(cands), t_end) if cands else cand["t"]

    def _signal_flags(self, lc: L.Lifecycle, cand, t_end: int) -> list[str]:
        t1 = self._t_resolved(lc, cand, t_end)
        flags = set(self._window_flags(cand["t"], t1, self.signal_ticker))
        flags |= {f for f in lc.flags if f in ("ENTRY_SEQUENCE_UNCERTAIN", "TARGET_SEQUENCE_UNCERTAIN",
                                               "STOP_SEQUENCE_UNCERTAIN", "TRADE_SIDE_MISSING", "SETTLEMENT_UNKNOWN",
                                               "POST_ONLY_REJECT", "CANCEL_RACE_FILL", "STOP_PARTIAL_DEPTH",
                                               "CLOSED_WITH_OPEN_POSITION", "TRADE_ON_UNTRUSTED_BOOK_NOT_CREDITED")}
        if self.path is not None and self.path.gap_before_resolution:
            flags.add("STRUCT_PATH_GAP")
        return sorted(flags)

    def _exec_fields(self, lc: L.Lifecycle, cand, t_end: int) -> dict:
        t0 = cand["t"]
        fills = lc.fills
        ent = [f for f in fills if f.kind == L.ENTRY]
        tgt = [f for f in fills if f.kind == L.TARGET]
        stp = [f for f in fills if f.kind == L.STOP]
        qin = sum(f.qty_h for f in ent)
        pn = lc.pnl()
        entry_vwap = (sum(f.qty_h * f.price for f in ent) / qin / 100.0) if qin else None
        tgt_q = sum(f.qty_h for f in tgt)
        stp_q = sum(f.qty_h for f in stp)
        out = {
            "requested_contracts": lc.cfg.size_h / C.H_PER_CONTRACT, "filled_contracts": qin / C.H_PER_CONTRACT,
            "fill_fraction": qin / lc.cfg.size_h, "entry_outcome": lc.entry_outcome,
            "entry_order_first_submitted_ts": iso_ns(lc.entry_first_submit_t),
            "entry_order_prices_c": json.dumps(sorted({p / 100.0 for p in lc.entry_prices_used})),
            "entry_amendments": lc.n_amend, "entry_post_only_rejects": lc.n_reject,
            "first_fill_ts": iso_ns(lc.first_fill_t),
            "full_fill_ts": iso_ns(lc.fill_progress_t.get(1.0)),
            "entry_vwap_c": entry_vwap, "entry_end_reason": lc.entry_end_reason,
            "entry_queue_ahead_contracts": next((l["ahead_h"] / C.H_PER_CONTRACT for l in lc.log
                                                 if l["ev"] == "ACK" and l.get("kind") == L.ENTRY), None),
            "entry_end_ts": iso_ns(lc.entry_end_t),
            "t_first_79_to_first_order_s": _sec(lc.entry_first_submit_t, t0),
            "t_order_to_first_fill_s": _sec(lc.first_fill_t, lc.entry_first_submit_t),
            "t_fill25_s": _sec(lc.fill_progress_t.get(0.25), lc.entry_first_submit_t),
            "t_fill50_s": _sec(lc.fill_progress_t.get(0.50), lc.entry_first_submit_t),
            "t_fill75_s": _sec(lc.fill_progress_t.get(0.75), lc.entry_first_submit_t),
            "t_fill100_s": _sec(lc.fill_progress_t.get(1.0), lc.entry_first_submit_t),
            "target_order_submitted_ts": iso_ns(lc.first_fill_t),
            "target_requested_qty": qin / C.H_PER_CONTRACT, "target_fill_qty": tgt_q / C.H_PER_CONTRACT,
            "target_fill_ts": json.dumps([iso_ns(f.t) for f in tgt]),
            "target_vwap_c": (sum(f.qty_h * f.price for f in tgt) / tgt_q / 100.0) if tgt_q else None,
            "t_first_fill_to_mid85_s": _sec(lc.first_mid_target_t, lc.first_fill_t),
            "t_first_fill_to_target_fill_s": _sec(lc.target_first_fill_t, lc.first_fill_t),
            "target_activation_latency_s": (lc.target_submit_latency_ns[0] / NS) if lc.target_submit_latency_ns else None,
            "stop_trigger_ts": iso_ns(lc.stop_triggered_t), "stop_fill_qty": stp_q / C.H_PER_CONTRACT,
            "stop_fill_vwap_c": (sum(f.qty_h * f.price for f in stp) / stp_q / 100.0) if stp_q else None,
            "stop_fill_worst_c": (min(f.price for f in stp) / 100.0) if stp else None,
            "stop_latency_s": _sec(lc.stop_first_fill_t, lc.stop_triggered_t),
            "stop_best_bid_at_trigger_c": (lc.stop_trigger_state.get("bb") / 100.0) if lc.stop_trigger_state.get("bb") else None,
            "stop_bid_qty_at_trigger": (lc.stop_trigger_state.get("bq") or 0) / C.H_PER_CONTRACT,
            "stop_depth3_at_trigger": (lc.stop_trigger_state.get("d3b") or 0) / C.H_PER_CONTRACT,
            "stop_slippage_c": (65.0 - (sum(f.qty_h * f.price for f in stp) / stp_q / 100.0)) if stp_q else None,
            "min_post_entry_mid_c": (lc.min_mid2 / 200.0) if lc.min_mid2 is not None else None,
            "max_post_entry_mid_c": (lc.max_mid2 / 200.0) if lc.max_mid2 is not None else None,
            "mae_c": (entry_vwap - lc.min_mid2 / 200.0) if (entry_vwap is not None and lc.min_mid2 is not None) else None,
            "mfe_c": (lc.max_mid2 / 200.0 - entry_vwap) if (entry_vwap is not None and lc.max_mid2 is not None) else None,
            "mae_touch_s": json.dumps({str(k): _sec(v, lc.first_fill_t) for k, v in lc.mae_touch.items()}),
            "target_mid_reached_no_fill": lc.target_mid_reached_no_fill_t is not None,
            "barrier_outcome": L.barrier_outcome(lc), "exec_first_barrier": L.exec_first_barrier(lc),
            "strategy_trade": L.strategy_trade(lc),
            "gross_pnl_usd": (pn["gross_micro"] / 1e6) if pn.get("gross_micro") is not None else None,
            "fees_usd": pn["fee_micro"] / 1e6, "net_pnl_usd": (pn["net_micro"] / 1e6) if pn.get("net_micro") is not None else None,
            "entry_cost_usd": pn.get("entry_cost_micro", 0) / 1e6, "fee_unverified": pn.get("fee_unverified", False),
            "fill_basis": json.dumps(_count([f.basis for f in ent])),
            "shadow_basis": "SHADOW_QUEUE_V1/" + lc.cfg.variant_label,
            "lifecycle_log_json": json.dumps(lc.log, default=str),
            "fills_json": json.dumps([{"t": iso_ns(f.t), "kind": f.kind, "price_c": f.price / 100.0, "qty": f.qty_h / 100.0,
                                       "liq": f.liquidity, "basis": f.basis, "cancel_race": f.cancel_race} for f in lc.fills]),
        }
        out["gross_cents_per_contract"] = _cents(pn.get("gross_micro"), qin)
        out["net_cents_per_contract"] = _cents(pn.get("net_micro"), qin)
        out["entry_execution_confidence"] = _confidence(ent)
        # no-fill taxonomy + rip-through + missed-win/loss
        esc = self.path.t_escape_above_80 if self.path else None
        first_fill = lc.first_fill_t
        # a RIP-THROUGH is the market leaving a still-live maximum-80 bid behind; an escape after the plan ended (TTL,
        # market close, stop) is a missed move, labelled by MISSED_WIN / MISSED_LOSS, not a rip-through
        esc_key = (esc, self.path.esc_ord) if (esc is not None and self.path) else None
        end_key = (lc.entry_end_t, lc.entry_end_ord or 0) if lc.entry_end_t is not None else None
        rip = bool(lc.entry_filled_h == 0 and esc_key is not None and (end_key is None or esc_key <= end_key))
        out["rip_through_flag"] = rip
        out["rip_through_label"] = "RIP_THROUGH_80_NO_FILL" if rip else None
        nofill_reason = None
        if lc.entry_filled_h == 0:
            nofill_reason = lc.entry_end_reason or "NO_FILL_UNKNOWN"
            if lc.n_reject and not any(o.state in (L.LIVE, L.FILLED) for o in lc.orders.values() if o.kind == L.ENTRY):
                nofill_reason = "POST_ONLY_REJECTED_NO_FILL"
        elif not L.strategy_trade(lc):
            nofill_reason = "CANCEL_RACE_NO_TRADE_FILL"
        out["no_fill_reason"] = nofill_reason
        lab = self.path.label_from_trigger() if self.path else None
        out["missed_win_no_fill"] = bool(nofill_reason and lab == PT.T85 and not L.strategy_trade(lc))
        out["missed_loss_no_fill"] = bool(nofill_reason and lab == PT.T65 and not L.strategy_trade(lc))
        out["signal_only_outcome"] = lab
        out["execution_outcome"] = (lc.entry_outcome if L.strategy_trade(lc) else "NO_FILL")
        out["fill_variant_agreement"] = self._variant_agreement()
        # ---- FILL-CONDITIONING AUDIT: entry class from information available at the entry decision only ----
        entry_flags, pos_flags = self._dq_split(lc, cand, t_end)
        entry_excl = sorted(f for f in entry_flags if f in EXCLUSION_FLAGS)
        pos_excl = sorted(f for f in pos_flags if f in EXCLUSION_FLAGS)
        out["dq_entry_side"] = json.dumps(sorted(entry_flags))
        out["dq_position_side"] = json.dumps(sorted(pos_flags))
        if entry_excl:
            out["entry_class"] = "INDETERMINATE"
        elif L.strategy_trade(lc):
            out["entry_class"] = "ACTUAL_FILL"
        elif lc.entry_filled_h > 0 or rip:
            out["entry_class"] = "RIP_THROUGH_NO_FILL"          # a cancel-race fill after the target / stop was reached is NO TRADE
        else:
            out["entry_class"] = "NO_FILL_OTHER"
        bo = out["barrier_outcome"]
        out["outcome_censored"] = bool(L.strategy_trade(lc) and (pos_excl or pn.get("net_micro") is None
                                                                 or bo in ("OPEN_UNRESOLVED", "SETTLEMENT_UNKNOWN", "UNRESOLVED")))
        if L.strategy_trade(lc) and lc.first_fill_t is not None:
            out["fill_phase"] = ("PRE_ESCAPE" if (esc_key is None or esc_key > (lc.first_fill_t, lc.first_fill_ord or 0))
                                 else "POST_ESCAPE_PULLBACK")
            out["fill_latency_from_trigger_s"] = (lc.first_fill_t - t0) / NS
        else:
            out["fill_phase"] = None
            out["fill_latency_from_trigger_s"] = None
        t85 = self.path.t85 if self.path else None
        out["entry_first_live_ts"] = iso_ns(lc.entry_first_live_t)
        out["order_live_before_mid85"] = bool(lc.entry_first_live_t is not None and (t85 is None or lc.entry_first_live_t < t85))
        out["fill_before_mid85"] = bool(lc.first_fill_t is not None and (t85 is None or lc.first_fill_t <= t85))
        ca = L.contract_attribution(lc)
        out["ca_ok"] = ca["ok"]
        for k in ("target_qty_h", "stop_qty_h", "settle_qty_h", "net_target_micro", "net_stop_micro", "net_settle_micro"):
            out["ca_" + k] = ca.get(k, 0)
        # ---- amendment 8: post-fill reference path, mark-outs, entry window, quote-cross diagnostics (ANALYSIS fields) ----
        def mc(m2):
            return (m2 / 200.0) if m2 is not None else None
        out["fill_mid_c"] = mc(lc.fill_mid2)
        out["ref_mid_c"] = mc(lc.ref_mid2)
        out["ref_barrier"] = lc.ref_barrier
        out["ref_barrier_mid_c"] = mc(lc.ref_barrier_mid2)
        out["ref_drift_c"] = (mc(lc.ref_barrier_mid2) - mc(lc.ref_mid2)) if (lc.ref_barrier_mid2 is not None and lc.ref_mid2 is not None) else None
        for hz in L.MARKOUT_HORIZONS_S:
            m = lc.mid2_at(hz)
            out[f"markout_event_{hz}s_c"] = (mc(m) - mc(lc.fill_mid2)) if (m is not None and lc.fill_mid2 is not None) else None
            if hz > L.REF_DELAY_S:
                out[f"markout_ref_{hz}s_c"] = (mc(m) - mc(lc.ref_mid2)) if (m is not None and lc.ref_mid2 is not None) else None
        t_entry_end = lc.first_fill_t if lc.first_fill_t is not None else (lc.entry_end_t if lc.entry_end_t is not None else t0)
        out["entry_window_s"] = (t_entry_end - t0) / NS
        out["diag_cross_entry_events"] = lc.diag_cross_entry_events
        out["diag_cross_entry_contracts"] = lc.diag_cross_entry_h / C.H_PER_CONTRACT
        out["diag_cross_target_events"] = lc.diag_cross_target_events
        out["diag_cross_target_contracts"] = lc.diag_cross_target_h / C.H_PER_CONTRACT
        out["diag_cross_snapshot_events"] = lc.diag_cross_snapshot_events
        out["diag_replica_crossed_events"] = lc.diag_replica_crossed_events
        out["diag_stale_queue_events"] = lc.diag_stale_queue_events
        out["target_fill_basis"] = json.dumps(_count([f.basis for f in tgt]))
        out["final_mid_c"] = mc(lc.last_mid2)
        out["ref_spread_c"] = (lc.ref_spread_e4 / 100.0) if lc.ref_spread_e4 is not None else None
        for hz in L.MARKOUT_HORIZONS_S:
            m = lc.mid2_at(hz)
            out[f"markout_entry_{hz}s_c"] = (mc(m) - entry_vwap) if (m is not None and entry_vwap is not None) else None
        out["immediate_impact_c"] = (mc(lc.ref_mid2) - entry_vwap) if (lc.ref_mid2 is not None and entry_vwap is not None) else None
        # ---- the five-way ENTRY EVIDENCE class (owner's instruction, amendment 9): what kind of evidence about our resting bid exists
        if out["entry_class"] == "INDETERMINATE":
            out["fill_evidence_class"] = "INDETERMINATE"
        elif L.strategy_trade(lc):
            out["fill_evidence_class"] = ("QUOTE_CROSS_WITH_PRINT" if lc.diag_cross_entry_events > 0 else "PRINT_CONFIRMED_FILL")
        else:
            out["fill_evidence_class"] = "QUOTE_CROSS_NO_PRINT" if lc.diag_cross_entry_events > 0 else "NO_CROSS_NO_FILL"
        return out

    def _dq_split(self, lc: L.Lifecycle, cand, t_end: int) -> tuple[set, set]:
        """Data-quality flags by WHEN they occur relative to the entry decision. ENTRY side = [trigger, first fill] (or [trigger,
        plan end] if never filled): information available to the fillability decision, so a flag here makes the class
        INDETERMINATE. POSITION side = (first fill, resolution]: it cannot change whether we were filled, it only censors the
        OUTCOME (handled by bounds, never by silently dropping the trade). The old rule flagged the whole window up to the
        resolution time, which is itself an outcome."""
        info_only = {"POST_ONLY_REJECT", "CANCEL_RACE_FILL", "STOP_PARTIAL_DEPTH", "CLOSED_WITH_OPEN_POSITION"}
        # flags that concern the target / stop / settlement can never influence whether the ENTRY filled: position side by nature
        position_only = {"TARGET_SEQUENCE_UNCERTAIN", "STOP_SEQUENCE_UNCERTAIN", "SETTLEMENT_UNKNOWN"}
        t0 = cand["t"]
        tk = self.signal_ticker
        filled = lc.first_fill_t is not None
        t_entry_end = lc.first_fill_t if filled else (lc.entry_end_t if lc.entry_end_t is not None else t0)
        ord_end = (lc.first_fill_ord if filled else (lc.entry_end_ord if lc.entry_end_t is not None else lc.start_ord)) or 0
        entry = set(self._window_flags(t0, t_entry_end, tk, end_inclusive=False))
        pos: set = set()
        if filled:
            pos = set(self._window_flags(lc.first_fill_t, self._t_resolved(lc, cand, t_end), tk)) - entry
        for f, tf in lc.flags.first_t.items():
            if f in info_only or f not in lc.flags:
                continue
            if f in position_only:
                if filled:
                    pos.add(f)
            elif (tf, lc.flags.first_ord.get(f, 0)) <= (t_entry_end, ord_end):
                entry.add(f)
            elif filled:
                pos.add(f)
        return entry, pos

    def _variant_agreement(self) -> int:
        n = 0
        for v in C.QUEUE_VARIANTS:
            lc = self.lcs.get(f"s{C.PRIMARY_CONTRACTS}_{v}_L{C.SUBMIT_LATENCY_MS}")
            if lc is not None and L.strategy_trade(lc):
                n += 1
        return n

    def _capacity_row(self, label: str, lc: L.Lifecycle, cand, srow: dict) -> dict:
        ex = self._exec_fields(lc, cand, self.last_t or cand["t"])
        keep = ("requested_contracts", "filled_contracts", "fill_fraction", "entry_outcome", "entry_vwap_c",
                "t_order_to_first_fill_s", "t_fill25_s", "t_fill50_s", "t_fill75_s", "t_fill100_s", "target_fill_qty",
                "stop_fill_qty", "stop_fill_vwap_c", "barrier_outcome", "exec_first_barrier", "strategy_trade",
                "gross_pnl_usd", "fees_usd", "net_pnl_usd", "entry_cost_usd", "no_fill_reason", "fee_unverified",
                "target_vwap_c", "t_first_fill_to_target_fill_s", "target_mid_reached_no_fill")
        row = {"match_id": srow["match_id"], "ticker": srow["ticker"], "config": label,
               "variant": lc.cfg.variant_label, "size_contracts": lc.cfg.size_h / C.H_PER_CONTRACT,
               "latency_ms": lc.cfg.submit_ms, "in_signal_primary": srow["in_signal_primary"], "sample": srow["sample"],
               "tier": srow["tier"], "flags": json.dumps(self._signal_flags(lc, cand, self.last_t or cand["t"])),
               "dq_entry_side": ex.get("dq_entry_side"), "dq_position_side": ex.get("dq_position_side"),
               "entry_class": ex.get("entry_class"), "outcome_censored": ex.get("outcome_censored")}
        row.update({k: ex.get(k) for k in keep})
        return row

    def _trade_row(self, lc: L.Lifecycle, cand, srow: dict) -> dict:
        row = {k: srow.get(k) for k in (
            "match_id", "ticker", "tier", "tour", "series", "sample", "in_signal_primary", "candidate_ts",
            "requested_contracts", "filled_contracts", "fill_fraction", "entry_vwap_c", "target_vwap_c",
            "stop_fill_vwap_c", "barrier_outcome", "exec_first_barrier", "gross_pnl_usd", "fees_usd", "net_pnl_usd",
            "entry_cost_usd", "net_cents_per_contract", "gross_cents_per_contract", "data_quality_flags",
            "fee_type", "player_yes", "tape_rec_first", "tape_rec_last", "target_fill_qty", "stop_fill_qty",
            "mae_c", "mfe_c", "shadow_basis")}
        row["fills_json"] = srow.get("fills_json")
        row["log_json"] = srow.get("lifecycle_log_json")
        return row


def _count(xs) -> dict:
    out: dict = {}
    for x in xs:
        out[x] = out.get(x, 0) + 1
    return out


def _cents(micro: int | None, qty_h: int) -> float | None:
    """micro-dollars over hundredths of a contract -> cents per contract.
    value_micro = qty_h * price_e4 (see lifecycle.pnl), so micro / qty_h is e4-dollars per contract; /100 -> cents."""
    if micro is None or not qty_h:
        return None
    return (micro / qty_h) / 100.0


def _confidence(ent: list) -> str:
    if not ent:
        return "NONE"
    thr = sum(f.qty_h for f in ent if f.basis == "TRADE_THROUGH")
    tot = sum(f.qty_h for f in ent)
    if thr / tot >= 0.5:
        return "TRADE_THROUGH_DOMINANT"
    return "QUEUE_EXHAUSTED_DOMINANT"
