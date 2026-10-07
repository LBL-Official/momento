"""Tape -> chronological events -> per-match engines.

``StreamReplayer`` is the vendored archive ``Replayer`` (the single canonical interpretation of a tape: sequence
rules, generations, trust) with its table builders replaced by sinks, so the same deterministic replay semantics
drive a STREAMING consumer and nothing accumulates in memory. Book changes are re-expressed as ``SnapshotEv`` /
``DeltaEv`` / ``FaultEv``; prints as ``TradeEv``; lifecycle frames as ``StatusEv``; collector / replay findings as
``QualityEv``. Our own L2 (``book.Book``) is rebuilt from those events and checked against the replay's top of book in
``tests/test_stream_conformance.py``.

Two tape streams are merged by receipt wall clock: ``kalshi`` (verbatim WebSocket frames: the books, the prints,
the lifecycle) and ``rest`` (verbatim ``/live_data`` batch responses: the in-play gate). Neither is ever modified.
"""
from __future__ import annotations

import heapq
from pathlib import Path
from typing import Callable, Iterator

from . import config as C
from . import phase as PH
from .events import (BookCheckEv, DeltaEv, EndEv, FaultEv, FeedGapEv, PollEv, QualityEv, SnapshotEv, StatusEv, TradeEv)

import momento_archive.tape as T                                  # vendored (see tfx/__init__.py)
from momento_archive.replay import FAULT_END_REASONS, Replayer


class _Sink:
    """Stand-in for ``tables.Builder``: forwards each row to ``fn`` and counts rows (``len``)."""

    __slots__ = ("fn", "n")

    def __init__(self, fn: Callable | None = None) -> None:
        self.fn = fn
        self.n = 0

    def add(self, *row) -> None:
        self.n += 1
        if self.fn is not None:
            self.fn(*row)

    def __len__(self) -> int:
        return self.n


class StreamReplayer(Replayer):
    def __init__(self, on_event: Callable, tickers=None):
        super().__init__(tickers)
        self.on_event = on_event
        for name in list(self.b):
            fn = {"trades": self._sink_trade, "quality_events": self._sink_quality,
                  "status": self._sink_status}.get(name)
            self.b[name] = _Sink(fn)

    # ---- sinks (row layouts verified against tables.py: see tests/test_stream_conformance.py)
    def _sink_trade(self, rec_idx, item_idx, source, ticker, conn_gen, sid, seq, wall_ns, mono_ns, incarnation,
                    seg_seq, src_ts_ms, trade_id, yes_price_e4, no_price_e4, count_h, taker_side, side_raw,
                    is_block, raw_json) -> None:
        if source != "ws" or yes_price_e4 is None or count_h is None:
            return
        self.on_event(TradeEv(wall_ns, rec_idx, ticker=ticker, yes_price=yes_price_e4, count_h=count_h,
                              taker_side=taker_side if taker_side in ("yes", "no") else None, trade_id=trade_id,
                              src_ts_ms=src_ts_ms))

    def _sink_quality(self, rec_idx, item_idx, wall_ns, mono_ns, conn_gen, incarnation, seg_seq, ticker, source, ev,
                      detail_json) -> None:
        self.on_event(QualityEv(wall_ns, rec_idx, ev=ev, ticker=ticker, detail=detail_json))

    def _sink_status(self, rec_idx, item_idx, ticker, source, conn_gen, wall_ns, mono_ns, incarnation, seg_seq,
                     event_type, status, result, raw_json) -> None:
        self.on_event(StatusEv(wall_ns, rec_idx, ticker=ticker, event_type=event_type, status=status, result=result))

    # ---- book events
    def _on_snapshot(self, d: dict) -> None:
        msg = d.get("msg")
        ticker = msg.get("market_ticker") if isinstance(msg, dict) else None
        m0 = self.markets.get(ticker) if isinstance(ticker, str) else None
        g0 = m0.gen if m0 is not None else 0
        super()._on_snapshot(d)
        m = self.markets.get(ticker) if isinstance(ticker, str) else None
        if m is not None and m.active and m.gen != g0:
            self.on_event(SnapshotEv(self.c_wall, self.c_idx, ticker=ticker, yes=dict(m.yes.q), no=dict(m.no.q),
                                     gen=m.gen, reason="SUBSCRIBE" if m.n_gens == 1 else "RESYNC"))

    def _delta_row(self, m, sid, seq, msg, side, price, dh, p_raw, d_raw, applied, reason, trust) -> None:
        super()._delta_row(m, sid, seq, msg, side, price, dh, p_raw, d_raw, applied, reason, trust)
        if applied and price is not None and dh is not None:
            self.on_event(DeltaEv(self.c_wall, self.c_idx, ticker=m.ticker, side=side, price=price, delta_h=dh,
                                  gen=m.gen))

    def _end_gen(self, m, reason, verified=None, mismatch=False) -> None:
        was = m.active
        super()._end_gen(m, reason, verified, mismatch)
        if was and (reason in FAULT_END_REASONS or reason == "DISCONNECT" or mismatch):
            self.on_event(FaultEv(self.c_wall, self.c_idx, ticker=m.ticker, reason=reason))

    def finish_stream(self) -> dict:
        return dict(self.cnt)


