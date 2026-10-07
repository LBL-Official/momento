"""Replay semantics (schemas/replay_v1.md): hand-verified scenarios, fault isolation, properties.

This module also hosts the tape-building helpers imported by the compaction/validation/manifest/
derive tests (``Tape``, ``snap``, ``delta``, ``write_tape``...).
"""

from __future__ import annotations

import json
import random

import pytest

from momento_archive import replay as R
from momento_archive import tables as TB
from momento_archive import tape as T

A = "KXNBAGAME-26OCT06MIATOR-MIA"
B = "KXNBAGAME-26OCT06MIATOR-TOR"
WALL0 = 1_791_000_000_000_000_000   # 2026-10-03T...Z, arbitrary but fixed
INC1 = bytes([1]) * 16
INC2 = bytes([2]) * 16


# ------------------------------------------------------------------ helpers (shared with other tests)


def snap(sid, seq, ticker, yes=(), no=(), ts=None):
    msg = {"market_ticker": ticker, "market_id": "m-" + ticker}
    if yes is not None:
        msg["yes_dollars_fp"] = [list(x) for x in yes]
    if no is not None:
        msg["no_dollars_fp"] = [list(x) for x in no]
    d = {"type": "orderbook_snapshot", "sid": sid, "seq": seq, "msg": msg}
    if ts is not None:
        d["sending_ts_ms"] = ts
    return d


def delta(sid, seq, ticker, side, price, d, ts=None):
    msg = {"market_ticker": ticker, "price_dollars": price, "delta_fp": d, "side": side}
    if ts is not None:
        msg["ts_ms"] = ts
    return {"type": "orderbook_delta", "sid": sid, "seq": seq, "msg": msg}


def trade(sid, ticker, **kw):
    msg = {"market_ticker": ticker}
    msg.update(kw)
    return {"type": "trade", "sid": sid, "msg": msg}


class Tape:
    """In-memory tape: yields ``(Header, Record)`` pairs with deterministic clocks."""

    def __init__(self, conn=1, wall0=WALL0, step=1_000_000, inc=INC1, seg=1):
        self.conn, self.wall, self.mono, self.step = conn, wall0, 0, step
        self.inc, self.seg = inc, seg
        self.items: list[tuple[T.Header, T.Record]] = []
        self._new_hdr()

    def _new_hdr(self):
        self.hdr = T.Header(T.STREAM_KALSHI, self.seg, len(self.items), self.wall, self.mono, self.inc,
                            bytes(16), bytes(32))

    def new_segment(self, inc=None):
        self.seg += 1
        if inc is not None:
            if inc != self.inc:
                self.mono = 0
            self.inc = inc
        self._new_hdr()

    def add(self, kind, payload, conn=None, dt=None):
        self.wall += self.step if dt is None else dt
        self.mono += self.step if dt is None else dt
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        elif isinstance(payload, str):
            payload = payload.encode()
        rec = T.Record(kind, self.conn if conn is None else conn, len(self.items), self.wall, self.mono, payload)
        self.items.append((self.hdr, rec))
        return rec.rec_idx

    def ws(self, frame, **kw):
        return self.add(T.KIND_WS_FRAME, frame, **kw)

    def ctl(self, name, **kw):
        return self.add(T.KIND_WS_CTL, {"ev": name}, **kw)

    def quality(self, ev, **fields):
        return self.add(T.KIND_QUALITY, {"ev": ev, **fields})

    def http(self, url, body, status=200, req_start_wall_ns=None, **kw):
        meta = {"source": "kalshi_rest", "method": "GET", "url": url, "status": status,
                "req_start_wall_ns": req_start_wall_ns, "resp_recv_wall_ns": self.wall + self.step}
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        return self.add(T.KIND_HTTP_RESP, T.http_resp_payload(meta, body), **kw)


def tbl(res, name):
    return res.tables[name].to_pylist()


def rows(res, name, *cols):
    return [tuple(r[c] for c in cols) for r in tbl(res, name)]


TOP_COLS = ("rec_idx", "ticker", "gen", "best_bid_e4", "bid_qty_h", "best_ask_e4", "ask_qty_h", "mid2_e4",
            "spread_e4", "trust", "depth_bid_3_qty_h", "depth_bid_5_qty_h", "depth_ask_3_qty_h",
            "depth_ask_5_qty_h")


def top(res):
    return rows(res, "topbook", *TOP_COLS)


# ------------------------------------------------------------------ number parsing


def test_parse_fp_exact_and_refuses_lost_precision():
    assert R.parse_fp("0.6000", 4) == 6000
    assert R.parse_fp("0.6", 4) == 6000
    assert R.parse_fp("1", 4) == 10000
    assert R.parse_fp("1.00", 2) == 100
    assert R.parse_fp("0.55", 2) == 55
    assert R.parse_fp("-54.00", 2) == -5400
    assert R.parse_fp(".5", 2) == 50
    assert R.parse_fp("0.5", 4) == 5000 and R.parse_fp("5", 2) == 500        # fewer decimals are fine
    # strict, matching the collector: MORE decimals than the scale is refused even when the extra digits are zeros
    for bad in ("0.500000", "0.60000", "1.000", "1.0000", "0.55001", "1.001", "abc", "", "-", "1e-2", "+1", "1,5",
                "0x10", "٣.٠٠", "1.0.0"):
        with pytest.raises(ValueError):
            R.parse_fp(bad, 2)
    with pytest.raises(ValueError):
        R.parse_fp("0.60001", 4)
    with pytest.raises(ValueError):
        R.parse_fp("0.600000", 4)
    with pytest.raises(ValueError):
        R.parse_fp("9223372036854775808", 0)
    assert R.parse_price("0.0001") == 1 and R.parse_price("0.9999") == 9999
    for bad in ("0", "0.0000", "1.0000", "1", "-0.1000"):
        with pytest.raises(ValueError):
            R.parse_price(bad)
    assert R.parse_qty("300.00") == 30000


# ------------------------------------------------------------------ hand-verified top of book


def test_hand_verified_top_of_book_rows():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00"), ("0.4900", "5.00")], no=[("0.4000", "7.00")]))
    t.ws(delta(1, 2, A, "yes", "0.5100", "3.00", ts=11))      # new best bid
    t.ws(delta(1, 3, A, "no", "0.4200", "2.00", ts=12))       # best NO bid 0.42 -> ask 0.58
    t.ws(delta(1, 4, A, "yes", "0.5100", "-3.00", ts=13))     # level removed at exactly 0
    t.ws(delta(1, 5, A, "no", "0.4200", "-2.00", ts=14))      # ask back to 0.60
    t.ws(delta(1, 6, A, "yes", "0.4900", "-5.00", ts=15))     # deeper level removed: depth-only change
    t.ws(delta(1, 7, A, "no", "0.4000", "-7.00", ts=16))      # NO side empty -> no ask
    t.ws(delta(1, 8, A, "yes", "0.5000", "-10.00", ts=17))    # both sides empty
    res = R.replay(t.items, [A])
    T_ = "TRUSTED"
    assert top(res) == [
        (0, A, 1, 5000, 1000, 6000, 700, 11000, 1000, T_, 1500, 1500, 700, 700),
        (1, A, 1, 5100, 300, 6000, 700, 11100, 900, T_, 1800, 1800, 700, 700),
        (2, A, 1, 5100, 300, 5800, 200, 10900, 700, T_, 1800, 1800, 900, 900),
        (3, A, 1, 5000, 1000, 5800, 200, 10800, 800, T_, 1500, 1500, 900, 900),
        (4, A, 1, 5000, 1000, 6000, 700, 11000, 1000, T_, 1500, 1500, 700, 700),
        (5, A, 1, 5000, 1000, 6000, 700, 11000, 1000, T_, 1000, 1000, 700, 700),
        (6, A, 1, 5000, 1000, None, None, None, None, T_, 1000, 1000, 0, 0),
        (7, A, 1, None, None, None, None, None, None, T_, 0, 0, 0, 0),
    ]
    # snapshot table: one row per level, integer units, raw strings kept
    assert rows(res, "snapshots", "rec_idx", "side", "price_e4", "qty_h", "price_raw", "qty_raw", "reason") == [
        (0, "no", 4000, 700, "0.4000", "7.00", "SUBSCRIBE"),
        (0, "yes", 4900, 500, "0.4900", "5.00", "SUBSCRIBE"),
        (0, "yes", 5000, 1000, "0.5000", "10.00", "SUBSCRIBE"),
    ]
    assert rows(res, "deltas", "rec_idx", "side", "price_e4", "delta_h", "applied", "src_ts_ms")[:3] == [
        (1, "yes", 5100, 300, True, 11), (2, "no", 4200, 200, True, 12), (3, "yes", 5100, -300, True, 13)]
    g = rows(res, "book_generations", "ticker", "gen", "start_rec_idx", "end_rec_idx", "start_reason",
             "end_reason", "completeness", "n_deltas_applied", "n_deltas_rejected")
    assert g == [(A, 1, 0, 7, "SUBSCRIBE", "END_OF_DATA", "EXACT_COMPLETE", 7, 0)]
    assert res.counters["delta_applied"] == 7


