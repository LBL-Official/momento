"""Virtual maker (momento_archive/shadow.py): fill classes, queue/credit bounds, ordering, gaps, hand-verified rows.

Every scenario is a few frames on a synthetic tape and every expected number is derived by hand in the comment
next to it. Reminder of the model (schemas/shadow_v1.md): a VIRTUAL buy-YES limit at T cents is placed at
touch + latency; Q0 is the displayed YES-bid quantity at T at placement; only prints where the taker bought NO
qualify; CONSERVATIVE credits no cancels ahead of us, OPTIMISTIC credits every book reduction at T that no print
explains (CENTRAL half of that); a print strictly below T fills for certain. Book levels stay physically valid
(an add behind us before a print larger than the level, no reduction beyond the level).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from momento_archive import compact as C
from momento_archive import parquet_io as P
from momento_archive import replay as R
from momento_archive import shadow as S
from momento_archive import tables as TB
from momento_archive import tape as T
from test_replay import A, B, WALL0, FakeClock, delta, snap, tape_writer, trade
from test_shadow import GAME, NCAAB, Sc, at, prelude, st, states_between

END = 100          # the ESPN final arrives at t=100 s


def finish(sc: Sc, sec: float = END + 5) -> None:
    """A late frame so the data (and the book's verified frontier) outlives the order."""
    sc.delta(B, "yes", "0.1000", "1.00", sec)


def states(end: float = END, **kw):
    return [st(2, "pre", 0, None)] + states_between(10, end - 5, 5, **kw) + [st(end, "post", 4, 0.0)]


def base(q0: str = "5.00", t: float = 30.0, behind: str | None = "1.00") -> Sc:
    """A: bid 80 with Q0 queued at t (ask 82); optionally ``behind`` arrives behind us at t=32 so later prints and
    reductions have a physically valid level to come off."""
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", q0, t)
    if behind:
        sc.delta(A, "yes", "0.8000", behind, t + 2)
    return sc


def run(sc: Sc, st_=None, *, latencies=(0,), thresholds=(80,), end=END, game=GAME, size_h=100, defs=("BID_GE_T",),
        bounds=S.BOUNDS, trades=True, **kw):
    if end is not None:
        finish(sc, end + 5)
    if trades and not sc.has_trade:                      # a game always has some trades; without any, nothing is known
        sc.trade(B, 10, 0.01, "yes", (sc.t.wall - WALL0) / 1e9 + 0.5, tid="filler")
    tabs = sc.tables()
    assert not any(g["end_reason"] == "CORRUPTION" for g in tabs["book_generations"].to_pylist()), \
        "scenario drives a level negative"                  # keep every synthetic book physically valid
    states_ = states(end if end is not None else END) if st_ is None else st_
    ft = S.detect_first_touches(tabs, game, states_, thresholds)
    vm = S.virtual_maker(tabs, ft, states_, game, latencies, bounds, size_h=size_h, **kw)
    rows = [r for r in vm.to_pylist() if r["definition"] in defs]
    return rows, vm, ft, tabs


def fills(r):
    return (r["fill_qty_conservative_h"], r["fill_qty_central_h"], r["fill_qty_optimistic_h"])


def vm0(sc, *a, **kw):
    return run(sc, *a, **kw)[0][0]


# ------------------------------------------------------------------ qualifying prints (golden)

REAL_REST_SHAPE = {"count_fp": "1.00", "is_block_trade": False, "no_price_dollars": "0.0800", "taker_book_side": "bid",
                   "taker_outcome_side": "yes", "taker_side": "yes", "ticker": A, "yes_price_dollars": "0.9200"}


def _row(**kw):
    base_ = {"yes_price_e4": 8000, "no_price_e4": 2000, "count_h": 100, "taker_side": None, "side_raw": None,
             "is_block_trade": None, "raw_msg_json": "{}"}
    base_.update(kw)
    return base_


def test_qualifying_side_golden_shapes():
    """taker_side 'no' = the taker bought NO = sold YES = hit resting YES bids: the only prints that fill a bid."""
    assert S.qualifying_side(_row(taker_side="no")) is True
    assert S.qualifying_side(_row(taker_side="yes")) is False
    assert S.qualifying_side(_row(taker_side="NO ")) is True                       # raw string normalised
    assert S.qualifying_side(_row(taker_side=" Yes")) is False
    # shapes of test_replay.test_trade_parsing_variants_keep_raw_json (taker_side / side_raw / is_block_trade)
    assert S.qualifying_side(_row(taker_side="yes", is_block_trade=False)) is False
    assert S.qualifying_side(_row(taker_side="no", side_raw="buy", is_block_trade=True)) is True    # block: classify_print
    assert S.qualifying_side(_row(taker_side=None, yes_price_e4=None, no_price_e4=None, count_h=100)) is None
    assert S.qualifying_side(_row(taker_side=None, side_raw="buy")) is None        # side_raw alone never decides
    assert S.qualifying_side(_row(taker_side="no", side_raw="yes")) is True        # side_raw never overrides
    assert S.qualifying_side(_row(taker_side="maker")) is None                     # unknown vocabulary
    # the real current Kalshi shape: taker_side + taker_outcome_side (+ taker_book_side) agree
    assert S.qualifying_side(_row(taker_side="yes", raw_msg_json=json.dumps(REAL_REST_SHAPE))) is False
    assert S.qualifying_side(_row(taker_side="no", raw_msg_json=json.dumps({**REAL_REST_SHAPE, "taker_side": "no",
                                                                           "taker_outcome_side": "no"}))) is True
    # taker_side absent: the outcome side stands in; a disagreement makes the print unknown
    assert S.qualifying_side(_row(taker_side=None, raw_msg_json=json.dumps({"taker_outcome_side": "no"}))) is True
    assert S.qualifying_side(_row(taker_side="no", raw_msg_json=json.dumps({"taker_outcome_side": "yes"}))) is None
    # inconsistent yes/no prices: unknown
    assert S.qualifying_side(_row(taker_side="no", yes_price_e4=8000, no_price_e4=2500)) is None
    # a missing or unparseable raw message never raises
    assert S.qualifying_side(_row(taker_side="no", raw_msg_json=None)) is True
    assert S.qualifying_side(_row(taker_side="no", raw_msg_json="{not json taker_outcome_side")) is True


def test_qualifying_side_over_replayed_trade_rows():
    """The golden shapes again, but through the real replay (the columns the shadow code actually reads)."""
    sc = Sc()
    sc.raw_trade(A, 1, trade_id="n", yes_price_dollars="0.8000", no_price_dollars="0.2000", count_fp="1.00",
                 taker_side="no")
    sc.raw_trade(A, 2, trade_id="y", yes_price=80, no_price=20, count=1, taker_side="yes")
    sc.raw_trade(A, 3, trade_id="b", yes_price_dollars="0.8000", count_fp="1.00", taker_side="no", side="buy",
                 is_block_trade=True)
    sc.raw_trade(A, 4, trade_id="u", yes_price_dollars="0.8000", count_fp="1.00")
    sc.raw_trade(A, 5, trade_id="o", yes_price_dollars="0.8000", count_fp="1.00", taker_outcome_side="no")
    got = {r["trade_id"]: (S.qualifying_side(r), S.classify_print(r))
           for r in sc.tables()["trades"].to_pylist()}
    assert got == {"n": (True, S.PRINT_QUALIFYING), "y": (False, S.PRINT_TAKER_YES), "b": (True, S.PRINT_BLOCK),
                   "u": (None, S.PRINT_UNKNOWN), "o": (True, S.PRINT_QUALIFYING)}


def test_classify_print_block_unknown_and_price_from_the_no_side():
    assert S.classify_print(_row(taker_side="no")) == S.PRINT_QUALIFYING
    assert S.classify_print(_row(taker_side="yes")) == S.PRINT_TAKER_YES
    assert S.classify_print(_row(taker_side="no", is_block_trade=True)) == S.PRINT_BLOCK
    assert S.classify_print(_row(taker_side="yes", is_block_trade=True)) == S.PRINT_BLOCK
    assert S.classify_print(_row(taker_side=None)) == S.PRINT_UNKNOWN
    assert S.classify_print(_row(taker_side="no", count_h=None)) == S.PRINT_UNKNOWN
    assert S.classify_print(_row(taker_side="no", yes_price_e4=None, no_price_e4=None)) == S.PRINT_UNKNOWN
    assert S.classify_print(_row(taker_side="no", count_h=0)) == S.PRINT_TAKER_YES              # no quantity: no effect
    assert S.print_yes_price_e4(_row(yes_price_e4=None, no_price_e4=2100)) == 7900
    assert S.classify_print(_row(taker_side="no", yes_price_e4=None, no_price_e4=2000)) == S.PRINT_QUALIFYING


# ------------------------------------------------------------------ fill rules


def test_print_strictly_below_the_price_is_a_certain_fill_even_with_queue_ahead():
    sc = base("5.00")                                    # Q0 = 5.00 queued at 80 ahead of us
    sc.trade(A, 79, 1.0, "no", 40)                       # a NO-buyer hit bids down to 79: every 80 bid was consumed
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_CERTAIN and r["queue_ahead_h"] == 500
    assert fills(r) == (100, 100, 100)                   # the whole order, under every bound
    assert r["certain_fill_wall_ns"] == at(40) and r["ms_to_definitely_fillable"] == 10_000 == r["ms_to_possibly_fillable"]
    assert (r["n_prints_below"], r["qty_prints_below_h"], r["n_prints_at"]) == (1, 100, 0)
    assert r["queue_position_exact"] is False and r["end_reason"] == "GAME_END" and r["end_wall_ns"] == at(END)
    assert r["undetermined_reason"] is None and r["class_before_gap"] is None
    assert r["latency_ms"] == 0 and r["order_price_e4"] == 8000 and r["order_size_h"] == 100 and r["lane"] == S.LANE_NBA_Q2


def test_print_at_the_price_does_not_fill_until_the_displayed_queue_is_consumed():
    sc = base("5.00")                                    # level 80: 5.00 ahead of us + 1.00 behind (t=32)
    sc.trade(A, 80, 3.0, "no", 40, tid="p1")             # 3.00 of the 5.00 ahead of us consumed ...
    sc.delta(A, "yes", "0.8000", "-3.00", 40.01)         # ... and the book shows it (explained by the print)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0)
    assert (r["n_prints_at"], r["qty_prints_at_h"], r["reductions_at_t_h"], r["unexplained_reductions_h"]) == (1, 300, 300, 0)
    sc = base("5.00")
    sc.trade(A, 80, 3.0, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-3.00", 40.01)
    sc.trade(A, 80, 2.5, "no", 60, tid="p2")             # cumulative 5.50 > Q0 5.00: the last 0.50 reaches us
    sc.delta(A, "yes", "0.8000", "-2.50", 60.01)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_HIGH and fills(r) == (50, 50, 50)               # partial: 0.50 of 1.00
    assert r["fill_wall_ns_conservative"] == at(60) and r["ms_to_definitely_fillable"] == 30_000
    assert r["certain_fill_wall_ns"] is None and r["unexplained_reductions_h"] == 0


def test_cumulative_print_exactly_equal_to_the_queue_is_not_a_fill():
    sc = base("5.00")
    sc.trade(A, 80, 5.0, "no", 40)
    sc.delta(A, "yes", "0.8000", "-5.00", 40.01)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0)


def test_cancel_only_reductions_never_fill_under_conservative_but_can_under_optimistic():
    sc = base("5.00")                                    # level 80 = 5.00 ahead + 1.00 behind
    sc.delta(A, "yes", "0.8000", "-4.00", 35)            # 4.00 cancelled: nobody traded, no print explains it
    sc.trade(A, 80, 2.0, "no", 40, tid="p1")             # then the last 2.00 trade ...
    sc.delta(A, "yes", "0.8000", "-2.00", 40.01)         # ... and leave the book
    r = vm0(sc)
    # cum_print = 200, cum_reduction = 400 + 200 = 600 -> unexplained = 400 (cancels, assumed all ahead of us)
    #   CONSERVATIVE credit 0:    200 - 500 < 0                 -> 0
    #   CENTRAL credit 200:       Q_eff 300, 200 - 300 < 0      -> 0
    #   OPTIMISTIC credit 400:    Q_eff 100, 200 - 100 = 100    -> 100 (the whole order)
    assert fills(r) == (0, 0, 100) and r["fill_class"] == S.CLASS_POSSIBLE
    assert (r["unexplained_reductions_h"], r["reductions_at_t_h"], r["qty_prints_at_h"]) == (400, 600, 200)
    # the evidence completes with the book frame (t=40.01): before it the cancels were not yet unexplained
    assert r["fill_wall_ns_conservative"] is None and r["fill_wall_ns_optimistic"] == at(40.01)
    assert r["ms_to_possibly_fillable"] == 10_010 and r["ms_to_definitely_fillable"] is None


def test_cancels_alone_without_any_print_never_fill_under_any_bound():
    sc = base("5.00")
    sc.delta(A, "yes", "0.8000", "-5.00", 35)            # the whole queue ahead cancels: still no trade, no fill
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0)
    assert r["reductions_at_t_h"] == 500 and r["unexplained_reductions_h"] == 500 and r["n_prints_at"] == 0