# ---------------------------------------------------------------------------------------- live-state records


def poll_events(header, rec) -> list[PollEv]:
    """HTTP_RESP records of the ``rest`` stream that carry ``/live_data`` -> PollEv (one per milestone)."""
    if rec.kind != T.KIND_HTTP_RESP:
        return []
    try:
        meta, body = T.parse_http_resp(rec.payload)
    except Exception:
        return []
    url = str(meta.get("url") or "")
    if "/live_data/" not in url or meta.get("status") != 200:
        return []
    out = []
    for it in PH.parse_live_data_body(body):
        d = it["details"]
        status = str(d.get("status") or "")
        widget = str(d.get("widget_status") or "")
        out.append(PollEv(rec.wall_ns, rec.rec_idx, milestone_id=it["milestone_id"], state=PH.state_of(status, widget),
                          status=status, widget_status=widget, req_start_ns=meta.get("req_start_wall_ns"), details=d))
    return out


_ROUTE_ORDERBOOK = __import__("re").compile(r"/markets/([^/]+)/orderbook/?$")


def book_check_events(header, rec) -> list[BookCheckEv]:
    """HTTP_RESP of ``/markets/{ticker}/orderbook`` on the ``rest`` stream -> BookCheckEv (parsed with the replay's own
    REST-book parser so units and shapes are identical to the archive's)."""
    if rec.kind != T.KIND_HTTP_RESP:
        return []
    try:
        meta, body = T.parse_http_resp(rec.payload)
    except Exception:
        return []
    m = _ROUTE_ORDERBOOK.search(__import__("urllib.parse").parse.urlsplit(str(meta.get("url") or "")).path)
    if not m or meta.get("status") != 200:
        return []
    d = Replayer._decode(body)
    if not isinstance(d, dict):
        return []
    try:
        parsed = Replayer._rest_levels(d)
    except ValueError:
        return []
    if parsed is None:
        return []
    yes, no = parsed
    return [BookCheckEv(rec.wall_ns, rec.rec_idx, ticker=m.group(1), yes={p: q for p, q, _, _ in yes},
                        no={p: q for p, q, _, _ in no}, req_start_ns=meta.get("req_start_wall_ns"))]


# ---------------------------------------------------------------------------------------- record iteration


def _keyed(it, tag: int):
    """Yield (clamped_wall_ns, tag, rec_idx, header, record): wall clock made monotone per stream so a clock step
    never reorders one stream's own records."""
    last = 0
    for header, rec in it:
        w = rec.wall_ns if rec.wall_ns >= last else last
        last = w
        yield (w, tag, rec.rec_idx, header, rec)