def test_ask_is_one_dollar_minus_best_no_bid_and_empty_snapshot_sides():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.3000", "1.00")], no=[("0.6100", "2.50"), ("0.6000", "1.00")]))
    t.ws(snap(2, 1, B, yes=None, no=None))          # both keys absent = empty book
    res = R.replay(t.items, [A, B])
    a, b = top(res)
    assert a[3:8] == (3000, 100, 3900, 250, 6900)   # ask = 10000 - 6100
    assert b[3:8] == (None, None, None, None, None)
    assert rows(res, "snapshots", "ticker") == [(A,), (A,), (A,)]       # empty book has no level rows
    assert [r[1:] for r in rows(res, "book_generations", "ticker", "gen", "start_reason")] == [(1, "SUBSCRIBE")] * 2


# ------------------------------------------------------------------ sequence rules


def _two_market_base(t, sid=1):
    t.ws(snap(sid, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "7.00")]))
    t.ws(snap(sid, 2, B, yes=[("0.4000", "7.00")], no=[("0.5000", "10.00")]))


def test_duplicate_frame_is_not_applied_and_does_not_break_trust():
    t = Tape()
    _two_market_base(t)
    t.ws(delta(1, 3, A, "yes", "0.5000", "2.00"))
    t.ws(delta(1, 3, A, "yes", "0.5000", "2.00"))      # same seq again
    t.ws(delta(1, 4, A, "yes", "0.5000", "1.00"))      # continues in order
    res = R.replay(t.items, [A, B])
    d = rows(res, "deltas", "rec_idx", "applied", "reject_reason", "trust")
    assert d == [(2, True, None, "TRUSTED"), (3, False, "DUPLICATE", "TRUSTED"), (4, True, None, "TRUSTED")]
    assert top(res)[-1][3:5] == (5000, 1300)           # 10 + 2 + 1 contracts: applied exactly once each
    assert rows(res, "quality_events", "rec_idx", "ev", "source", "ticker") == [
        (3, "DUPLICATE_FRAME", "replay", A)]
    assert rows(res, "book_generations", "ticker", "completeness")[0][1] == "EXACT_COMPLETE"


def test_reorder_is_not_applied_and_makes_the_sid_uncertain():
    t = Tape()
    _two_market_base(t)
    t.ws(delta(1, 3, A, "yes", "0.5000", "2.00"))
    t.ws(delta(1, 4, A, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 3, B, "no", "0.5000", "5.00"))       # seq 3 again after 4 -> REORDER (not DUPLICATE)
    res = R.replay(t.items, [A, B])
    d = rows(res, "deltas", "rec_idx", "ticker", "applied", "reject_reason")
    assert d[-1] == (4, B, False, "REORDER")
    gens = rows(res, "book_generations", "ticker", "gen", "end_reason", "completeness")
    assert sorted(gens) == [(A, 1, "REORDER", "GAP_CONTAINING"), (B, 1, "REORDER", "GAP_CONTAINING")]
    evs = rows(res, "quality_events", "rec_idx", "ev", "ticker")
    assert evs == [(4, "SEQ_REORDER", A), (4, "SEQ_REORDER", B)]
    assert [r for r in top(res) if r[0] == 4] == [
        (4, A, 1, 5000, 1300, 6000, 700, 11000, 1000, "UNCERTAIN", 1300, 1300, 700, 700),
        (4, B, 1, 4000, 700, 5000, 1000, 9000, 1000, "UNCERTAIN", 700, 700, 1000, 1000)]


def test_gap_makes_every_market_on_the_sid_uncertain_until_its_own_snapshot():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "7.00")]))          # r0
    t.ws(snap(1, 2, B, yes=[("0.4000", "7.00")], no=[("0.5000", "10.00")]))          # r1
    t.ws(delta(1, 3, A, "yes", "0.5000", "2.00"))                                    # r2
    t.ws(delta(1, 4, B, "no", "0.5000", "2.00"))                                     # r3
    t.ws(delta(1, 6, A, "yes", "0.5100", "1.00"))                                    # r4 seq 5 missing
    t.ws(snap(1, 7, A, yes=[("0.5100", "1.00"), ("0.5000", "12.00")], no=[("0.4000", "7.00")]))   # r5
    t.ws(delta(1, 8, B, "yes", "0.4000", "1.00"))                                    # r6 B still uncertain
    t.ws(snap(1, 9, B, yes=[("0.4000", "8.00")], no=[("0.5000", "12.00")]))          # r7
    res = R.replay(t.items, [A, B])
    U, TR = "UNCERTAIN", "TRUSTED"
    assert top(res) == [
        (0, A, 1, 5000, 1000, 6000, 700, 11000, 1000, TR, 1000, 1000, 700, 700),
        (1, B, 1, 4000, 700, 5000, 1000, 9000, 1000, TR, 700, 700, 1000, 1000),
        (2, A, 1, 5000, 1200, 6000, 700, 11000, 1000, TR, 1200, 1200, 700, 700),
        (3, B, 1, 4000, 700, 5000, 1200, 9000, 1000, TR, 700, 700, 1200, 1200),
        (4, A, 1, 5000, 1200, 6000, 700, 11000, 1000, U, 1200, 1200, 700, 700),
        (4, B, 1, 4000, 700, 5000, 1200, 9000, 1000, U, 700, 700, 1200, 1200),
        (5, A, 2, 5100, 100, 6000, 700, 11100, 900, TR, 1300, 1300, 700, 700),
        (7, B, 2, 4000, 800, 5000, 1200, 9000, 1000, TR, 800, 800, 1200, 1200),
    ]
    assert rows(res, "deltas", "rec_idx", "ticker", "gen", "applied", "reject_reason", "trust") == [
        (2, A, 1, True, None, TR), (3, B, 1, True, None, TR),
        (4, A, 1, False, "QUARANTINED", U), (6, B, 1, False, "QUARANTINED", U)]
    assert rows(res, "book_generations", "ticker", "gen", "start_rec_idx", "end_rec_idx", "start_reason",
                "end_reason", "completeness", "n_deltas_applied", "n_deltas_rejected", "verified_rec_idx") == [
        (A, 1, 0, 4, "SUBSCRIBE", "GAP", "GAP_CONTAINING", 1, 1, 3),
        (A, 2, 5, 7, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC", 0, 0, 7),
        (B, 1, 1, 4, "SUBSCRIBE", "GAP", "GAP_CONTAINING", 1, 1, 3),
        (B, 2, 7, 7, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC", 0, 0, 7)]
    assert rows(res, "quality_events", "rec_idx", "item_idx", "ev", "ticker", "source") == [
        (4, 0, "SEQ_GAP", A, "replay"), (4, 1, "SEQ_GAP", B, "replay")]
    q = tbl(res, "quality_events")[0]
    assert json.loads(q["detail_json"]) == {"expected": 5, "frame_type": "orderbook_delta", "missing": 1, "seq": 6, "sid": 1}


def test_golden_replay_hash_for_hand_checked_scenario():
    """The scenario above, pinned. If this changes, REPLAY_ALGO_VERSION must be bumped."""
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "7.00")]))
    t.ws(snap(1, 2, B, yes=[("0.4000", "7.00")], no=[("0.5000", "10.00")]))
    t.ws(delta(1, 3, A, "yes", "0.5000", "2.00"))
    t.ws(delta(1, 4, B, "no", "0.5000", "2.00"))
    t.ws(delta(1, 6, A, "yes", "0.5100", "1.00"))
    t.ws(snap(1, 7, A, yes=[("0.5100", "1.00"), ("0.5000", "12.00")], no=[("0.4000", "7.00")]))
    t.ws(delta(1, 8, B, "yes", "0.4000", "1.00"))
    t.ws(snap(1, 9, B, yes=[("0.4000", "8.00")], no=[("0.5000", "12.00")]))
    res = R.replay(t.items, [A, B])
    assert res.algo_version == "replay-v1.2.0"
    assert res.replay_hash == GOLDEN_REPLAY_HASH, res.replay_hash


GOLDEN_REPLAY_HASH = "629591d59471a91daf5c5f768503d2d5efeb7c8558d942fde329519abec8cd44"   # replay-v1.2.0 (v1.1.0 was 1d361fd7...; only the algo version changed)