def test_double_count_trap_a_reduction_caused_by_a_print_must_not_count_twice():
    # Q0 = 5.00. A print of 5.00 at 80 and the book reduction it causes. A naive "credit every reduction AND count the
    # print" would give Q_eff = 0 and a fill; the correct accounting says the 5.00 consumed the queue ahead of us.
    sc = base("5.00")
    sc.trade(A, 80, 5.0, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-5.00", 40.01)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0) and r["unexplained_reductions_h"] == 0
    # same with the frames received in the other order (the book frame first): the totals, not the order, decide
    sc = base("5.00")
    sc.delta(A, "yes", "0.8000", "-5.00", 39.99)
    sc.trade(A, 80, 5.0, "no", 40, tid="p1")
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0) and r["unexplained_reductions_h"] == 0
    # a print of 6.00 (the 6th unit came off the order that arrived behind us) fills the order exactly once
    sc = base("5.00")
    sc.trade(A, 80, 6.0, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-6.00", 40.01)
    r = vm0(sc)
    assert fills(r) == (100, 100, 100) and r["fill_class"] == S.CLASS_HIGH and r["unexplained_reductions_h"] == 0


def test_conservative_central_and_optimistic_can_all_differ():
    sc = base("5.00", behind="4.00")                     # level 80: 5.00 ahead of us, 4.00 behind (t=32)
    sc.delta(A, "yes", "0.8000", "-3.00", 35)            # a 3.00 cancel (ahead of us or behind: unknown)
    sc.trade(A, 80, 4.0, "no", 40, tid="p1")             # 4.00 trade at 80 ...
    sc.delta(A, "yes", "0.8000", "-4.00", 40.01)         # ... explained by its own book reduction
    r = vm0(sc, size_h=300)                              # order size 3.00 so the quantities stay distinguishable
    # cum_print = 400, cum_reduction = 300 + 400 = 700 -> unexplained 300 ; Q0 = 500 ; level 5+4-3-4 = 2.00 >= 0
    #   CONSERVATIVE: 400 - 500 < 0                 -> 0
    #   CENTRAL     : credit 150, Q_eff 350, 400-350 -> 50
    #   OPTIMISTIC  : credit 300, Q_eff 200, 400-200 -> 200
    assert fills(r) == (0, 50, 200) and r["fill_class"] == S.CLASS_POSSIBLE and r["order_size_h"] == 300
    assert r["unexplained_reductions_h"] == 300
    assert r["fill_wall_ns_central"] == at(40.01) == r["fill_wall_ns_optimistic"] and r["fill_wall_ns_conservative"] is None


def test_queue_is_zero_when_the_order_improves_the_bid_and_any_print_at_the_price_fills():
    sc = Sc()
    sc.snapshot(A, [("0.7500", "5.00")], [("0.1800", "9.00")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.7700", "1.00", 30)             # bid 77 / ask 82: mid2 15900 -> the MID 79 touch
    sc.trade(A, 79, 0.40, "no", 40)                      # an order at 79 would be the best bid: first in line
    rows, *_ = run(sc, thresholds=(79,), defs=("MID_GE_T",))
    r = rows[0]
    assert r["place_best_bid_e4"] == 7700 and r["queue_ahead_h"] == 0 and r["order_price_e4"] == 7900
    assert fills(r) == (40, 40, 40) and r["fill_class"] == S.CLASS_HIGH              # partial: 0.40 of 1.00


def test_order_below_the_best_bid_uses_the_displayed_quantity_at_its_own_price_and_time():
    sc = Sc()
    sc.snapshot(A, [("0.8000", "2.00"), ("0.7900", "7.00")], [("0.1800", "9.00")], 0.0)      # bid 80, level 79 = 7.00
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    sc.delta(A, "yes", "0.7900", "1.00", 20)             # level 79 -> 8.00
    sc.delta(A, "yes", "0.7900", "-3.00", 50)            # level 79 -> 5.00
    # BID 79 is touched by the carry-in at tip-off (t=10, bid 80); the order rests at 79 BELOW the best bid 80
    rows, *_ = run(sc, thresholds=(79,), latencies=(0, 25_000, 45_000))
    assert [r["placed_wall_ns"] for r in rows] == [at(10), at(35), at(55)]
    assert [r["queue_ahead_h"] for r in rows] == [700, 800, 500]
    assert all(r["place_best_bid_e4"] == 8000 and r["order_price_e4"] == 7900 for r in rows)


def test_queue_ahead_matches_top_of_book_quantity_when_the_price_is_the_best_bid():
    sc = base("5.00", behind=None)
    rows, vm, ft, tabs = run(sc)
    top = [r for r in tabs["topbook"].to_pylist() if r["ticker"] == A and r["best_bid_e4"] == 8000][0]
    assert rows[0]["queue_ahead_h"] == top["bid_qty_h"] == 500


def _mid_book() -> Sc:
    """A: bid 78 / ask 82 (mid 80): the MID 80 touch happens at tip-off (t=10)."""
    sc = Sc()
    sc.snapshot(A, [("0.7800", "4.00")], [("0.1800", "9.00")], 0.0)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 0.001)
    return sc


def test_would_cross_when_the_ask_is_at_or_below_the_price_at_placement():
    sc = _mid_book()
    sc.delta(A, "no", "0.2000", "1.00", 10.1)            # best NO bid 0.20 -> ask 80 = our price, 0.1 s after tip-off
    rows, *_ = run(sc, latencies=(0, 50, 250, 1000), defs=("MID_GE_T",))
    by = {r["latency_ms"]: r for r in rows}
    # latency changes the outcome: placed before 10.1 s it rests, placed after it would take liquidity
    assert by[0]["fill_class"] == S.CLASS_NOT and by[50]["fill_class"] == S.CLASS_NOT
    assert by[0]["place_best_ask_e4"] == 8200
    for L in (250, 1000):
        r = by[L]
        assert r["fill_class"] == S.CLASS_CROSS and r["place_best_ask_e4"] == 8000 and r["order_price_e4"] == 8000
        assert r["end_reason"] is None and r["fill_qty_conservative_h"] is None       # nothing simulated
        assert r["queue_ahead_h"] is None and r["certain_fill_wall_ns"] is None
    # a crossing ask strictly below the price crosses too
    sc = _mid_book()
    sc.delta(A, "no", "0.2100", "1.00", 10.1)            # ask 79 < 80
    rows, *_ = run(sc, latencies=(250,), defs=("MID_GE_T",))
    assert rows[0]["fill_class"] == S.CLASS_CROSS and rows[0]["place_best_ask_e4"] == 7900


def test_latency_changes_the_queue_ahead_and_therefore_the_class():
    sc = base("2.00", behind=None)                       # Q0 = 2.00 at the touch (t=30)
    sc.delta(A, "yes", "0.8000", "-1.00", 30.1)          # 1.00 cancels at 30.1: a later placement has 1.00 ahead
    sc.delta(A, "yes", "0.8000", "1.00", 31)             # 1.00 arrives behind us
    sc.trade(A, 80, 1.5, "no", 45, tid="p1")
    sc.delta(A, "yes", "0.8000", "-1.50", 45.01)
    rows, *_ = run(sc, latencies=(0, 250))
    r0, r250 = rows
    assert (r0["queue_ahead_h"], r250["queue_ahead_h"]) == (200, 100)
    # L=0 : cum_print 150, cum_red 100 + 150 = 250 -> unexplained 100.  CONS 150-200 -> 0 ; CENTRAL Q_eff 150 -> 0 ;
    #       OPTIMISTIC Q_eff 100 -> 50.  Only the optimistic bound sees a fill.
    assert fills(r0) == (0, 0, 50) and r0["fill_class"] == S.CLASS_POSSIBLE
    # L=250: the cancel already happened (Q0 = 1.00): cum_print 150 > 100 -> 50 under every bound
    assert fills(r250) == (50, 50, 50) and r250["fill_class"] == S.CLASS_HIGH and r250["unexplained_reductions_h"] == 0


# ------------------------------------------------------------------ end of life


def _ask85(sc: Sc, sec: float = 20.0) -> None:
    """Widen A's ask to 85 so the bid can run to 84 without the mid reaching 85."""
    sc.delta(A, "no", "0.1500", "9.00", sec)
    sc.delta(A, "no", "0.1800", "-9.00", sec + 0.1)


def test_order_expires_when_the_mid_reaches_85_and_later_prints_do_not_count():
    sc = Sc()
    prelude(sc)
    _ask85(sc)                                           # ask 85
    sc.delta(A, "yes", "0.8000", "5.00", 30)             # the touch: bid 80 / ask 85
    sc.delta(A, "no", "0.1500", "-9.00", 55)             # ask gone
    sc.delta(A, "no", "0.1400", "9.00", 56)              # ask 86
    sc.delta(A, "yes", "0.8400", "1.00", 60)             # bid 84 / ask 86: mid2 = 17000 -> mid 85 at t=60
    sc.trade(A, 79, 1.0, "no", 70)                       # after the expiry: must not fill the (dead) order
    r = vm0(sc)
    assert r["end_reason"] == "PRICE_85" and r["end_wall_ns"] == at(60) and r["life_ms"] == 30_000
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0) and r["n_prints_below"] == 0
    # the market ran away: the best bid reached 84 > 80 + 3c and never came back to <= 80
    assert r["ran_away"] is True and r["max_bid_in_life_e4"] == 8400 and r["min_bid_after_touch_e4"] == 8000


def test_runaway_and_pullback_fields():
    sc = Sc()
    prelude(sc)
    _ask85(sc)
    sc.delta(A, "yes", "0.8000", "5.00", 30)
    sc.delta(A, "yes", "0.8400", "1.00", 50)             # bid 84 (> 80 + 3c) ...
    sc.delta(A, "yes", "0.8400", "-1.00", 60)            # ... back to 80
    sc.delta(A, "yes", "0.8000", "-5.00", 65)            # level 80 gone: bid falls to 75 (a pullback)
    r = vm0(sc)
    assert r["max_bid_in_life_e4"] == 8400 and r["min_bid_after_touch_e4"] == 7500
    assert r["ran_away"] is False                         # it returned to <= 80 within the life
    sc = Sc()
    prelude(sc)
    _ask85(sc)
    sc.delta(A, "yes", "0.8000", "5.00", 30)
    sc.delta(A, "yes", "0.8400", "1.00", 50)             # runs to 84 and stays
    r = vm0(sc)
    assert r["ran_away"] is True and r["max_bid_in_life_e4"] == 8400 and r["min_bid_after_touch_e4"] == 8000
    sc = Sc()
    prelude(sc)
    _ask85(sc)
    sc.delta(A, "yes", "0.8000", "5.00", 30)
    sc.delta(A, "yes", "0.8300", "1.00", 50)             # only 83: not above 80 + 3c
    r = vm0(sc)
    assert r["ran_away"] is False and r["max_bid_in_life_e4"] == 8300


def test_order_ends_with_the_period_and_with_the_market():
    sc = base("5.00")
    sc.trade(A, 80, 6.0, "no", 80, tid="late")           # at t=80: after the quarter ended at t=60
    sc.delta(A, "yes", "0.8000", "-6.00", 80.01)
    sts = [st(2, "pre", 0, None)] + states_between(10, 55, 5) + [st(60, "in", 2, 0.0, name="STATUS_END_PERIOD")] + \
        states_between(65, 95, 5, period=3, clock=720.0)
    r = vm0(sc, sts)
    assert r["end_reason"] == "LANE_END" and r["end_wall_ns"] == at(60) and r["fill_class"] == S.CLASS_NOT
    assert r["n_prints_at"] == 0
    sc = base("5.00")
    sc.lifecycle(A, "determined", "yes", 70)             # the market is decided at t=70
    sc.trade(A, 79, 1.0, "no", 80)
    r = vm0(sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5))
    assert r["end_reason"] == "GAME_END" and r["end_wall_ns"] == at(70) and r["fill_class"] == S.CLASS_NOT
    assert r["settle_result"] == "yes"
    sc = base("5.00")                                    # a change of period also ends the order (no status name)
    sts = [st(2, "pre", 0, None)] + states_between(10, 55, 5) + states_between(60, 95, 5, period=3, clock=720.0)
    r = vm0(sc, sts)
    assert r["end_reason"] == "LANE_END" and r["end_wall_ns"] == at(60)