def stream_paths(root: str | Path, stream: str, *, include_open: bool = False) -> list[Path]:
    return T.list_segments(Path(root) / "tape" / stream, include_open=include_open)


def merged_records(root: str | Path, *, include_open: bool = False, kalshi_paths=None, rest_paths=None) -> Iterator[tuple]:
    kp = kalshi_paths if kalshi_paths is not None else stream_paths(root, "kalshi", include_open=include_open)
    rp = rest_paths if rest_paths is not None else stream_paths(root, "rest", include_open=include_open)
    ki = _keyed(T.iter_records(kp), 0)
    ri = _keyed(T.iter_records(rp), 1)
    for w, tag, _idx, header, rec in heapq.merge(ki, ri, key=lambda x: (x[0], x[1], x[2])):
        yield ("K" if tag == 0 else "R"), header, rec


class FeedGapDetector:
    """Detects stretches with no WS frame of ANY market for longer than ``STALE_FEED_S`` (the subscribed set always has
    live tennis markets, so silence means the feed, not the sport)."""

    def __init__(self, threshold_s: float = C.STALE_FEED_S):
        self.threshold_ns = int(threshold_s * C.NS_PER_S)
        self.last_wall: int | None = None

    def on_frame(self, wall_ns: int, rec_idx: int) -> FeedGapEv | None:
        gap = None
        if self.last_wall is not None and wall_ns - self.last_wall > self.threshold_ns:
            gap = FeedGapEv(self.last_wall, rec_idx, t_end=wall_ns)
        self.last_wall = wall_ns
        return gap


def run_stream(records: Iterator[tuple], on_event: Callable, *, tickers=None) -> dict:
    """Drive the replay + live-state parsing over merged records, delivering events to ``on_event`` in order."""
    rp = StreamReplayer(on_event, tickers)
    gaps = FeedGapDetector()
    last_wall = 0
    n = 0
    for tag, header, rec in records:
        n += 1
        last_wall = max(last_wall, rec.wall_ns)
        if tag == "K":
            if rec.kind == T.KIND_WS_FRAME:
                g = gaps.on_frame(rec.wall_ns, rec.rec_idx)
                if g is not None:
                    on_event(g)
            rp.feed(header, rec)
        else:
            for pe in poll_events(header, rec):
                on_event(pe)
            for be in book_check_events(header, rec):
                on_event(be)
    stats = rp.finish_stream()
    stats["records"] = n
    stats["last_wall_ns"] = last_wall
    return stats


# ---------------------------------------------------------------------------------------- dispatcher


class Dispatcher:
    """Routes events to one engine per match: by ticker (books, prints, lifecycle), by milestone (live state);
    global quality / feed-gap events go to every engine that has started."""

    def __init__(self, engines: dict):
        self.engines = engines                       # event_ticker -> MatchEngine
        self.tk2m: dict[str, str] = {}
        self.ms2m: dict[str, str] = {}
        for et, eng in engines.items():
            for t in eng.spec.tickers:
                self.tk2m[t] = et
            if eng.spec.milestone_id:
                self.ms2m[eng.spec.milestone_id] = et
        self.n_unrouted = 0

    def __call__(self, ev) -> None:
        k = type(ev)
        if k is PollEv:
            et = self.ms2m.get(ev.milestone_id)
            if et is not None:
                self.engines[et].feed(ev)
            return
        if k in (QualityEv, StatusEv) and ev.ticker is None or k is FeedGapEv:
            for eng in self.engines.values():
                if eng.first_t is not None and not eng._finished:
                    eng.feed(ev)
            return
        et = self.tk2m.get(getattr(ev, "ticker", None))
        if et is None:
            self.n_unrouted += 1
            return
        self.engines[et].feed(ev)

    def finish(self, t_end: int) -> list:
        return [eng.finish(t_end) for eng in self.engines.values()]