def test_seq_continuity_uses_frames_of_markets_that_are_not_materialized():
    """One sid carries many markets; filtering tables to A must not create false gaps."""
    t = Tape()
    C = "KXNBAGAME-26OCT06XXXYYY-XXX"
    t.ws(snap(1, 1, A, yes=[("0.5000", "1.00")], no=[]))
    t.ws(snap(1, 2, C, yes=[("0.5000", "1.00")], no=[]))
    t.ws(delta(1, 3, C, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 4, C, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))
    res = R.replay(t.items, [A])
    assert res.counters.get("seq_gap", 0) == 0
    assert rows(res, "deltas", "applied") == [(True,)]
    assert rows(res, "book_generations", "end_reason") == [("END_OF_DATA",)]
    # ... but a real hole in the sid is a gap that reaches A even though the lost frame was C's
    t2 = Tape()
    t2.ws(snap(1, 1, A, yes=[("0.5000", "1.00")], no=[]))
    t2.ws(delta(1, 3, C, "yes", "0.5000", "1.00"))     # seq 2 missing
    res2 = R.replay(t2.items, [A])
    assert rows(res2, "book_generations", "end_reason") == [("GAP",)]
    assert rows(res2, "quality_events", "ev", "ticker") == [("SEQ_GAP", A)]


def test_gap_on_one_sid_never_touches_markets_on_another_sid():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "1.00")], no=[]))
    t.ws(snap(2, 1, B, yes=[("0.4000", "1.00")], no=[]))
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))      # gap on sid 1
    t.ws(delta(2, 2, B, "yes", "0.4000", "1.00"))      # sid 2 fine
    res = R.replay(t.items, [A, B])
    g = {r[0]: r[1:] for r in rows(res, "book_generations", "ticker", "end_reason", "completeness")}
    assert g[A] == ("GAP", "GAP_CONTAINING") and g[B] == ("END_OF_DATA", "EXACT_COMPLETE")
    assert rows(res, "deltas", "ticker", "applied") == [(A, False), (B, True)]


def test_negative_quantity_rejects_the_delta_and_ends_only_that_markets_generation():
    t = Tape()
    _two_market_base(t)
    t.ws(delta(1, 3, A, "yes", "0.5000", "-11.00"))    # exceeds the 10.00 resting
    t.ws(delta(1, 4, B, "no", "0.5000", "1.00"))       # B is on the same sid: unaffected
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))      # A quarantined until its snapshot
    res = R.replay(t.items, [A, B])
    assert rows(res, "deltas", "rec_idx", "ticker", "applied", "reject_reason") == [
        (2, A, False, "NEGATIVE_QTY"), (3, B, True, None), (4, A, False, "QUARANTINED")]
    g = {r[0]: r[1:] for r in rows(res, "book_generations", "ticker", "end_reason", "completeness")}
    assert g[A] == ("CORRUPTION", "GAP_CONTAINING") and g[B] == ("END_OF_DATA", "EXACT_COMPLETE")
    assert rows(res, "quality_events", "rec_idx", "ev", "ticker") == [(2, "NEGATIVE_QTY", A)]
    # the rejected delta did not change A's book: the UNCERTAIN row carries the pre-delta book
    a_rows = [r for r in top(res) if r[1] == A]
    assert a_rows[-1][2:6] == (1, 5000, 1000, 6000) and a_rows[-1][9] == "UNCERTAIN"


def test_delta_before_snapshot_is_rejected_then_the_snapshot_starts_the_first_generation():
    t = Tape()
    t.ws(delta(1, 1, A, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))
    t.ws(snap(1, 3, A, yes=[("0.5000", "4.00")], no=[]))
    res = R.replay(t.items, [A])
    assert rows(res, "deltas", "gen", "applied", "reject_reason", "trust") == [
        (0, False, "DELTA_BEFORE_SNAPSHOT", "UNCERTAIN")] * 2
    assert rows(res, "quality_events", "rec_idx", "ev") == [(0, "DELTA_BEFORE_SNAPSHOT")]   # once per connection
    assert rows(res, "book_generations", "gen", "start_reason") == [(1, "SUBSCRIBE")]
    assert top(res)[0][3:5] == (5000, 400)


def test_disconnect_and_reconnect_start_a_new_generation_per_market():
    t = Tape()
    _two_market_base(t)
    t.ws(delta(1, 3, A, "yes", "0.5000", "1.00"))
    t.ctl("disconnect")                                 # explicit control event
    t.ctl("connect", conn=2)
    t.ws(snap(7, 1, A, yes=[("0.5000", "20.00")], no=[]), conn=2)   # new sid, seq restarts
    t.ws(delta(7, 2, A, "yes", "0.5000", "1.00"), conn=2)
    t.ws(delta(7, 3, B, "yes", "0.4000", "1.00"), conn=2)           # B has no snapshot on conn 2
    res = R.replay(t.items, [A, B])
    g = rows(res, "book_generations", "ticker", "gen", "conn_gen", "sid", "start_reason", "end_reason",
             "completeness")
    assert g == [(A, 1, 1, 1, "SUBSCRIBE", "DISCONNECT", "EXACT_COMPLETE"),
                 (A, 2, 2, 7, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC"),
                 (B, 1, 1, 1, "SUBSCRIBE", "DISCONNECT", "EXACT_COMPLETE")]
    assert rows(res, "deltas", "ticker", "conn_gen", "applied", "reject_reason")[-1] == (
        B, 2, False, "DELTA_BEFORE_SNAPSHOT")
    evs = [r[1] for r in rows(res, "quality_events", "rec_idx", "ev")]
    assert evs[:4] == ["WS_DISCONNECT", "CONN_GEN_CHANGE", "WS_CONNECT", "DELTA_BEFORE_SNAPSHOT"]
    assert res.counters.get("seq_gap", 0) == 0          # per-(conn_gen, sid): seq restarts are not gaps


def test_conn_gen_change_without_control_records_ends_generations():
    t = Tape()
    _two_market_base(t)
    t.ws(snap(9, 1, A, yes=[("0.5000", "2.00")], no=[]), conn=2)
    res = R.replay(t.items, [A, B])
    assert rows(res, "quality_events", "rec_idx", "ev") == [(2, "CONN_GEN_CHANGE")]
    assert rows(res, "book_generations", "ticker", "gen", "end_reason", "start_reason") == [
        (A, 1, "DISCONNECT", "SUBSCRIBE"), (A, 2, "END_OF_DATA", "RESYNC"), (B, 1, "DISCONNECT", "SUBSCRIBE")]


def test_malformed_price_and_quantity_strings_are_refused_not_rounded():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(snap(1, 2, B, yes=[("0.4000", "10.00")], no=[]))
    t.ws(delta(1, 3, A, "yes", "0.50005", "1.00"))     # 5 decimals
    t.ws(delta(1, 4, B, "yes", "0.4000", "1.001"))     # 3 decimal quantity
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))
    res = R.replay(t.items, [A, B])
    assert rows(res, "deltas", "rec_idx", "ticker", "applied", "reject_reason", "price_e4", "delta_h") == [
        (2, A, False, "MALFORMED", None, None), (3, B, False, "MALFORMED", None, None),
        (4, A, False, "QUARANTINED", None, None)]
    assert rows(res, "deltas", "price_raw", "delta_raw")[0] == ("0.50005", "1.00")   # raw preserved
    assert rows(res, "quality_events", "rec_idx", "ev", "ticker") == [
        (2, "MALFORMED_FRAME", A), (3, "MALFORMED_FRAME", B)]
    assert {r[0]: r[1] for r in rows(res, "book_generations", "ticker", "end_reason")} == {
        A: "CORRUPTION", B: "CORRUPTION"}


def test_malformed_snapshot_level_does_not_create_a_generation():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.001")], no=[]))
    t.ws(snap(1, 2, B, yes=[("0.5000", "1.00"), ("0.5000", "2.00")], no=[]))     # duplicate price
    t.ws(snap(1, 3, A, yes=[("1.0000", "1.00")], no=[]))                          # price out of range
    res = R.replay(t.items, [A, B])
    assert res.tables["book_generations"].num_rows == 0
    assert [r[1] for r in rows(res, "quality_events", "rec_idx", "ev")] == ["MALFORMED_FRAME"] * 3