def test_max_life_is_150_minutes():
    sc = base("5.00")
    sc.delta(B, "yes", "0.1000", "1.00", 9100)           # data lasts 9100 s > 150 min = 9000 s
    sts = [st(2, "pre", 0, None)] + states_between(10, 9050, 30)
    r = vm0(sc, sts, end=None)
    assert r["end_reason"] == "MAX_LIFE" and r["life_ms"] == 9_000_000 and r["fill_class"] == S.CLASS_NOT
    assert r["end_wall_ns"] == at(30) + 9000 * 1_000_000_000


# ------------------------------------------------------------------ gaps


def _drop_and_resync(sc: Sc, disc=50, conn=55, snap_t=56, a_bid="0.7500", a_qty="5.00") -> None:
    sc.disconnect(disc)
    sc.reconnect(conn)
    sc.snapshot(A, [(a_bid, a_qty)], [("0.1800", "9.00")], snap_t)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], snap_t + 0.001)


def test_gap_during_the_life_is_undetermined_not_not_filled():
    sc = base("5.00")
    _drop_and_resync(sc, a_bid="0.8000")                 # the book connection drops and resyncs: a new generation
    sc.trade(A, 79, 1.0, "no", 70)                       # a certain fill, but after the gap: untrusted window
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "BOOK_GAP"
    assert r["class_before_gap"] == S.CLASS_NOT and fills(r) == (0, 0, 0) and r["certain_fill_wall_ns"] is None


def test_fill_established_before_the_gap_stands_and_a_possible_one_does_not():
    sc = base("2.00")                                    # level 80: 2.00 ahead + 1.00 behind
    sc.trade(A, 80, 2.5, "no", 40, tid="p1")             # 2.50 > Q0 2.00: HIGH_CONFIDENCE before the gap
    sc.delta(A, "yes", "0.8000", "-2.50", 40.01)
    _drop_and_resync(sc)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_HIGH and fills(r)[0] == 50 and r["undetermined_reason"] is None
    sc = base("5.00")                                    # a merely possible fill before a gap is not enough
    sc.delta(A, "yes", "0.8000", "-4.00", 35)
    sc.trade(A, 80, 2.0, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-2.00", 40.01)
    _drop_and_resync(sc)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_UNDET and r["class_before_gap"] == S.CLASS_POSSIBLE and fills(r) == (0, 0, 100)
    assert r["undetermined_reason"] == "BOOK_GAP"


def test_a_certain_fill_before_the_gap_stands():
    sc = base("5.00")
    sc.trade(A, 79, 1.0, "no", 40)
    _drop_and_resync(sc)
    assert vm0(sc)["fill_class"] == S.CLASS_CERTAIN


def test_lost_trade_frames_make_the_order_undetermined_even_when_the_book_is_intact():
    sc = base("5.00")
    sc.quality("DROPPED_BACKPRESSURE", 50, dropped=3)    # the collector dropped frames: trades may be missing
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "TRADE_DATA_GAP:DROPPED_BACKPRESSURE"
    assert r["class_before_gap"] == S.CLASS_NOT
    sc = base("5.00")
    sc.quality("DROPPED_BACKPRESSURE", 50, ticker=B, dropped=3)       # naming only the OTHER contract: not ours
    assert vm0(sc)["fill_class"] == S.CLASS_NOT
    sc = Sc()
    prelude(sc)
    sc.quality("HOST_SLEEP_GAP", 20, seconds=30)         # before the order: irrelevant
    sc.delta(A, "yes", "0.8000", "5.00", 30)
    assert vm0(sc)["fill_class"] == S.CLASS_NOT
    sc = base("5.00")
    sc.quality("DROPPED_BACKPRESSURE", 150, dropped=3)   # after the order ended (t=100): irrelevant
    sc.delta(B, "yes", "0.1000", "1.00", 160)
    assert vm0(sc, end=None)["fill_class"] == S.CLASS_NOT


def test_other_collector_loss_evidence_names_make_the_order_undetermined():
    for ev, fields in (("NOT_JSON", {}), ("WS_RECONNECT", {}), ("RESYNC_REQUESTED", {"rung": "reconnect"}),
                       ("STALE_FEED", {"idle_ms": 40_000}), ("WS_ERROR", {"msg": "x"})):
        sc = base("5.00")
        sc.quality(ev, 50, **fields)
        r = vm0(sc)
        assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "TRADE_DATA_GAP:" + ev, ev
    sc = base("5.00")
    sc.t.ws("not json at all", dt=sc._dt(50))                 # a frame that is not a JSON object: could have been a trade
    r = vm0(sc)
    assert r["undetermined_reason"] == "TRADE_DATA_GAP:MALFORMED_FRAME"
    sc = base("5.00")
    sc.quality("DUPLICATE_FRAME", 50)                         # benign names are not evidence of loss
    sc.quality("RESYNC_COMPLETE", 51)
    assert vm0(sc)["fill_class"] == S.CLASS_NOT


def test_a_sequence_gap_on_the_book_sid_ends_the_generation_and_makes_the_order_undetermined():
    sc = base("5.00")
    sc.t.ws(delta(1, 99, B, "yes", "0.1000", "1.00"), dt=sc._dt(50), conn=1)     # seq jumps 4 -> 99: SEQ_GAP for A and B
    sc.seq[(1, 1)] = 99
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "BOOK_GAP"
    assert r["class_before_gap"] == S.CLASS_NOT


def test_untrusted_state_at_placement_is_undetermined():
    sc = base("5.00", behind=None)
    sc.disconnect(30.05)                                  # fault between the touch and a 250 ms placement
    sc.reconnect(31)
    sc.snapshot(A, [("0.8000", "5.00")], [("0.1800", "9.00")], 32)
    sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], 32.001)
    rows, *_ = run(sc, latencies=(0, 250))
    assert rows[0]["state_trust"] == "TRUSTED" and rows[0]["queue_ahead_h"] == 500
    r = rows[1]
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "PLACEMENT_STATE_UNTRUSTED"
    assert r["state_trust"] == "UNCERTAIN" and r["queue_ahead_h"] is None and r["state_age_ms"] == 200


def test_data_ending_before_the_order_ends_is_undetermined():
    sc = base("5.00")                                     # the tape stops at t=32
    r = vm0(sc, [st(2, "pre", 0, None)] + states_between(10, 25, 5) + [st(40, "in", 2, 500.0)], end=None)
    assert r["end_reason"] == "DATA_END"
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "DATA_END"
    assert r["class_before_gap"] == S.CLASS_NOT


# ------------------------------------------------------------------ trade hygiene


def test_block_trades_are_excluded_and_counted():
    sc = base("5.00")
    sc.trade(A, 79, 1.0, "no", 40, tid="blk", is_block_trade=True)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and r["n_block_trades_excluded"] == 1 and r["n_prints_below"] == 0


def test_taker_bought_yes_prints_never_fill_a_bid():
    sc = base("5.00")
    sc.trade(A, 79, 3.0, "yes", 40)
    sc.trade(A, 80, 9.0, "yes", 41)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and (r["n_prints_below"], r["n_prints_at"]) == (0, 0)


def test_unknown_side_trade_is_counted_and_blocks_a_definite_no_fill():
    sc = base("5.00")
    sc.trade(A, 79, 1.0, None, 40, tid="u1")             # no taker_side at all
    r = vm0(sc)
    assert r["n_unknown_trades"] == 1 and r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "UNKNOWN_TRADE"
    sc = base("5.00")
    sc.trade(A, 85, 1.0, None, 40, tid="u1")             # unknown side but ABOVE our price: cannot matter
    r = vm0(sc)
    assert r["n_unknown_trades"] == 0 and r["fill_class"] == S.CLASS_NOT


def test_duplicate_trade_frames_are_counted_once():
    sc = base("5.00")
    sc.trade(A, 80, 3.0, "no", 40, tid="same")
    sc.trade(A, 80, 3.0, "no", 40.001, tid="same")       # the replay keeps unsequenced duplicates as evidence
    sc.delta(A, "yes", "0.8000", "-3.00", 40.01)
    assert len([r for r in sc.tables()["trades"].to_pylist() if r["trade_id"] == "same"]) == 2
    r = vm0(sc)
    assert r["n_prints_at"] == 1 and r["qty_prints_at_h"] == 300 and r["fill_class"] == S.CLASS_NOT     # 600 would fill


def test_trades_of_the_other_contract_are_ignored():
    sc = base("5.00")
    sc.trade(B, 10, 9.0, "no", 40)
    sc.trade(B, 79, 1.0, "no", 41)
    assert vm0(sc)["fill_class"] == S.CLASS_NOT


def test_rest_trades_are_placed_by_their_exchange_time_and_deduplicated_against_ws():
    sc = base("5.00")
    body = {"trades": [
        {"trade_id": "r1", "ticker": A, "yes_price_dollars": "0.7900", "no_price_dollars": "0.2100", "count_fp": "1.00",
         "taker_side": "no", "created_time": "2026-10-03T04:00:40Z", "is_block_trade": False},       # WALL0 + 40 s
        {"trade_id": "r2", "ticker": A, "yes_price_dollars": "0.7900", "no_price_dollars": "0.2100", "count_fp": "1.00",
         "taker_side": "no", "created_time": "2026-10-03T04:00:20Z", "is_block_trade": False},       # before the order
    ]}
    sc.t.http("https://api.elections.kalshi.com/trade-api/v2/markets/trades?ticker=" + A, body, dt=sc._dt(90))
    rest = [r for r in sc.tables()["trades"].to_pylist() if r["source"] == "rest"]
    assert len(rest) == 2 and all(r["src_ts_ms"] is not None for r in rest)
    r = vm0(sc)
    assert r["n_prints_below"] == 1 and r["fill_class"] == S.CLASS_CERTAIN and r["certain_fill_wall_ns"] == at(40)
    # a REST copy of a trade the WS already delivered is dropped
    sc = base("5.00")
    sc.trade(A, 79, 1.0, "no", 40, tid="r1")
    sc.t.http("https://api.elections.kalshi.com/trade-api/v2/markets/trades?ticker=" + A, {"trades": [body["trades"][0]]},
              dt=sc._dt(90))
    r = vm0(sc)
    assert r["n_prints_below"] == 1


# ------------------------------------------------------------------ fractional quantities, P&L, settlement


def test_fractional_quantities_and_partial_fill_with_integer_fee_and_pnl():
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "0.55", 30)             # Q0 = 0.55 (55 hundredths) at 80
    sc.delta(A, "yes", "0.8000", "0.50", 32)             # 0.50 behind us
    sc.trade(A, 80, 0.80, "no", 40, tid="p1")            # cumulative 0.80 > 0.55 -> 0.25 reaches us (partial fill)
    sc.delta(A, "yes", "0.8000", "-0.80", 40.01)
    sc.lifecycle(A, "determined", "yes", 90)             # A wins
    r = vm0(sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5), end=None)
    assert r["queue_ahead_h"] == 55 and r["fill_class"] == S.CLASS_HIGH and fills(r) == (25, 25, 25)
    # maker fee = ceil(7/400 * 25/100 * 80 * 20) for the 0.25 filled, in centicents: 7.0 -> 7
    assert S.maker_fee_cc(25, 8000) == 7 and r["fee_nominal_cc"] == 28
    assert r["settle_result"] == "yes"
    assert r["pnl_conservative_cc"] == (10000 - 8000) * 25 // 100 - 7 == 493
    assert r["pnl_nominal_cc"] == (10000 - 8000) * 100 // 100 - 28 == 1972
    assert r["end_reason"] == "GAME_END" and r["end_wall_ns"] == at(90)
    # a print equal to the displayed fractional queue is not a fill
    sc = Sc()
    prelude(sc)
    sc.delta(A, "yes", "0.8000", "0.55", 30)
    sc.trade(A, 80, 0.55, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-0.55", 40.01)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_NOT and fills(r) == (0, 0, 0)


def test_losing_position_pnl_and_unsettled_is_null():
    sc = base("1.00")
    sc.trade(A, 79, 1.0, "no", 40)
    sc.lifecycle(A, "determined", "no", 90)
    r = vm0(sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5), end=None)
    assert r["settle_result"] == "no" and r["pnl_conservative_cc"] == (0 - 8000) * 100 // 100 - 28 == -8028
    sc = base("1.00")
    sc.trade(A, 79, 1.0, "no", 40)
    r = vm0(sc)
    assert r["settle_result"] is None and r["pnl_nominal_cc"] is None and r["pnl_conservative_cc"] is None
    assert r["fee_nominal_cc"] == 28