def test_snapshot_that_disagrees_with_the_replayed_book_is_flagged():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))
    t.ws(snap(1, 3, A, yes=[("0.5000", "12.00")], no=[]))       # replay says 11.00
    t.ws(snap(1, 4, A, yes=[("0.5000", "12.00")], no=[]))       # agrees with itself
    res = R.replay(t.items, [A])
    assert rows(res, "book_generations", "gen", "start_reason", "end_reason", "completeness") == [
        (1, "SUBSCRIBE", "NEW_SNAPSHOT", "GAP_CONTAINING"),
        (2, "RESYNC", "NEW_SNAPSHOT", "REPAIRED_RESYNC"),
        (3, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC")]
    assert rows(res, "quality_events", "rec_idx", "ev") == [(2, "SNAPSHOT_MISMATCH")]


def test_rec_idx_hole_ends_generations_and_is_recorded():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))
    t.items[-1] = (t.items[-1][0], T.Record(1, 1, 5, t.wall, t.mono, t.items[-1][1].payload))   # idx 1 -> 5
    t.ws(delta(1, 3, A, "yes", "0.5000", "1.00"))
    t.items[-1] = (t.items[-1][0], T.Record(1, 1, 6, t.wall, t.mono, t.items[-1][1].payload))
    res = R.replay(t.items, [A])
    q = rows(res, "quality_events", "rec_idx", "ev")
    assert q[0] == (5, "REC_IDX_HOLE")
    assert json.loads(tbl(res, "quality_events")[0]["detail_json"]) == {"expected": 1, "got": 5}
    assert rows(res, "book_generations", "end_reason") == [("GAP",)]
    assert res.counters["rec_idx_hole"] == 1


def test_clock_steps_are_recorded_within_an_incarnation_only():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "1.00")], no=[]))
    t.add(T.KIND_WS_FRAME, delta(1, 2, A, "yes", "0.5000", "1.00"), dt=5_000_000_000)   # wall AND mono +5s: fine
    t.wall -= 10_000_000_000                                                              # wall steps back 10s
    t.ws(delta(1, 3, A, "yes", "0.5000", "1.00"), dt=1_000_000)
    t.wall += 60_000_000_000                                                              # wall jumps +60s
    t.ws(delta(1, 4, A, "yes", "0.5000", "1.00"), dt=1_000_000)
    t.new_segment(inc=INC2)                                                               # mono restarts: no step
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"), conn=2)
    res = R.replay(t.items, [A])
    steps = [json.loads(r["detail_json"])["kind"] for r in tbl(res, "quality_events") if r["ev"] == "CLOCK_STEP"]
    assert steps == ["WALL_BACKWARD", "WALL_JUMP"]
    assert any(r["ev"] == "INCARNATION_CHANGE" for r in tbl(res, "quality_events"))


# ------------------------------------------------------------------ collector quality records


def test_collector_quality_rows_are_carried_and_drive_only_what_they_name():
    t = Tape()
    _two_market_base(t)
    t.quality("MARKET_QUARANTINE", ticker=A, why="negative qty")
    t.quality("DROPPED_BACKPRESSURE", n=3)
    t.quality("MARKET_QUARANTINE", ticker="KXNBAGAME-26OCT06OTHER-OTH")        # other game: ignored
    t.ws(delta(1, 3, B, "no", "0.5000", "1.00"))
    res = R.replay(t.items, [A, B])
    q = rows(res, "quality_events", "rec_idx", "ev", "ticker", "source")
    assert q == [(2, "MARKET_QUARANTINE", A, "collector"), (3, "DROPPED_BACKPRESSURE", None, "collector")]
    assert json.loads(tbl(res, "quality_events")[0]["detail_json"]) == {"ticker": A, "why": "negative qty"}
    g = {r[0]: r[1] for r in rows(res, "book_generations", "ticker", "end_reason")}
    assert g == {A: "CORRUPTION", B: "END_OF_DATA"}
    assert rows(res, "deltas", "applied")[-1] == (True,)             # B kept applying deltas
    t2 = Tape()
    _two_market_base(t2)
    t2.quality("PROCESS_RESTART")
    res2 = R.replay(t2.items, [A, B])
    assert {r[1] for r in rows(res2, "book_generations", "ticker", "end_reason")} == {"DISCONNECT"}


# ------------------------------------------------------------------ trades / ticker / lifecycle / REST


def test_trade_parsing_variants_keep_raw_json():
    t = Tape()
    t.ws(trade(5, A, trade_id="t1", yes_price_dollars="0.5500", no_price_dollars="0.4500",
               count_fp="12.50", taker_side="yes", ts_ms=1_700_000_000_123, is_block_trade=False))
    t.ws(trade(5, A, trade_id="t2", yes_price=55, no_price=45, count=3, taker_side="no", ts=1_700_000_001))
    t.ws(trade(5, A, trade_id="t3", yes_price_dollars=0.56, count=2, taker_side="no", side="buy",
               is_block_trade=True))
    t.ws(trade(5, A, trade_id="t4", yes_price_dollars="0.55555", count=1))         # lost precision -> null + row
    t.ws(trade(5, "KXNBAGAME-26OCT06OTHER-OTH", trade_id="x", yes_price=1, count=1))
    res = R.replay(t.items, [A])
    cols = ("trade_id", "yes_price_e4", "no_price_e4", "count_h", "taker_side", "side_raw", "is_block_trade",
            "src_ts_ms", "source", "sid", "seq")
    got = rows(res, "trades", *cols)
    assert got == [
        ("t1", 5500, 4500, 1250, "yes", None, False, 1_700_000_000_123, "ws", 5, None),
        ("t2", 5500, 4500, 300, "no", None, None, 1_700_000_001_000, "ws", 5, None),
        ("t3", 5600, None, 200, "no", "buy", True, None, "ws", 5, None),
        ("t4", None, None, 100, None, None, None, None, "ws", 5, None)]
    raw = tbl(res, "trades")
    assert json.loads(raw[0]["raw_msg_json"])["count_fp"] == "12.50"
    assert '"yes_price_dollars":0.56' in raw[2]["raw_msg_json"]            # JSON number kept exactly
    assert [r["ev"] for r in tbl(res, "quality_events")] == ["MALFORMED_FRAME"]
    assert [r["item_idx"] for r in raw] == [0, 0, 0, 0]


def test_only_trade_frames_on_an_orderbook_sid_are_sequenced():
    """A typed frame that carries seq is sequenced only on an orderbook sid; on its own channel sid it is not."""
    own = Tape()
    for seq in (1, 1, 4):                                       # own sid: duplicates and holes are not judged
        own.ws({"type": "trade", "sid": 5, "seq": seq, "msg": {"market_ticker": A, "trade_id": f"x{seq}", "yes_price": 50, "count": 1}})
    res = R.replay(own.items, [A])
    assert rows(res, "trades", "trade_id", "seq") == [("x1", 1), ("x1", 1), ("x4", 4)]
    assert tbl(res, "quality_events") == [] and res.counters.get("seq_gap", 0) == 0
    shared = Tape()
    shared.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    shared.ws({"type": "trade", "sid": 1, "seq": 2, "msg": {"market_ticker": A, "trade_id": "a", "yes_price": 50, "count": 1}})
    shared.ws({"type": "trade", "sid": 1, "seq": 2, "msg": {"market_ticker": A, "trade_id": "a", "yes_price": 50, "count": 1}})
    shared.ws({"type": "trade", "sid": 1, "seq": 5, "msg": {"market_ticker": A, "trade_id": "b", "yes_price": 51, "count": 1}})
    res = R.replay(shared.items, [A])
    assert rows(res, "trades", "trade_id", "seq") == [("a", 2), ("b", 5)]          # duplicate dropped
    assert [r[1] for r in rows(res, "quality_events", "rec_idx", "ev")] == ["DUPLICATE_FRAME", "SEQ_GAP"]
    assert rows(res, "book_generations", "end_reason") == [("GAP",)]               # a gap on the orderbook sid ends the book


def test_ok_replies_consume_a_sequence_number_but_other_replies_never_take_part():
    """Real-venue behaviour (Kalshi demo, 2026-10-06): an ``ok`` reply to update_subscription carries sid+seq and
    CONSUMES a seq on the subscription, so it must be sequenced (no phantom gap after it). ``subscribed``
    (no seq) and ``error`` frames still never take part."""
    t = Tape()
    t.ws({"type": "ok", "id": 6, "sid": 1, "seq": 1, "msg": {"market_tickers": [A]}})   # before any orderbook frame
    t.ws(snap(1, 2, A, yes=[("0.5000", "10.00")], no=[]))                              # first sequenced: baseline 2
    t.ws({"type": "subscribed", "id": 8, "sid": 1, "seq": 100, "msg": {"channel": "orderbook_delta", "sid": 1}})
    t.ws({"type": "error", "id": 9, "sid": 1, "seq": 1, "msg": {"code": 3, "msg": "x"}})
    t.ws(delta(1, 3, A, "yes", "0.5000", "1.00"))
    t.ws({"type": "ok", "id": 10, "sid": 1, "seq": 4, "msg": {}})                      # consumes seq 4
    t.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))
    res = R.replay(t.items, [A])
    assert res.counters.get("seq_gap", 0) == res.counters.get("seq_duplicate", 0) == res.counters.get("seq_reorder", 0) == 0
    assert rows(res, "deltas", "applied") == [(True,), (True,)] and top(res)[-1][3:5] == (5000, 1200)
    assert [r[1] for r in rows(res, "quality_events", "rec_idx", "ev")] == ["WS_ERROR"]
    assert rows(res, "book_generations", "end_reason", "completeness") == [("END_OF_DATA", "EXACT_COMPLETE")]