def test_nominal_size_parameter_and_unfilled_pnl_is_zero():
    sc = base("1.00")                                    # 1.00 ahead, 1.00 behind (t=32)
    sc.trade(A, 80, 1.5, "no", 40, tid="p1")             # 0.50 beyond the 1.00 queue
    sc.delta(A, "yes", "0.8000", "-1.50", 40.01)
    sc.lifecycle(A, "determined", "yes", 90)
    r = vm0(sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5), end=None, size_h=30)
    assert r["order_size_h"] == 30 and fills(r) == (30, 30, 30)                       # capped at the order size
    assert r["fee_nominal_cc"] == S.maker_fee_cc(30, 8000)
    sc = base("5.00")
    sc.lifecycle(A, "determined", "yes", 90)
    r = vm0(sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5), end=None)
    assert r["fill_class"] == S.CLASS_NOT and r["pnl_conservative_cc"] == 0 and r["pnl_optimistic_cc"] == 0


def test_bounds_argument_is_validated_and_optional_central_is_left_null():
    sc = base("5.00")
    sc.trade(A, 79, 1.0, "no", 40)
    rows, *_ = run(sc, bounds=(S.BOUND_OPT, S.BOUND_CONS))
    assert rows[0]["fill_qty_central_h"] is None and rows[0]["pnl_central_cc"] is None
    assert rows[0]["fill_class"] == S.CLASS_CERTAIN
    with pytest.raises(ValueError):
        run(base("5.00"), bounds=(S.BOUND_OPT,))
    with pytest.raises(ValueError):
        run(base("5.00"), bounds=("BOGUS", S.BOUND_OPT, S.BOUND_CONS))
    with pytest.raises(ValueError):
        run(base("5.00"), size_h=0)


# ------------------------------------------------------------------ ordering ambiguity


def test_ordering_ambiguous_is_flagged_only_when_an_event_sits_near_a_boundary():
    sc = base("5.00")
    sc.trade(A, 80, 3.0, "no", 40, tid="p1")             # far from placement (30 s) and end (100 s)
    sc.delta(A, "yes", "0.8000", "-3.00", 40.01)
    assert vm0(sc)["ordering_ambiguous"] is False
    sc = base("5.00", behind=None)
    sc.trade(A, 80, 3.0, "no", 30.1, tid="p1")           # 100 ms after the placement: could belong before it
    sc.delta(A, "yes", "0.8000", "-3.00", 30.11)
    assert vm0(sc)["ordering_ambiguous"] is True
    sc = Sc()
    prelude(sc)
    sc.trade(A, 80, 3.0, "no", 29.9, tid="p1")           # 100 ms BEFORE the placement: could belong after it
    sc.delta(A, "yes", "0.8000", "5.00", 30)
    r = vm0(sc)
    assert r["ordering_ambiguous"] is True and r["n_prints_at"] == 0
    sc = base("5.00")
    sc.trade(A, 80, 3.0, "no", 99.9, tid="p1")           # 100 ms before the end of life (ESPN final at 100 s)
    assert vm0(sc)["ordering_ambiguous"] is True
    sc = base("5.00")
    sc.trade(A, 80, 3.0, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-3.00", 40.01)
    assert vm0(sc, ambiguity_ms=5)["ordering_ambiguous"] is False and vm0(sc, ambiguity_ms=5)["fill_class"] == S.CLASS_NOT


# ------------------------------------------------------------------ coverage chain, lanes, odd inputs


def test_a_matching_resnapshot_inside_the_life_does_not_break_the_proof():
    sc = base("5.00")                                    # level 80 = 6.00, level 75 = 5.00
    sc.snapshot(A, [("0.7500", "5.00"), ("0.8000", "6.00")], [("0.1800", "9.00")], 50)     # identical to the replayed book
    sc.trade(A, 79, 1.0, "no", 60)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_CERTAIN and r["undetermined_reason"] is None
    gens = [(g["gen"], g["start_reason"], g["end_reason"], g["completeness"])
            for g in sc.tables()["book_generations"].to_pylist() if g["ticker"] == A]
    assert gens == [(1, "SUBSCRIBE", "NEW_SNAPSHOT", "EXACT_COMPLETE"), (2, "RESYNC", "END_OF_DATA", "REPAIRED_RESYNC")]
    sc = base("5.00")                                    # the level is rebuilt from the new snapshot afterwards
    sc.snapshot(A, [("0.7500", "5.00"), ("0.8000", "6.00")], [("0.1800", "9.00")], 50)
    sc.trade(A, 80, 6.5, "no", 60, tid="p")
    sc.delta(A, "yes", "0.8000", "-6.00", 60.01)
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_HIGH and fills(r) == (100, 100, 100) and r["reductions_at_t_h"] == 600


def test_a_resnapshot_that_disagrees_with_the_replayed_book_is_a_gap():
    sc = base("5.00")
    sc.snapshot(A, [("0.7500", "5.00"), ("0.8000", "4.00")], [("0.1800", "9.00")], 50)     # 2.00 went missing at level 80
    sc.trade(A, 79, 1.0, "no", 60)
    r = vm0(sc)
    assert [q["ev"] for q in sc.tables()["quality_events"].to_pylist()] == ["SNAPSHOT_MISMATCH"]
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "BOOK_GAP"


def test_orders_outside_every_lane_are_simulated_with_their_lane_label():
    sc = base("5.00")
    sc.trade(A, 79, 1.0, "no", 40)
    sts = [st(2, "pre", 0, None)] + states_between(10, 95, 5, period=1, clock=300.0) + [st(100, "post", 4, 0.0)]
    r = vm0(sc, sts)
    assert r["lane"] == S.LANE_OUTSIDE and r["fill_class"] == S.CLASS_CERTAIN
    assert r["end_reason"] == "GAME_END"                  # a first-quarter touch: ends with the game (no period change)


def test_ncaab_order_ends_when_the_half_ends():
    sc = base("5.00")
    sc.trade(A, 80, 6.0, "no", 80, tid="late")
    sc.delta(A, "yes", "0.8000", "-6.00", 80.01)
    sts = [st(2, "pre", 0, None)] + states_between(10, 60, 5, period=2, clock=900.0) + \
        states_between(65, 95, 5, period=3, clock=300.0)
    rows, *_ = run(sc, sts, game=NCAAB)
    r = rows[0]
    assert r["lane"] == S.LANE_NCAAB_H2 and r["end_reason"] == "LANE_END" and r["end_wall_ns"] == at(65)
    assert r["fill_class"] == S.CLASS_NOT and r["n_prints_at"] == 0


def test_a_game_without_any_trade_data_never_claims_not_filled():
    sc = base("5.00")
    r = vm0(sc, trades=False)
    assert r["fill_class"] == S.CLASS_UNDET and r["undetermined_reason"] == "NO_TRADE_DATA"
    assert r["class_before_gap"] is None
    assert vm0(base("5.00"))["fill_class"] == S.CLASS_NOT


def test_no_touches_gives_empty_tables_and_unverified_rows_are_never_simulated():
    sc = base("5.00")
    tabs = sc.tables()
    empty = S.detect_first_touches(tabs, GAME, [], (80,))                      # no ESPN state: only a candidate row
    assert [r["row_kind"] for r in empty.to_pylist() if r["definition"] == "BID_GE_T"] == [S.ROW_UNVERIFIED]
    assert S.virtual_maker(tabs, empty, [], GAME).num_rows == 0
    assert S.latency_counterfactuals(tabs, empty).num_rows == 0
    none = S.detect_first_touches(tabs, GAME, states(), (83,))                 # nothing reaches 83
    assert none.num_rows == 0 and S.virtual_maker(tabs, none, states(), GAME).num_rows == 0


def test_wall_clock_step_does_not_move_a_fill_before_its_placement():
    sc = base("5.00", behind=None)
    sc.t.wall -= 5_000_000_000                            # the host clock steps back 5 s after the touch
    sc.trade(A, 79, 1.0, "no", 26)                        # raw 26 s (< the 30 s touch), received after it
    r = vm0(sc)
    assert r["fill_class"] == S.CLASS_CERTAIN and r["certain_fill_wall_ns"] == at(30)      # running max, never earlier
    assert r["ms_to_definitely_fillable"] == 0
    assert "CLOCK_STEP" in [q["ev"] for q in sc.tables()["quality_events"].to_pylist()]


def test_latencies_beyond_the_data_use_the_last_known_state():
    sc = base("5.00")
    rows, *_ = run(sc, latencies=(0, 3_600_000))          # an hour later: nothing newer than the t=32 state exists
    assert [r["placed_rec_idx"] for r in rows][0] <= [r["placed_rec_idx"] for r in rows][1]
    assert rows[1]["state_trust"] == "TRUSTED" and rows[1]["queue_ahead_h"] == 600     # 5.00 + 1.00 behind, as last known


# ------------------------------------------------------------------ the hand-verified scenario


def _hand_scenario() -> tuple[Sc, list]:
    """One game, every row of the first-touch and virtual-maker tables derived by hand below."""
    sc = Sc()
    prelude(sc)                                          # A bid 75 / ask 82 ; B bid 17 / ask 25            (t=0)
    sc.delta(A, "yes", "0.7900", "3.00", 30)             # A bid 79 (3.00), ask 82: mid2 16100              [touch 1]
    sc.delta(A, "yes", "0.7900", "-1.00", 30.1)          # a 1.00 cancel at 79
    sc.trade(A, 79, 2.0, "no", 35, tid="t79")            # print 2.00 at 79
    sc.delta(A, "yes", "0.7900", "-2.00", 35.01)         # ... and its book reduction (level 79 empty)
    sc.trade(A, 78, 1.0, "no", 36, tid="t78")            # print at 78 (below 79 and 80)
    sc.delta(A, "yes", "0.8000", "2.00", 40)             # A bid 80 (2.00), ask 82: mid2 16200              [touch 2]
    sc.delta(A, "yes", "0.8000", "-1.00", 40.1)          # a 1.00 cancel at 80
    sc.delta(A, "yes", "0.8000", "2.00", 41)             # 2.00 arrive behind us
    sc.trade(A, 80, 2.5, "no", 45, tid="t80")            # print 2.50 at 80
    sc.delta(A, "yes", "0.8000", "-2.50", 45.01)         # ... and its reduction
    return sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5) + [st(100, "post", 4, 0.0)]