def test_an_ok_that_skips_a_sequence_number_is_a_gap_and_a_missing_ok_seq_is_too():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws({"type": "ok", "id": 10, "sid": 1, "seq": 3, "msg": {}})                      # seq 2 never arrived
    res = R.replay(t.items, [A])
    assert res.counters.get("seq_gap", 0) == 1
    t2 = Tape()
    t2.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t2.ws(delta(1, 3, A, "yes", "0.5000", "1.00"))                                     # an ok (seq 2) was lost
    assert R.replay(t2.items, [A]).counters.get("seq_gap", 0) == 1


def test_ticker_updates_and_lifecycle_status():
    t = Tape()
    t.ws({"type": "ticker", "sid": 3, "msg": {"market_ticker": A, "price": 55, "yes_bid_dollars": "0.5400",
                                              "yes_ask": 56, "volume": 1000, "open_interest_fp": "250.00",
                                              "ts": 1_700_000_000}})
    t.ws({"type": "market_lifecycle_v2", "sid": 4, "msg": {"market_ticker": A, "event_type": "determined",
                                                           "result": "yes"}})
    t.ws({"type": "market_lifecycle_v2", "sid": 4, "msg": {"market_ticker": B, "event_type": "settled",
                                                           "status": "settled", "result": "no"}})
    res = R.replay(t.items, [A, B])
    assert rows(res, "ticker_updates", "price_e4", "yes_bid_e4", "yes_ask_e4", "volume_h", "open_interest_h",
                "src_ts_ms") == [(5500, 5400, 5600, 100000, 25000, 1_700_000_000_000)]
    assert rows(res, "status", "ticker", "source", "event_type", "status", "result") == [
        (A, "ws_lifecycle", "determined", None, "yes"), (B, "ws_lifecycle", "settled", "settled", "no")]


def _ob_body(yes, no):
    return {"orderbook_fp": {"yes_dollars": [list(x) for x in yes], "no_dollars": [list(x) for x in no]}}


def test_rest_orderbook_reconciliation_match_mismatch_and_changed_during_request():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "7.00")]))
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))
    url = "https://api.elections.kalshi.com/trade-api/v2/markets/%s/orderbook" % A
    # 1. REST agrees with the replayed book (best bid 0.50 x 11.00, best NO 0.40 x 7.00)
    t.http(url, _ob_body([("0.4900", "3.00"), ("0.5000", "11.00")], [("0.4000", "7.00")]),
           req_start_wall_ns=t.wall)
    # 2. REST disagrees and the book did NOT change during the request: a possible defect
    t.http(url, _ob_body([("0.5000", "9.00")], [("0.4000", "7.00")]), req_start_wall_ns=t.wall + 1)
    # 3. REST disagrees but a WS delta landed after the request started: not a defect
    start = t.wall + 1
    t.ws(delta(1, 3, A, "yes", "0.5000", "1.00"))
    t.http(url, _ob_body([("0.5000", "11.00")], [("0.4000", "7.00")]), req_start_wall_ns=start)
    # 4. unknown shape: only the body hash is recorded
    t.http(url, {"something": "else"})
    # 5. HTTP error
    t.http(url, b"", status=503)
    res = R.replay(t.items, [A])
    rb = tbl(res, "rest_books")
    assert [(r["matches_replay"], r["parse_ok"], r["http_status"]) for r in rb] == [
        (True, True, 200), (False, True, 200), (False, True, 200), (None, False, 200), (None, False, 503)]
    assert (rb[0]["best_bid_e4"], rb[0]["bid_qty_h"], rb[0]["best_ask_e4"], rb[0]["ask_qty_h"],
            rb[0]["levels_yes"], rb[0]["levels_no"]) == (5000, 1100, 6000, 700, 2, 1)
    assert len(rb[0]["body_sha256"]) == 64 and rb[3]["best_bid_e4"] is None
    mm = [json.loads(r["detail_json"]) for r in tbl(res, "quality_events") if r["ev"] == "REST_RECONCILE_MISMATCH"]
    assert [m["replayed_book_changed_during_request"] for m in mm] == [False, True]
    assert "possible defect" in mm[0]["explanation"] and "not a defect" in mm[1]["explanation"]


def test_rest_trades_and_market_status_are_normalized_and_deduped():
    t = Tape()
    base = "https://api.elections.kalshi.com/trade-api/v2"
    body = {"trades": [
        {"trade_id": "r1", "ticker": A, "count": 4, "yes_price": 61, "no_price": 39, "taker_side": "yes",
         "created_time": "2026-10-06T23:10:00.123456Z"},
        {"trade_id": "r2", "ticker": B, "count": 1, "yes_price_dollars": "0.3900", "taker_side": "no",
         "created_time": "2026-10-06T23:11:00Z"},
        {"trade_id": "r3", "ticker": "KXNBAGAME-26OCT06OTHER-OTH", "count": 1, "yes_price": 1}]}
    t.http(base + "/markets/trades?ticker=" + A, body)
    t.http(base + "/markets/trades?ticker=" + A, body)               # same trades again: deduped
    t.http(base + "/markets/" + A, {"market": {"ticker": A, "status": "finalized", "result": "yes"}})
    t.http(base + "/markets?event_ticker=KXNBAGAME-26OCT06MIATOR",
           {"markets": [{"ticker": A, "status": "active", "result": ""}, {"ticker": B, "status": "active"}]})
    res = R.replay(t.items, [A, B])
    from datetime import datetime, timezone
    t1 = int(datetime(2026, 10, 6, 23, 10, 0, tzinfo=timezone.utc).timestamp()) * 1000 + 123   # .123456 -> ms
    t2 = int(datetime(2026, 10, 6, 23, 11, 0, tzinfo=timezone.utc).timestamp()) * 1000
    assert rows(res, "trades", "source", "ticker", "trade_id", "yes_price_e4", "no_price_e4", "count_h",
                "taker_side", "src_ts_ms", "item_idx") == [
        ("rest", A, "r1", 6100, 3900, 400, "yes", t1, 0),
        ("rest", B, "r2", 3900, None, 100, "no", t2, 1)]
    assert res.counters["rest_trades_deduped"] == 2
    assert rows(res, "status", "ticker", "source", "status", "result") == [
        (A, "rest_market", "finalized", "yes"), (A, "rest_market", "active", ""), (B, "rest_market", "active", None)]


def test_unknown_frame_types_and_non_json_frames_are_counted_not_fatal():
    t = Tape()
    t.ws({"type": "mystery", "sid": 1, "msg": {}})
    t.add(T.KIND_WS_FRAME, b"\xff\xfe not json")
    t.ws(snap(1, 1, A, yes=[("0.5000", "1.00")], no=[]))
    res = R.replay(t.items, [A])
    assert res.counters["unclassified_mystery"] == 1
    assert rows(res, "quality_events", "ev", "ticker") == [("MALFORMED_FRAME", None)]
    assert rows(res, "book_generations", "gen") == [(1,)]


# ------------------------------------------------------------------ determinism and properties


def test_replay_is_deterministic_across_runs():
    rng = random.Random(1)
    t = _random_tape(rng, 400)
    h1 = R.replay(t.items, [A, B]).replay_hash
    h2 = R.replay(list(t.items), [A, B]).replay_hash
    assert h1 == h2 and len(h1) == 64


def _random_tape(rng, n, gap_p=0.01, dup_p=0.01, neg_p=0.02, snap_p=0.02):
    """Random multi-market frames (A and C share sid 1, B is on sid 2) for the property tests."""
    t = Tape()
    seq = {1: 0, 2: 0}
    where = {A: 1, B: 2, "C": 1}
    tick = {A: A, B: B, "C": "KXNBAGAME-26OCT06XXXYYY-XXX"}

    def nxt(sid):
        seq[sid] += 1
        return seq[sid]

    for key in (A, B, "C"):
        sid = where[key]
        t.ws(snap(sid, nxt(sid), tick[key], yes=[("0.5000", "20.00")], no=[("0.4000", "20.00")]))
    for _ in range(n):
        key = rng.choice([A, B, "C"])
        sid = where[key]
        r = rng.random()
        if r < snap_p:
            yes = [(f"0.{rng.randrange(40, 60):02d}00", f"{rng.randrange(1, 30)}.00") for _ in range(rng.randrange(0, 4))]
            yes = list({p: (p, q) for p, q in yes}.values())
            no = list({p: (p, q) for p, q in [(f"0.{rng.randrange(35, 55):02d}00", f"{rng.randrange(1, 30)}.00")
                                                for _ in range(rng.randrange(0, 4))]}.values())
            t.ws(snap(sid, nxt(sid), tick[key], yes=yes, no=no))
            continue
        side = rng.choice(["yes", "no"])
        price = f"0.{rng.randrange(40, 60):02d}00"
        qty = rng.randrange(1, 15)
        sign = -1 if rng.random() < 0.45 else 1
        if rng.random() < neg_p:
            qty += 40
            sign = -1
        s = nxt(sid)
        if rng.random() < gap_p:
            s = nxt(sid)                       # skip one seq
        f = delta(sid, s, tick[key], side, price, f"{sign * qty}.00")
        t.ws(f)
        if rng.random() < dup_p:
            t.ws(f)                            # exact duplicate
    return t