def test_hand_verified_scenario_first_touch_rows():
    sc, sts = _hand_scenario()
    finish(sc, 105)
    tabs = sc.tables()
    ft = S.detect_first_touches(tabs, GAME, sts, (79, 80, 81))
    got = [(r["threshold"], r["definition"], r["row_kind"], r["obs_kind"], r["ticker"], r["touch_rec_idx"], r["wall_ns"],
            r["best_bid_e4"], r["best_ask_e4"], r["mid2_e4"], r["lane"], r["first_touch_certainty"])
           for r in ft.to_pylist()]
    A_ = A
    # records: 0 A snap, 1 B snap, 2 A+3.00@79 (t=30), 3 -1.00@79, 4 trade, 5 -2.00@79, 6 trade, 7 A+2.00@80 (t=40) ...
    assert got == [
        (79, "BID_GE_T", "FIRST_TOUCH", "BOOK_UPDATE", A_, 2, at(30), 7900, 8200, 16100, "NBA_Q2", "CERTAIN"),
        (79, "MID_GE_T", "FIRST_TOUCH", "BOOK_UPDATE", A_, 2, at(30), 7900, 8200, 16100, "NBA_Q2", "CERTAIN"),
        (80, "BID_GE_T", "FIRST_TOUCH", "BOOK_UPDATE", A_, 7, at(40), 8000, 8200, 16200, "NBA_Q2", "CERTAIN"),
        (80, "MID_GE_T", "FIRST_TOUCH", "BOOK_UPDATE", A_, 2, at(30), 7900, 8200, 16100, "NBA_Q2", "CERTAIN"),
        (81, "MID_GE_T", "FIRST_TOUCH", "BOOK_UPDATE", A_, 7, at(40), 8000, 8200, 16200, "NBA_Q2", "CERTAIN"),
    ]
    # (81, BID) is never reached; carry-in at tip-off (t=10): bid 75 / ask 82 -> mid2 15700 < 15800: nothing


def test_hand_verified_scenario_virtual_maker_rows():
    sc, sts = _hand_scenario()
    finish(sc, 105)
    tabs = sc.tables()
    ft = S.detect_first_touches(tabs, GAME, sts, (79, 80, 81))
    vm = S.virtual_maker(tabs, ft, sts, GAME, (0, 250), S.BOUNDS)
    cols = ("threshold", "definition", "latency_ms", "order_price_e4", "queue_ahead_h", "fill_class")
    got = [tuple(r[c] for c in cols) + (fills(r), r["certain_fill_wall_ns"]) for r in vm.to_pylist()]
    assert got == [
        # --- order at 79 (touch t=30, level 79 gets 3.00 at t=30) -----------------------------------------------
        # L=0   Q0 = 300. Print 2.00 at 79 (t=35) is at the price; print at 78 (t=36) is strictly below -> CERTAIN
        (79, "BID_GE_T", 0, 7900, 300, S.CLASS_CERTAIN, (100, 100, 100), at(36)),
        # L=250 the 1.00 cancel at t=30.1 has happened: Q0 = 200 ; same certain print at t=36
        (79, "BID_GE_T", 250, 7900, 200, S.CLASS_CERTAIN, (100, 100, 100), at(36)),
        (79, "MID_GE_T", 0, 7900, 300, S.CLASS_CERTAIN, (100, 100, 100), at(36)),
        (79, "MID_GE_T", 250, 7900, 200, S.CLASS_CERTAIN, (100, 100, 100), at(36)),
        # --- order at 80 from the t=40 BID touch (level 80 gets 2.00 at t=40) ----------------------------------------
        # L=0   Q0 = 200. Cancel 1.00 at 40.1, 1.00 behind us at 41, print 2.50 at 80 (t=45) + its reduction 2.50:
        #       cum_print 250, cum_reduction 100 + 250 = 350 -> unexplained 100.
        #       CONS 250 - 200 = 50 ; CENTRAL credit 50, Q_eff 150 -> 100 ; OPTIMISTIC credit 100, Q_eff 100 -> 150 -> 100
        (80, "BID_GE_T", 0, 8000, 200, S.CLASS_HIGH, (50, 100, 100), None),
        # L=250 the cancel (t=40.1) is before the placement: Q0 = 100, unexplained 0 -> 250 - 100 = 150 -> 100 everywhere
        (80, "BID_GE_T", 250, 8000, 100, S.CLASS_HIGH, (100, 100, 100), None),
        # --- order at 80 from the t=30 MID touch: bid is 79 so the order improves the bid: Q0 = 0 ------------------
        # print at 79 (t=35) is strictly below 80 -> CERTAIN at t=35 (L=0 and L=250)
        (80, "MID_GE_T", 0, 8000, 0, S.CLASS_CERTAIN, (100, 100, 100), at(35)),
        (80, "MID_GE_T", 250, 8000, 0, S.CLASS_CERTAIN, (100, 100, 100), at(35)),
        # --- order at 81 from the t=40 MID touch: the print at 80 (t=45) is strictly below 81 -> CERTAIN -----------------
        (81, "MID_GE_T", 0, 8100, 0, S.CLASS_CERTAIN, (100, 100, 100), at(45)),
        (81, "MID_GE_T", 250, 8100, 0, S.CLASS_CERTAIN, (100, 100, 100), at(45)),
    ]
    # ordering ambiguity (an event at the order's price within 250 ms of the placement, the end or a gap): the 79 orders
    # see the t=30.1 cancel at 79 (100 ms after a t=30 placement, 150 ms before a t=30.25 one) and the 80 BID order the
    # t=40.1 cancel at 80; the MID 80 / MID 81 orders have no event at their price near their placement (t=30 / t=40)
    amb = {(r["threshold"], r["definition"], r["latency_ms"]): r["ordering_ambiguous"] for r in vm.to_pylist()}
    assert amb == {(79, "BID_GE_T", 0): True, (79, "BID_GE_T", 250): True, (79, "MID_GE_T", 0): True,
                   (79, "MID_GE_T", 250): True, (80, "MID_GE_T", 0): False, (80, "MID_GE_T", 250): False,
                   (80, "BID_GE_T", 0): True, (80, "BID_GE_T", 250): True, (81, "MID_GE_T", 0): False,
                   (81, "MID_GE_T", 250): False}
    r = [x for x in vm.to_pylist() if (x["threshold"], x["definition"], x["latency_ms"]) == (80, "BID_GE_T", 0)][0]
    assert (r["unexplained_reductions_h"], r["reductions_at_t_h"], r["qty_prints_at_h"], r["n_prints_at"]) == (100, 350, 250, 1)
    assert r["ms_to_possibly_fillable"] == 5000 and r["ms_to_definitely_fillable"] == 5000
    assert r["fill_wall_ns_conservative"] == at(45) and r["end_reason"] == "GAME_END" and r["fee_nominal_cc"] == 28
    assert (r["min_bid_after_touch_e4"], r["max_bid_in_life_e4"], r["ran_away"]) == (8000, 8000, False)


def test_golden_shadow_hash_for_the_hand_verified_scenario():
    """Pins the whole output (all four tables) of the hand-verified scenario: any change to a rule, a column or the
    sort order shows up here and must come with a SHADOW_ALGO_VERSION bump and a new golden value."""
    sc, sts = _hand_scenario()
    finish(sc, 105)
    out = S.shadow_tables_for_game(sc.tables(), GAME, sts, thresholds=(79, 80, 81), latencies_ms=(0, 250))
    h = {n: P.content_hash(TB.sort_table(n, t)) for n, t in out.items()}
    assert S.SHADOW_ALGO_VERSION == "shadow-v1.0.0"
    assert h == {
        "first_touch_events": "cc561a148b70118fda5838271e14f1e330eaeaf9c89909e0c3851ab2c4570c66",
        "virtual_maker": "2c3ededb8becaa0f089a90500c62e0016379064f9781262c0e670f6dac5b6bdf",
        "latency_counterfactuals": "971a2503ba651eefbd3f4fb58c7d2d70ce504e408af0e4905589f23d7f79f07d",
        "wick_support": "ff83cb24449a2a28cb6511d4d98731226359cd4b4a7bebe644e19ab0f0666e0f",
    }
    assert S.shadow_hash(h) == "bd9426e2731ce928fc66d3e03b3cfcc0bf7761eed6f0549c04799b5a14122d16"