def _naive_model(items, tracked):
    """Independent dict-based model of replay_v1 rules; returns per-rec {ticker: (trust, top tuple)}."""
    last: dict[tuple, int] = {}
    on_sid: dict[tuple, set] = {}
    books: dict[str, dict] = {}
    out = []
    for hdr, rec in items:
        f = json.loads(rec.payload)
        msg = f["msg"]
        tk, sid, seq = msg["market_ticker"], f["sid"], f["seq"]
        key = (rec.conn_gen, sid)
        if key not in last:
            st = "OK"
            last[key] = seq
        elif seq == last[key] + 1:
            st = "OK"
            last[key] = seq
        elif seq == last[key]:
            st = "DUP"
        elif seq < last[key]:
            st = "REORDER"
        else:
            st = "GAP"
            last[key] = seq
        on_sid.setdefault(key, set()).add(tk)
        if st in ("REORDER", "GAP"):
            for x in on_sid[key]:
                if x in books:
                    books[x]["state"] = "NONE"
        if st in ("DUP", "REORDER"):
            pass
        elif f["type"] == "orderbook_snapshot":
            def lv(k):
                return {int(round(float(p) * 10000)): int(round(float(q) * 100)) for p, q in msg.get(k, []) if float(q) > 0}
            books[tk] = {"yes": lv("yes_dollars_fp"), "no": lv("no_dollars_fp"), "state": "TRUSTED"}
        else:
            b = books.get(tk)
            if b is not None and b["state"] == "TRUSTED":
                side = b[msg["side"]]
                p = int(round(float(msg["price_dollars"]) * 10000))
                d = int(round(float(msg["delta_fp"]) * 100))
                nv = side.get(p, 0) + d
                if nv < 0:
                    b["state"] = "NONE"
                else:
                    if nv == 0:
                        side.pop(p, None)
                    else:
                        side[p] = nv
        snapshot = {}
        for x, b in books.items():
            if x not in tracked:
                continue
            yes, no = b["yes"], b["no"]
            bb = max(yes) if yes else None
            na = max(no) if no else None
            snapshot[x] = (b["state"], bb, yes[bb] if yes else None,
                           10000 - na if na is not None else None, no[na] if no else None)
        out.append(snapshot)
    return out


@pytest.mark.parametrize("seed", range(8))
def test_random_streams_equal_an_independent_naive_book_at_every_step(seed):
    rng = random.Random(seed)
    t = _random_tape(rng, 600, gap_p=0.02, dup_p=0.02, neg_p=0.03, snap_p=0.03)
    tracked = {A, B}
    res = R.replay(t.items, tracked)
    model = _naive_model(t.items, tracked)
    topb = tbl(res, "topbook")
    cursor = {A: None, B: None}
    k = 0
    saw_uncertain = False
    for i, expect in enumerate(model):
        while k < len(topb) and topb[k]["rec_idx"] <= i:
            cursor[topb[k]["ticker"]] = topb[k]
            k += 1
        for tk, (state, bb, bq, ba, aq) in expect.items():
            row = cursor[tk]
            assert row is not None, (seed, i, tk)
            if state == "TRUSTED":
                assert row["trust"] == "TRUSTED", (seed, i, tk)
                assert (row["best_bid_e4"], row["bid_qty_h"], row["best_ask_e4"], row["ask_qty_h"]) == (
                    bb, bq, ba, aq), (seed, i, tk)
            else:
                assert row["trust"] == "UNCERTAIN", (seed, i, tk)
                saw_uncertain = True
    # applied-delta flags agree with the model's own bookkeeping
    assert res.counters["delta_applied"] + res.counters.get("delta_rejected", 0) == res.tables["deltas"].num_rows
    assert saw_uncertain, "stream was meant to exercise the UNCERTAIN path"
    gens = tbl(res, "book_generations")
    for tk in (A, B):
        g = [x for x in gens if x["ticker"] == tk]
        assert [x["gen"] for x in g] == list(range(1, len(g) + 1))
        for a, b in zip(g, g[1:]):
            assert a["end_rec_idx"] <= b["start_rec_idx"]


def test_incremental_replayer_equals_one_shot_replay():
    rng = random.Random(3)
    t = _random_tape(rng, 300)
    r = R.Replayer([A, B])
    for h, rec in t.items:
        r.feed(h, rec)
    assert r.finish().replay_hash == R.replay(t.items, [A, B]).replay_hash


def test_tables_have_exact_declared_schemas_and_sort_order():
    rng = random.Random(5)
    t = _random_tape(rng, 200)
    res = R.replay(t.items, [A, B])
    for name in TB.REPLAY_TABLE_NAMES:
        tab = res.tables[name]
        assert tab.schema.equals(TB.schema_of(name), check_metadata=False), name
        key = TB.TABLES[name].sort_key
        keys = [tuple(r[k] for k in key) for r in tab.to_pylist()]
        assert keys == sorted(keys), name
    assert set(res.table_hashes()) == set(TB.REPLAY_TABLE_NAMES)


# ------------------------------------------------------------------ writing real tapes (used by other tests)


class FakeClock:
    def __init__(self, wall_ns: int = WALL0, step: int = 1_000_000):
        self.wall, self.mono, self.step = wall_ns, 1_000, step

    def __call__(self):
        self.wall += self.step
        self.mono += self.step
        return self.wall, self.mono


def tape_writer(root, clock=None, inc=INC1, **kw):
    return T.TapeWriter(root, T.STREAM_KALSHI, market_of=T.market_of_ws_frame, clock=clock or FakeClock(),
                        block_interval_s=0.0, incarnation_id=inc, boot_id=bytes(16), **kw)


def test_replay_over_real_segments_with_rotation_and_restart(tmp_path):
    clock = FakeClock()
    w = tape_writer(tmp_path, clock, rotate_s=0.0)
    w.new_connection()
    w.append(T.KIND_WS_FRAME, json.dumps(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[])).encode())
    for i in range(2, 12):
        w.append(T.KIND_WS_FRAME, json.dumps(delta(1, i, A, "yes", "0.5000", "1.00")).encode())
    w.close()
    w2 = tape_writer(tmp_path, clock, inc=INC2)          # restart: new incarnation, writer recovers rec_idx
    w2.new_connection()
    w2.append(T.KIND_WS_FRAME, json.dumps(snap(1, 1, A, yes=[("0.5000", "40.00")], no=[])).encode())
    w2.append(T.KIND_WS_FRAME, json.dumps(delta(1, 2, A, "yes", "0.5000", "1.00")).encode())
    w2.close()
    segs = T.list_segments(tmp_path / "tape" / "kalshi")
    assert len(segs) > 3
    res = R.replay(T.iter_records(segs), [A])
    assert res.counters.get("rec_idx_hole", 0) == 0 and res.counters.get("seq_gap", 0) == 0
    g = rows(res, "book_generations", "gen", "start_reason", "end_reason", "completeness", "n_deltas_applied")
    assert g == [(1, "SUBSCRIBE", "DISCONNECT", "EXACT_COMPLETE", 10),
                 (2, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC", 1)]
    assert top(res)[-1][3:5] == (5000, 4100)
    incs = {r[0] for r in rows(res, "topbook", "incarnation")}
    assert incs == {INC1.hex(), INC2.hex()}


def test_fast_and_general_number_parsers_agree_on_random_strings():
    rng = random.Random(99)
    alphabet = "0123456789.-+ e٣"
    cases = ["0.5000", "-1.00", "1.", ".5", "00.50", "0.50", "  1.00", "1.00  ", "0.", "-", "-.", "9223372036854775807.00",
             "92233720368547758.07", "92233720368547758.08", "1.0e2", "１.００"]
    cases += ["".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 9))) for _ in range(4000)]
    cases += [f"{rng.randrange(0, 10**rng.randrange(1, 20))}.{rng.randrange(0, 10**4):04d}" for _ in range(500)]
    for scale in (0, 2, 4):
        for raw in cases:
            try:
                want = ("ok", R._parse_fp_general(raw, scale))
            except ValueError:
                want = ("err", None)
            try:
                got = ("ok", R.parse_fp(raw, scale))
            except ValueError:
                got = ("err", None)
            assert got == want, (raw, scale, got, want)


def test_decode_json_is_strict_about_trailing_data_but_not_trailing_whitespace():
    assert R._decode_json('{"a":1}') == {"a": 1}
    assert R._decode_json('{"a":1}  \n') == {"a": 1}
    assert R._decode_json('  {"a":1}') == {"a": 1}
    with pytest.raises(ValueError):
        R._decode_json('{"a":1} x')
    with pytest.raises(ValueError):
        R._decode_json('{"a":')


def test_gap_revealed_by_a_snapshot_applies_that_snapshot_and_leaves_other_markets_uncertain():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "7.00")]))        # r0
    t.ws(snap(1, 2, B, yes=[("0.4000", "7.00")], no=[("0.5000", "10.00")]))        # r1
    t.ws(snap(1, 4, A, yes=[("0.5200", "3.00")], no=[]))                           # r2: seq 3 lost, frame is A's snapshot
    t.ws(delta(1, 5, B, "yes", "0.4000", "1.00"))                                  # r3: B is still uncertain
    res = R.replay(t.items, [A, B])
    assert rows(res, "book_generations", "ticker", "gen", "start_rec_idx", "end_rec_idx", "start_reason", "end_reason") == [
        (A, 1, 0, 2, "SUBSCRIBE", "GAP"), (A, 2, 2, 3, "RESYNC", "END_OF_DATA"), (B, 1, 1, 2, "SUBSCRIBE", "GAP")]
    assert rows(res, "deltas", "rec_idx", "ticker", "applied", "reject_reason") == [(3, B, False, "QUARANTINED")]
    # at rec 2 market A has both its GAP end row and its new generation row, in that order
    assert [(r[0], r[1], r[2], r[9]) for r in top(res) if r[0] == 2] == [
        (2, A, 1, "UNCERTAIN"), (2, A, 2, "TRUSTED"), (2, B, 1, "UNCERTAIN")]
    assert rows(res, "quality_events", "rec_idx", "ev", "ticker") == [(2, "SEQ_GAP", A), (2, "SEQ_GAP", B)]


def test_unsubscribed_and_error_frames_and_tickerless_corruption():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(snap(2, 1, B, yes=[("0.4000", "10.00")], no=[]))
    t.ws({"type": "error", "id": 5, "msg": {"code": 6, "msg": "Already subscribed"}})
    t.ws({"type": "subscribed", "id": 1, "msg": {"channel": "orderbook_delta", "sid": 2}})
    t.ws({"type": "unsubscribed", "sid": 1})                                      # only A's feed ends
    res = R.replay(t.items, [A, B])
    ends = {r[0]: r[1] for r in rows(res, "book_generations", "ticker", "end_reason")}
    assert ends == {A: "DISCONNECT", B: "END_OF_DATA"}
    q = rows(res, "quality_events", "rec_idx", "ev", "ticker")
    assert q == [(2, "WS_ERROR", None), (4, "WS_UNSUBSCRIBED", None)]
    assert json.loads(tbl(res, "quality_events")[0]["detail_json"]) == {"msg": {"code": 6, "msg": "Already subscribed"}}
    t2 = Tape()
    t2.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t2.ws(snap(2, 1, B, yes=[("0.4000", "10.00")], no=[]))
    t2.quality("BOOK_CORRUPTION")                                                 # no ticker: conservatively all markets
    res2 = R.replay(t2.items, [A, B])
    assert {r[1] for r in rows(res2, "book_generations", "ticker", "end_reason")} == {"CORRUPTION"}


def test_lifecycle_frames_on_their_own_sid_are_not_sequenced():
    t = Tape()
    f = {"type": "market_lifecycle_v2", "sid": 4, "seq": 1, "msg": {"market_ticker": A, "event_type": "determined", "result": "yes"}}
    t.ws(f)
    t.ws(f)                                       # same seq again, own channel sid: kept, not judged
    res = R.replay(t.items, [A])
    assert rows(res, "status", "event_type", "result") == [("determined", "yes")] * 2
    assert tbl(res, "quality_events") == []


def test_collector_quality_payload_numbers_survive_exactly():
    t = Tape()
    t.add(T.KIND_QUALITY, b'{"ev":"DISK_LOW","free_gb":12.50,"free_bytes":13421772800,"nested":{"x":[1,2.250,"s"]}}')
    res = R.replay(t.items, None)
    d = tbl(res, "quality_events")[0]["detail_json"]
    assert d == '{"free_bytes":13421772800,"free_gb":12.50,"nested":{"x":[1,2.250,"s"]}}'


# ------------------------------------------------------------------ collector-facing contract (relay items)