# ------------------------------------------------------------------ determinism, idempotency, on-disk run


def _write_game(root: Path, sc: Sc, game=GAME) -> None:
    """Compacted tables for ``game`` straight from a synthetic replay (what ``compact_game`` would leave)."""
    res = R.replay(sc.t.items, [A, B])
    kdir = C.kalshi_dir(root, game)
    for name in TB.REPLAY_TABLE_NAMES:
        if res.tables[name].num_rows:
            P.write_parquet(kdir / f"{name}.parquet", res.tables[name], name, already_sorted=True)
    P.atomic_write_json(kdir / "_compact.json", {"replay_hash": res.replay_hash, "no_data": False, "tickers": [A, B]})


def _scenario_for_disk() -> tuple[Sc, list]:
    sc = base("2.00")
    sc.trade(A, 80, 2.5, "no", 40, tid="p1")
    sc.delta(A, "yes", "0.8000", "-2.50", 40.01)
    sc.trade(A, 78, 1.0, "no", 60)
    sc.lifecycle(A, "determined", "yes", 90)
    finish(sc, 105)
    return sc, [st(2, "pre", 0, None)] + states_between(10, 95, 5) + [st(100, "post", 4, 0.0)]


def test_two_runs_give_identical_content_hashes():
    sc, sts = _scenario_for_disk()
    tabs = sc.tables()
    a = S.shadow_tables_for_game(tabs, GAME, sts)
    b = S.shadow_tables_for_game(tabs, GAME, sts)
    ha = {n: P.content_hash(TB.sort_table(n, t)) for n, t in a.items()}
    hb = {n: P.content_hash(TB.sort_table(n, t)) for n, t in b.items()}
    assert ha == hb and S.shadow_hash(ha) == S.shadow_hash(hb)
    assert all(t.schema.equals(TB.schema_of(n), check_metadata=False) for n, t in a.items())
    for n, t in a.items():
        keys = [tuple(r[k] for k in TB.TABLES[n].sort_key) for r in t.to_pylist()]
        assert keys == sorted(keys) and len(set(keys)) == len(keys), n
    assert a["virtual_maker"].num_rows == 4 * a["first_touch_events"].num_rows


def test_run_game_shadow_writes_verifiable_tables_and_is_idempotent(tmp_path):
    sc, sts = _scenario_for_disk()
    _write_game(tmp_path, sc)
    s1 = S.run_game_shadow(tmp_path, GAME, sts)
    assert s1["status"] == "WRITTEN" and s1["algo_version"] == S.SHADOW_ALGO_VERSION
    sdir = S.shadow_dir(tmp_path, GAME)
    assert sdir == C.game_dir(tmp_path, GAME) / "derived" / "v1" / "shadow"
    cj = json.loads((C.kalshi_dir(tmp_path, GAME) / "_compact.json").read_text())
    assert s1["replay_hash"] == cj["replay_hash"] and (sdir / "_shadow.json").exists()
    for name, info in s1["tables"].items():
        v = P.verify_parquet(sdir / info["file"], name, expected_content_hash=info["content_hash"],
                             expected_sha256=info["sha256"])
        assert v.ok and v.rows == info["rows"], (name, v.errors)
    assert set(s1["tables"]) == {"first_touch_events", "virtual_maker", "latency_counterfactuals", "wick_support"}
    assert s1["shadow_hash"] == S.shadow_hash(s1["table_hashes"])
    assert s1["counts"]["first_touch"]["80/BID_GE_T"] == 1 and s1["counts"]["certainty"] == {"CERTAIN": 9}
    assert s1["counts"]["virtual_maker"]["80/BID_GE_T/L0"] == {S.CLASS_CERTAIN: 1}
    mt = {p.name: p.stat().st_mtime_ns for p in sdir.iterdir()}
    s2 = S.run_game_shadow(tmp_path, GAME, sts)
    assert s2["status"] == "UNCHANGED" and s2["shadow_hash"] == s1["shadow_hash"]
    assert {p.name: p.stat().st_mtime_ns for p in sdir.iterdir()} == mt                 # nothing rewritten
    # forcing a recompute reproduces the same content (and the same bytes, same pyarrow)
    s3 = S.run_game_shadow(tmp_path, GAME, sts, force=True)
    assert s3["status"] == "WRITTEN" and s3["shadow_hash"] == s1["shadow_hash"]
    assert {n: i["sha256"] for n, i in s3["tables"].items()} == {n: i["sha256"] for n, i in s1["tables"].items()}
    # different ESPN input -> new fingerprint -> recomputed
    s4 = S.run_game_shadow(tmp_path, GAME, sts[:-1])
    assert s4["status"] == "WRITTEN" and s4["inputs_fingerprint"] != s1["inputs_fingerprint"]
    # a damaged output is repaired on the next run
    (sdir / "virtual_maker.parquet").write_bytes(b"junk")
    s5 = S.run_game_shadow(tmp_path, GAME, sts[:-1])
    assert s5["status"] == "WRITTEN" and P.verify_parquet(sdir / "virtual_maker.parquet", "virtual_maker").ok
    # a changed replay_hash (new compaction) is a new input
    res = R.replay(sc.t.items, [A, B])
    P.atomic_write_json(C.kalshi_dir(tmp_path, GAME) / "_compact.json",
                        {"replay_hash": "f" * 64, "no_data": False, "tickers": [A, B]})
    assert S.run_game_shadow(tmp_path, GAME, sts[:-1])["status"] == "WRITTEN"
    assert res.replay_hash != "f" * 64


def test_run_game_shadow_write_false_touches_nothing_and_missing_compaction_is_reported(tmp_path):
    sc, sts = _scenario_for_disk()
    assert S.run_game_shadow(tmp_path, GAME, sts)["status"] == "NOT_COMPACTED"
    _write_game(tmp_path, sc)
    s = S.run_game_shadow(tmp_path, GAME, sts, write=False)
    assert s["status"] == "COMPUTED" and not S.shadow_dir(tmp_path, GAME).exists()
    assert s["shadow_hash"] == S.run_game_shadow(tmp_path, GAME, sts)["shadow_hash"]
    assert S.run_game_shadow(tmp_path, {**GAME, "game_key": "KXNBAGAME-26OCT06OTHERZZ"}, sts)["status"] == "NOT_COMPACTED"


def test_run_game_shadow_with_nothing_to_report_writes_no_files(tmp_path):
    sc = Sc()
    prelude(sc)
    sc.delta(B, "yes", "0.1000", "1.00", 105)
    _write_game(tmp_path, sc)
    s = S.run_game_shadow(tmp_path, GAME, states())
    # bid 75 / ask 82 only reaches the MID 77/78 definitions: 2 first touches, never a table of zero rows
    assert s["status"] == "WRITTEN" and set(s["tables"]) >= {"first_touch_events", "virtual_maker"}
    assert S.run_game_shadow(tmp_path, GAME, states())["status"] == "UNCHANGED"


def test_run_game_shadow_over_a_real_compacted_tape(tmp_path):
    """End to end: frames -> TapeWriter -> compact_game -> run_game_shadow."""
    clock = FakeClock(wall_ns=at(0) - 1_000_000)
    w = tape_writer(tmp_path, clock, rotate_s=1e9)
    w.new_connection()

    def put(f):
        w.append(T.KIND_WS_FRAME, json.dumps(f).encode())

    put(snap(1, 1, A, yes=[("0.7500", "5.00")], no=[("0.1800", "9.00")]))
    put(snap(1, 2, B, yes=[("0.1700", "5.00")], no=[("0.7500", "5.00")]))
    clock.wall += 30 * 1_000_000_000
    put(delta(1, 3, A, "yes", "0.8000", "2.00"))
    clock.wall += 5 * 1_000_000_000
    put(trade(9, A, trade_id="x", yes_price_dollars="0.7900", no_price_dollars="0.2100", count_fp="1.00", taker_side="no"))
    clock.wall += 70 * 1_000_000_000
    put(delta(1, 4, B, "yes", "0.1000", "1.00"))
    w.close()
    r = C.compact_game(tmp_path, GAME)
    assert r.ok and r.status == "WRITTEN"
    sts = [st(2, "pre", 0, None)] + states_between(10, 60, 5) + [st(100, "post", 4, 0.0)]
    s = S.run_game_shadow(tmp_path, GAME, sts)
    assert s["status"] == "WRITTEN" and s["replay_hash"] == r.replay_hash
    vm = P.read_parquet(S.shadow_dir(tmp_path, GAME) / "virtual_maker.parquet").to_pylist()
    row = [x for x in vm if x["threshold"] == 80 and x["definition"] == "BID_GE_T" and x["latency_ms"] == 0][0]
    assert row["fill_class"] == S.CLASS_CERTAIN and row["queue_ahead_h"] == 200
    assert S.run_game_shadow(tmp_path, GAME, sts)["status"] == "UNCHANGED"


# ------------------------------------------------------------------ an independent reference model on random scripts


def _random_script(rng, low_print_p=0.02, print_p=0.38, cancel80=0.0):
    """A random but physically valid script on A's book (levels never negative, bid < ask), plus prints."""
    yes = {74: 400, 77: 300, 79: 200}
    no = {18: 900, 17: 500}
    ev = [{"t": 0.0, "kind": "snapshot", "yes": dict(yes), "no": dict(no)}]
    t, tid = 0.0, 0

    def push(e):
        ev.append(e)

    while t < 240:
        t = round(t + rng.choice([0.01, 0.05, 0.3, 0.9, 2.0]), 3)
        r = rng.random()
        if r >= 1 - print_p:
            r = 0.99                                           # (a print branch)
        elif r >= 0.62:
            r = 0.55
        if r < 0.30:                                           # a bid arrives
            p = rng.randrange(76, 84)
            if p + max(no) < 100:
                q = rng.randrange(1, 4) * 100
                yes[p] = yes.get(p, 0) + q
                push({"t": t, "kind": "delta", "side": "yes", "p": p, "q": q})
        elif r < 0.50:                                         # a cancel
            if len(yes) > 1:
                p = 80 if (80 in yes and rng.random() < cancel80) else rng.choice(sorted(yes))
                q = rng.randrange(1, yes[p] // 100 + 1) * 100 if yes[p] >= 100 else yes[p]
                yes[p] -= q
                if not yes[p]:
                    del yes[p]
                push({"t": t, "kind": "delta", "side": "yes", "p": p, "q": -q})
        elif r < 0.62:                                         # the NO side moves (the ask)
            if rng.random() < 0.5:
                n = rng.randrange(13, 20)
                if n + max(yes) < 100:
                    no[n] = no.get(n, 0) + 300
                    push({"t": t, "kind": "delta", "side": "no", "p": n, "q": 300})
            elif len(no) > 1:
                n = rng.choice(sorted(no))
                q = no.pop(n)
                push({"t": t, "kind": "delta", "side": "no", "p": n, "q": -q})
        else:                                                  # a print (and usually its book reduction)
            tid += 1
            p = rng.randrange(77, 83) if rng.random() < low_print_p else rng.choice([80, 80, 80, 81, 82])
            taker = rng.choice(["no", "no", "yes"])
            qty = rng.randrange(1, 7) * 50
            extra = {}
            if rng.random() < 0.08:
                extra["is_block_trade"] = True
            push({"t": t, "kind": "trade", "p": p, "q": qty, "taker": taker, "id": f"t{tid}", "extra": extra})
            if rng.random() < 0.15:
                push({"t": round(t + 0.001, 3), "kind": "trade", "p": p, "q": qty, "taker": taker, "id": f"t{tid}",
                      "extra": extra})                         # a duplicate frame of the same trade
            if taker == "no" and p in yes and yes[p] >= qty and (len(yes) > 1 or yes[p] > qty) and rng.random() < 0.8:
                yes[p] -= qty
                if not yes[p]:
                    del yes[p]
                push({"t": round(t + 0.01, 3), "kind": "delta", "side": "yes", "p": p, "q": -qty})
                t = round(t + 0.01, 3)
    return ev


def _apply_script(ev) -> Sc:
    sc = Sc()
    for e in ev:
        if e["kind"] == "snapshot":
            sc.snapshot(A, [(f"{p / 100:.4f}", f"{q / 100:.2f}") for p, q in sorted(e["yes"].items())],
                        [(f"{p / 100:.4f}", f"{q / 100:.2f}") for p, q in sorted(e["no"].items())], e["t"])
            sc.snapshot(B, [("0.1700", "5.00")], [("0.7500", "5.00")], e["t"] + 0.001)
        elif e["kind"] == "delta":
            sc.delta(A, e["side"], f"{e['p'] / 100:.4f}", f"{e['q'] / 100:.2f}", e["t"])
        else:
            sc.trade(A, e["p"], e["q"] / 100, e["taker"], e["t"], tid=e["id"], **e["extra"])
    return sc


def _reference(ev, T, L_ms, size, t_end=250.0):
    """Re-derive the virtual maker result for A from the script alone (no replay tables, no shared code)."""
    px = T
    yes, no = {}, {}
    states = []                         # after each event: (t, bid, ask, yes[T], index)
    for idx, e in enumerate(ev):
        if e["kind"] == "snapshot":
            yes, no = dict(e["yes"]), dict(e["no"])
        elif e["kind"] == "delta":
            d = yes if e["side"] == "yes" else no
            d[e["p"]] = d.get(e["p"], 0) + e["q"]
            if not d[e["p"]]:
                del d[e["p"]]
        bid, ask = max(yes), 100 - max(no)
        states.append((e["t"], bid, ask, yes.get(px, 0)))
    # the first touch: a book change at/after tip-off (t=10) with bid >= T, or the state in force at t=10
    touch_t = touch_idx = None
    for idx, e in enumerate(ev):
        if e["kind"] in ("snapshot", "delta") and e["t"] >= 10 and states[idx][1] >= px:
            touch_t, touch_idx = e["t"], idx
            break
    last_before_10 = max((i for i, e in enumerate(ev) if e["t"] <= 10), default=None)
    if last_before_10 is not None and states[last_before_10][1] >= px and (touch_t is None or touch_t > 10):
        touch_t, touch_idx = 10.0, last_before_10
    if touch_t is None:
        return None
    t_p = round(touch_t + L_ms / 1000, 3)
    p = max(i for i, e in enumerate(ev) if e["t"] <= t_p)
    if L_ms == 0 and touch_t >= 10 and ev[touch_idx]["t"] == touch_t:
        p = touch_idx
    _t, bid, ask, q0 = states[p]
    if ask <= px:
        return {"fill_class": S.CLASS_CROSS}
    # end of life: the first book state at/after placement with mid >= 85, else the final at t_end
    end_idx, end_reason = len(ev), "GAME_END"
    for i in range(p, len(ev)):
        if ev[i]["kind"] in ("snapshot", "delta") and (states[i][1] * 2 >= 170 or states[i][1] + states[i][2] >= 170) \
                and ev[i]["t"] <= t_end:
            end_idx, end_reason = i, "PRICE_85"
            break
    cum_p = cum_r = n_at = n_below = 0
    certain = False
    seen = set()
    for i in range(p + 1, len(ev)):
        e = ev[i]
        if e["t"] >= t_end and end_reason == "GAME_END":
            break
        if i >= end_idx and end_reason == "PRICE_85":
            break
        if e["kind"] == "delta" and e["side"] == "yes" and e["p"] == px and e["q"] < 0:
            cum_r += -e["q"]
        elif e["kind"] == "trade":
            if e["id"] in seen:
                continue
            seen.add(e["id"])
            if e["taker"] != "no" or e["extra"].get("is_block_trade"):
                continue
            if e["p"] < px:
                certain, n_below = True, n_below + 1
            elif e["p"] == px:
                n_at += 1
                cum_p += e["q"]
    unexpl = max(0, cum_r - cum_p)
    clamp = lambda v: max(0, min(size, v))
    if certain:
        fills = (size, size, size)
    else:
        fills = (clamp(cum_p - q0), clamp(cum_p - max(0, q0 - unexpl // 2)), clamp(cum_p - max(0, q0 - unexpl)))
    cls = (S.CLASS_CERTAIN if certain else S.CLASS_HIGH if fills[0] > 0 else S.CLASS_POSSIBLE if fills[2] > 0
           else S.CLASS_NOT)
    return {"fill_class": cls, "fills": fills, "q0": q0, "end_reason": end_reason, "cum_r": cum_r, "unexpl": unexpl,
            "n_below": n_below, "n_at": n_at, "touch_t": touch_t}


@pytest.mark.parametrize("seed", range(60))
def test_random_scripts_agree_with_an_independent_reference_model(seed):
    import random
    rng = random.Random(seed)
    kind = seed % 4                                    # 0: prints below T often, 1/2: cancel heavy, few prints, 3: busy
    ev = _random_script(rng, low_print_p=1.0 if kind == 0 else 0.01, print_p=0.06 if kind in (1, 2) else 0.38,
                        cancel80=0.7 if kind in (1, 2) else 0.0)
    sc = _apply_script(ev)
    sc.delta(B, "yes", "0.1000", "1.00", 260)                                    # data outlives the final
    sts = [st(2, "pre", 0, None)] + states_between(10, 245, 5) + [st(250, "post", 4, 0.0)]
    sc.trade(B, 10, 0.01, "yes", 261, tid="filler")
    tabs = sc.tables()
    assert not any(g["end_reason"] == "CORRUPTION" for g in tabs["book_generations"].to_pylist())
    ft = S.detect_first_touches(tabs, GAME, sts, (80,))
    vm = S.virtual_maker(tabs, ft, sts, GAME, (0, 250, 1000), size_h=300)
    rows = [r for r in vm.to_pylist() if r["definition"] == "BID_GE_T"]
    ref0 = _reference(ev, 80, 0, 300)
    if ref0 is None:
        assert rows == []
        return
    assert [r["wall_ns"] for r in ft.to_pylist() if r["definition"] == "BID_GE_T" and r["row_kind"] == S.ROW_FIRST_TOUCH] \
        == [at(ref0["touch_t"])]
    assert len(rows) == 3
    for r, L in zip(rows, (0, 250, 1000)):
        ref = _reference(ev, 80, L, 300)
        assert r["fill_class"] == ref["fill_class"], (seed, L, r, ref)
        if ref["fill_class"] == S.CLASS_CROSS:
            continue
        assert fills(r) == ref["fills"], (seed, L)
        assert r["queue_ahead_h"] == ref["q0"] and r["end_reason"] == ref["end_reason"], (seed, L)
        assert (r["reductions_at_t_h"], r["unexplained_reductions_h"]) == (ref["cum_r"], ref["unexpl"]), (seed, L)
        assert (r["n_prints_below"], r["n_prints_at"]) == (ref["n_below"], ref["n_at"]), (seed, L)