def test_strict_decimals_in_book_frames_refuse_extra_zero_decimals():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.500000", "10.00")], no=[]))                        # level price with 6 decimals
    t.ws(snap(1, 2, B, yes=[("0.5000", "10.000")], no=[]))                         # quantity with 3 decimals
    t.ws(snap(1, 3, A, yes=[("0.5000", "10.00")], no=[]))                          # fine
    t.ws(delta(1, 4, A, "yes", "0.600000", "1.00"))                                # delta price with trailing zeros
    t.ws(snap(1, 5, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(delta(1, 6, A, "yes", "0.5000", "1.000"))                                 # delta qty with trailing zero
    res = R.replay(t.items, [A, B])
    assert [r[1:] for r in rows(res, "quality_events", "rec_idx", "ev", "ticker")] == [
        ("MALFORMED_FRAME", A), ("MALFORMED_FRAME", B), ("MALFORMED_FRAME", A), ("MALFORMED_FRAME", A)]
    assert rows(res, "deltas", "applied", "reject_reason", "price_raw", "delta_raw") == [
        (False, "MALFORMED", "0.600000", "1.00"), (False, "MALFORMED", "0.5000", "1.000")]
    assert [(r[0], r[1]) for r in rows(res, "book_generations", "ticker", "gen")] == [(A, 1), (A, 2)]


def test_every_collector_quality_record_is_carried_whatever_its_name():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t.ws(snap(1, 2, B, yes=[("0.4000", "10.00")], no=[]))
    t.quality("SEGMENT_UNREADABLE", path="tape/kalshi/2026-10-06/seg_00000007.mkt", error="bad block")
    t.quality("REGISTRY_UNREADABLE", file="registry/games/2026-10-06.json")
    t.quality("WS_ERROR", code=6, msg="Already subscribed")
    t.quality("CLOCK_STEP", kind="wall_backward", delta_ns=-5)
    t.quality("STALE_FEED", market=A, silent_s=612.5, why="no first snapshot")
    t.add(T.KIND_QUALITY, b'{"ev":"TOTALLY_NEW_EVENT_NAME","x":[1,2.50,"s"]}')           # raw: 2.50 must stay 2.50
    t.quality("RESYNC_REQUESTED", tickers=[A, "KXNBAGAME-26OCT06XXXYYY-XXX"])
    t.quality("STALE_FEED", market="KXNBAGAME-26OCT06XXXYYY-XXX")                   # another game: left out
    t.add(T.KIND_QUALITY, b"\xff not json")
    t.add(T.KIND_QUALITY, b'{"no_ev": 1}')
    t.quality("PROCESS_RESTART", pid=4242, reason="launchd", boot_id="abc")          # extra fields kept; ends generations
    res = R.replay(t.items, [A, B])
    col = [(r["ev"], r["ticker"]) for r in tbl(res, "quality_events") if r["source"] == "collector"]
    assert col == [("SEGMENT_UNREADABLE", None), ("REGISTRY_UNREADABLE", None), ("WS_ERROR", None),
                   ("CLOCK_STEP", None), ("STALE_FEED", A), ("TOTALLY_NEW_EVENT_NAME", None),
                   ("RESYNC_REQUESTED", None),            # tickers only listed: connection-level row
                   ("UNPARSEABLE_QUALITY", None), ("UNPARSEABLE_QUALITY", None), ("PROCESS_RESTART", None)]
    got = {r["ev"]: r for r in tbl(res, "quality_events")}
    assert json.loads(got["STALE_FEED"]["detail_json"]) == {"market": A, "silent_s": 612.5, "why": "no first snapshot"}
    assert got["STALE_FEED"]["detail_json"] == '{"market":"%s","silent_s":612.5,"why":"no first snapshot"}' % A
    assert got["TOTALLY_NEW_EVENT_NAME"]["detail_json"] == '{"x":[1,2.50,"s"]}'
    assert got["PROCESS_RESTART"]["detail_json"] == '{"boot_id":"abc","pid":4242,"reason":"launchd"}'
    assert got["PROCESS_RESTART"]["source"] == "collector"
    unparse = [r for r in tbl(res, "quality_events") if r["ev"] == "UNPARSEABLE_QUALITY"]
    assert len(unparse) == 2 and all(r["source"] == "collector" for r in unparse)
    assert not any(r["ticker"] == "KXNBAGAME-26OCT06XXXYYY-XXX" for r in tbl(res, "quality_events"))
    assert [r["end_reason"] for r in tbl(res, "book_generations")] == ["DISCONNECT", "DISCONNECT"]     # only the restart ended them
    assert res.counters["q_collector"] == 8


def test_all_ws_ctl_event_names():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    for name in ("ping", "pong", "ack", "sent", "caffeinate"):                      # bookkeeping only
        t.add(T.KIND_WS_CTL, {"ev": name, "id": 1, "cmd": {"cmd": "subscribe", "params": {"channels": ["orderbook_delta"]}}})
    t.add(T.KIND_WS_CTL, {"ev": "sid_inferred", "sid": 9, "guess": True})            # row, no effect
    t.add(T.KIND_WS_CTL, {"ev": "read_error", "error": "ConnectionReset"})           # row, no effect
    t.ws(delta(1, 2, A, "yes", "0.5000", "1.00"))
    assert R.replay(t.items, [A]).tables["book_generations"].to_pylist()[0]["end_reason"] == "END_OF_DATA"
    t.add(T.KIND_WS_CTL, {"ev": "close_socket", "code": 1006})                       # connection boundary
    t.add(T.KIND_WS_CTL, {"ev": "connect", "url": "wss://x/trade-api/ws/v2"}, conn=2)
    t.ws(snap(7, 1, A, yes=[("0.5000", "20.00")], no=[]), conn=2)
    t.add(T.KIND_WS_CTL, {"ev": "collector_start", "pid": 1}, conn=2)                # new process: no socket continuity
    t.add(T.KIND_WS_CTL, {"ev": "connect"}, conn=3)
    t.ws(snap(3, 1, A, yes=[("0.5000", "30.00")], no=[]), conn=3)
    t.add(T.KIND_WS_CTL, {"ev": "writer_recovered", "torn": True}, conn=3)
    res = R.replay(t.items, [A])
    evs = [(r["rec_idx"], r["ev"]) for r in tbl(res, "quality_events")]
    assert evs == [(6, "WS_SID_INFERRED"), (7, "WS_CTL_ERROR"), (9, "WS_DISCONNECT"), (10, "CONN_GEN_CHANGE"),
                   (10, "WS_CONNECT"), (12, "COLLECTOR_START"), (13, "CONN_GEN_CHANGE"), (13, "WS_CONNECT"),
                   (15, "WRITER_RECOVERED")]
    q = {r["ev"]: json.loads(r["detail_json"]) for r in tbl(res, "quality_events")}
    assert q["WS_SID_INFERRED"] == {"ctl": "sid_inferred", "guess": True, "sid": 9}
    assert q["WS_DISCONNECT"] == {"code": 1006, "ctl": "close_socket"}
    assert rows(res, "book_generations", "gen", "start_reason", "end_reason", "end_rec_idx") == [
        (1, "SUBSCRIBE", "DISCONNECT", 9), (2, "RESYNC", "DISCONNECT", 12), (3, "RESYNC", "DISCONNECT", 15)]
    assert res.counters["ctl_ping"] == 1 and res.counters["ctl_sent"] == 1


def test_checkpoint_records_create_no_rows_and_keep_their_chain():
    base = Tape()
    base.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "5.00")]))
    base.ws(delta(1, 2, A, "yes", "0.5100", "1.00"))
    plain = R.replay(base.items, [A])
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "5.00")]))
    t.add(T.KIND_CHECKPOINT, {"chain": "ab" * 32, "n_records": 1, "seg": 1})
    t.add(T.KIND_CHECKPOINT, {"chain": "cd" * 32, "n_records": 2, "seg": 1}, dt=3_000_000_000)   # idle: 3 s apart
    t.add(T.KIND_CHECKPOINT, b"not json at all")                                    # tolerated, no exception
    t.ws(delta(1, 2, A, "yes", "0.5100", "1.00"))
    res = R.replay(t.items, [A])
    for name in ("snapshots", "deltas", "topbook", "book_generations", "quality_events", "trades", "status"):
        assert res.tables[name].num_rows == plain.tables[name].num_rows, name
    assert tbl(res, "quality_events") == []
    assert res.last_checkpoint == {"rec_idx": 2, "chain": "cd" * 32, "wall_ns": t.items[2][1].wall_ns}
    assert res.counters["kind_CHECKPOINT"] == 3 and res.counters["checkpoint_unparsed"] == 1
    assert plain.last_checkpoint is None


def test_gaps_caused_by_dropped_backpressure_are_labelled_but_stay_gap_containing():
    t = Tape()
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[("0.4000", "5.00")]))              # r0
    t.ws(snap(1, 2, B, yes=[("0.4000", "5.00")], no=[("0.5000", "10.00")]))              # r1
    t.ws(delta(1, 3, A, "yes", "0.5000", "1.00"))                                        # r2
    t.quality("DROPPED_BACKPRESSURE", dropped=3)                                         # r3: three frames never reached the tape
    t.ws(delta(1, 7, A, "yes", "0.5000", "1.00"))                                        # r4: seq 4..6 missing
    t.ws(snap(1, 8, A, yes=[("0.5000", "13.00")], no=[("0.4000", "5.00")]))              # r5 resync
    t.ws(snap(1, 9, B, yes=[("0.4000", "5.00")], no=[("0.5000", "10.00")]))              # r6 resync
    for i in range(80):                                                                  # a later, unrelated, far gap
        t.ws(delta(1, 10 + i, A, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 95, A, "yes", "0.5000", "1.00"))                                       # seq 90..94 missing, no drop record
    res = R.replay(t.items, [A, B])
    gaps = [(r["rec_idx"], r["ticker"], json.loads(r["detail_json"])) for r in tbl(res, "quality_events") if r["ev"] == "SEQ_GAP"]
    assert [(g[0], g[1]) for g in gaps] == [(4, A), (4, B), (87, A), (87, B)]
    for rec, tk, d in gaps[:2]:
        assert d["explained_by"] == "DROPPED_BACKPRESSURE" and d["drop_rec_idx"] == 3 and d["dropped"] == 3
        assert d["missing"] == 3 and d["expected"] == 4 and d["seq"] == 7
    for rec, tk, d in gaps[2:]:
        assert "explained_by" not in d and d["missing"] == 5
    gens = rows(res, "book_generations", "ticker", "gen", "end_reason", "completeness", "end_explained_by")
    assert gens == [(A, 1, "GAP", "GAP_CONTAINING", "DROPPED_BACKPRESSURE"),            # still a gap: the data is lost
                    (A, 2, "GAP", "GAP_CONTAINING", None),
                    (B, 1, "GAP", "GAP_CONTAINING", "DROPPED_BACKPRESSURE"),
                    (B, 2, "GAP", "GAP_CONTAINING", None)]
    assert res.counters["seq_gap_explained_by_drop"] == 2
    # a drop record that comes after the gap frame explains it too
    t2 = Tape()
    t2.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    t2.ws(delta(1, 5, A, "yes", "0.5000", "1.00"))
    t2.quality("DROPPED_BACKPRESSURE", dropped=3)
    q = [json.loads(r["detail_json"]) for r in tbl(R.replay(t2.items, [A]), "quality_events") if r["ev"] == "SEQ_GAP"]
    assert q[0]["explained_by"] == "DROPPED_BACKPRESSURE" and q[0]["drop_rec_idx"] == 2


def test_drop_record_far_from_a_gap_does_not_explain_it():
    t = Tape()
    t.quality("DROPPED_BACKPRESSURE", dropped=1)
    t.ws(snap(1, 1, A, yes=[("0.5000", "10.00")], no=[]))
    for i in range(R.DROP_EXPLAIN_WINDOW + 5):
        t.ws(delta(1, 2 + i, A, "yes", "0.5000", "1.00"))
    t.ws(delta(1, 2 + R.DROP_EXPLAIN_WINDOW + 7, A, "yes", "0.5000", "1.00"))
    res = R.replay(t.items, [A])
    d = [json.loads(r["detail_json"]) for r in tbl(res, "quality_events") if r["ev"] == "SEQ_GAP"][0]
    assert "explained_by" not in d
    assert rows(res, "book_generations", "end_explained_by") == [(None,)]
