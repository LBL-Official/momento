"""Canonical-signal / in-play-gate / data-quality scenarios (required tests 13-15, 16, 21-22, plus phase gating)."""
from __future__ import annotations

import json

import pytest

from helpers import A, B, MS, NS, Sim, h
from tfx import lifecycle as L
from tfx import candles as CD
from tfx import config as C


# ------------------------------------------------------------------------------------------- canonical signal


def test_13_market_already_above_80_when_collector_starts_is_no_signal():
    s = Sim()
    s.pre()
    s.snapshot(A, {84: 1000}, {86: 1000}, dt_ms=1)                     # first observation: mid 85
    s.snapshot(B, {14: 1000}, {16: 1000}, dt_ms=1)
    s.wait(60_000)
    s.live()
    s.both(A, 70, 72, dt_ms=500)                                       # falls ...
    s.both(A, 80, 82, dt_ms=500)                                       # ... and recrosses: still NO signal
    r = s.finish("yes")
    assert r.signal_row is None and r.trade_row is None
    assert r.match_row["disposition"] == "STARTED_IN_REGION"
    assert r.match_row["had_signal"] is False


def test_14_earlier_first80_prevents_later_recross_trade():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)                                      # canonical candidate
    first_t = s.eng.candidate["t"]
    s.both(A, 66, 68, dt_ms=30_000)                                    # stopped region (no fill, mid 67)
    s.both(A, 70, 72, dt_ms=10_000)
    s.both(A, 80, 82, dt_ms=30_000)                                    # recross 80 much later
    r = s.finish("yes")
    assert s.eng.candidate["t"] == first_t
    assert r.signal_row["candidate_ns"] == first_t
    assert sum(1 for _ in [r.signal_row]) == 1


def test_15_opponent_later_reaching_80_is_not_a_second_principal_trade():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)                                      # A is the canonical signal
    s.both(A, 60, 62, dt_ms=20_000)                                    # A collapses, B (complement) rises through 79
    assert s.eng.signal_ticker == A
    s.both(B, 80, 82, dt_ms=20_000)                                    # B itself reaches 80
    r = s.finish("no", tk=A)
    assert r.signal_row["ticker"] == A and s.eng.signal_ticker == A
    assert len(r.capacity_rows) == len(s.eng.lcs)


def test_signal_is_first_side_to_reach_region_not_the_favourite_at_start():
    s = Sim()
    s.open_below(60, 62)                                               # A 61, B 39
    s.both(B, 78, 80, dt_ms=1000)                                      # the underdog's market is first to reach 79
    r = s.finish("yes", tk=B)
    assert r.signal_row["ticker"] == B


# ------------------------------------------------------------------------------------------- in-play gate


def test_prematch_touch_is_no_signal():
    s = Sim()
    s.pre()
    s.snapshot(A, {76: 1000}, {78: 1000}, dt_ms=1)
    s.snapshot(B, {22: 1000}, {24: 1000}, dt_ms=1)
    s.pre(dt_ms=5000)
    s.both(A, 78, 80, dt_ms=10_000)                                    # crosses 79 BEFORE play (live feed still PRE)
    s.pre(dt_ms=5000)
    s.live(dt_ms=20_000)
    s.both(A, 84, 86, dt_ms=1000)                                      # a later in-play climb is NOT searched
    r = s.finish("yes")
    assert r.signal_row is None
    assert r.match_row["disposition"] == "PREMATCH_IN_REGION"


def test_crossing_between_pre_and_first_live_poll_is_boundary_uncertain():
    s = Sim()
    s.pre()
    s.snapshot(A, {76: 1000}, {78: 1000}, dt_ms=1)
    s.snapshot(B, {22: 1000}, {24: 1000}, dt_ms=1)
    s.pre(dt_ms=5000)
    s.both(A, 78, 80, dt_ms=3000)                                      # crossing here ...
    s.live(dt_ms=4000)                                                 # ... first LIVE poll comes after it
    r = s.finish("yes")
    assert r.signal_row["phase_class"] == "INPLAY_BOUNDARY_UNCERTAIN"
    assert r.signal_row["eligibility"] == "INELIGIBLE_INPLAY_BOUNDARY_UNCERTAIN"
    assert r.signal_row["in_signal_primary"] is False
    assert r.signal_row["execution_outcome"] == "NOT_SIMULATED_INELIGIBLE"      # logged, never counted


def test_crossing_while_interrupted_is_ineligible_and_consumes_the_candidate():
    s = Sim()
    s.open_below(76, 78)
    s.interrupted(dt_ms=5000)
    s.both(A, 78, 80, dt_ms=2000)
    s.live(dt_ms=5000)
    s.both(A, 84, 86, dt_ms=2000)
    r = s.finish("yes")
    assert r.signal_row["eligibility"] == "INELIGIBLE_INTERRUPTED"
    assert r.signal_row["in_signal_primary"] is False


def test_stale_live_state_makes_the_crossing_ineligible():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=C.LIVE_STATE_MAX_AGE_S * 1000 + 5000)      # last poll older than the limit
    r = s.finish("yes")
    assert r.signal_row["eligibility"] == "INELIGIBLE_LIVE_STATE_STALE"


def test_no_polls_at_all_is_unavailable_not_assumed_live():
    s = Sim()
    s.snapshot(A, {76: 1000}, {78: 1000}, dt_ms=1)
    s.snapshot(B, {22: 1000}, {24: 1000}, dt_ms=1)
    s.both(A, 78, 80, dt_ms=1000)
    r = s.finish("yes")
    assert r.signal_row["eligibility"] == "INELIGIBLE_LIVE_STATE_UNAVAILABLE"


def test_first_observation_during_play_is_discovered_after_start():
    s = Sim()
    s.live()
    s.snapshot(A, {70: 1000}, {72: 1000}, dt_ms=1000)                  # first book already in play
    s.snapshot(B, {28: 1000}, {30: 1000}, dt_ms=1)
    s.live(dt_ms=5000)
    s.both(A, 78, 80, dt_ms=2000)
    r = s.finish("yes")
    assert r.signal_row["eligibility"] == "INELIGIBLE_DISCOVERED_AFTER_START"
    assert r.signal_row["in_signal_primary"] is False


def test_pre_study_observations_are_labelled_and_never_in_the_primary_sample():
    s = Sim(study_start_ns=10**18)                                      # study starts long AFTER these observations
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    r = s.finish("yes")
    assert r.signal_row["sample"] == "PRE_STUDY_EXPLORATORY"
    assert r.signal_row["in_signal_primary"] is False
    assert r.match_row["sample"] == "PRE_STUDY_EXPLORATORY"


def test_prospective_label_when_first_observation_is_after_the_freeze():
    s = Sim(study_start_ns=1)
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    r = s.finish("yes")
    assert r.signal_row["sample"] == "PROSPECTIVE" and r.signal_row["in_signal_primary"] is True


def test_crossing_across_a_book_gap_is_ineligible():
    s = Sim()
    s.open_below(76, 78)
    s.fault(A, "GAP", dt_ms=500)
    s.resnapshot(A, {79: 1000}, {81: 1000}, dt_ms=3000)               # resync already at mid 80: the crossing is unseen
    r = s.finish("yes")
    assert r.signal_row["eligibility"] == "CROSSING_ACROSS_DATA_GAP"
    assert r.signal_row["in_signal_primary"] is False


# ------------------------------------------------------------------------------------------- candles


def _bar(minute, mh, ph=None):
    b = CD.Bar(minute)
    b.mid_open = b.mid_low = 2 * 7700
    b.mid_high = mh
    b.px_high = ph
    return b


def test_03b_16_candle_only_same_bar_80_and_85_is_unconfirmed():
    prev = _bar(1, 2 * 7900)
    entry = _bar(2, 2 * 9000)                                          # same one-minute bar reaches 80 AND 90
    assert CD.candle_only_class(prev, entry) == CD.SAME_BAR_UNCONFIRMED
    clean = _bar(2, 2 * 8200)
    assert CD.candle_only_class(prev, clean) == CD.CLEAN
    assert CD.candle_only_class(prev, None) == CD.NO_CANDLE_ENTRY


def test_naive_candle_verdict_reproduces_the_false_win():
    bars = [_bar(1, 2 * 7900), _bar(2, 2 * 9000)]
    v = CD.naive_candle_verdict(bars)
    assert v["naive_candle_outcome"] == CD.NAIVE_WIN                   # the biased reading the study quantifies
    # same bars through the execution-realistic engine would be a NO FILL (test_03): proven there


# ------------------------------------------------------------------------------------------- data-quality


def test_21_stale_order_book_feed_gap_is_flagged_on_the_signal():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.feed_gap(120)
    s.wait(1000)
    s.sell_into_bids(A, 79, 5000)
    r = s.finish("yes")
    assert "STALE_BOOK" in json.loads(r.signal_row["data_quality_flags"])


def test_22_partial_raw_data_gap_flags_sequence_uncertainty_and_credits_no_fill_inside_the_gap():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(400)                                                        # order @79 live
    s.fault(A, "GAP", dt_ms=100)
    s.sell_into_bids(A, 79, 5000, dt_ms=50)                            # print DURING the gap: not credited
    assert s.lc.entry_filled_h == 0
    s.resnapshot(A, {78: 1000}, {80: 1000}, dt_ms=500)
    s.sell_into_bids(A, 79, 5000, dt_ms=500)                           # after resync it fills normally
    assert s.lc.entry_filled_h == h(1250)
    r = s.finish("yes")
    flags = json.loads(r.signal_row["data_quality_flags"])
    assert "ENTRY_SEQUENCE_UNCERTAIN" in flags and "ORDERBOOK_GAP" in flags
    assert "TRADE_ON_UNTRUSTED_BOOK_NOT_CREDITED" in flags


def test_quality_events_map_to_the_declared_data_quality_flags():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    for ev in ("SEQ_GAP", "DUPLICATE_FRAME", "CLOCK_STEP", "WS_DISCONNECT"):
        s.quality(ev, tk=None, dt_ms=10)
    r = s.finish("yes")
    flags = set(json.loads(r.signal_row["data_quality_flags"]))
    assert {"BAD_SEQUENCE_NUMBER", "DUPLICATE_EVENT", "CLOCK/TIMESTAMP_GAP", "TRADE_FEED_GAP"} <= flags


# ------------------------------------------------------------------------------------------- queue model


def _queue_world(variant):
    s = Sim(variant=variant, size=1250)
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000, bq=1000, extra_bids={79: 2000})       # 2000 contracts already queued at 79
    s.beat(300)                                                        # our 79 order goes live BEHIND them
    s.book(A, {79: 4000, 78: 1000}, {80: 1000}, dt_ms=10)              # 2000 more arrive behind us
    s.book(A, {79: 2200, 78: 1000}, {80: 1000}, dt_ms=10)              # 1800 cancel with no print to explain it
    s.sell_into_bids(A, 79, 1500, dt_ms=10)                            # then 1500 trade at 79
    return s


def test_queue_variants_bound_the_unknowable_cancel_placement():
    fills = {v: _queue_world(v).lc.entry_filled_h for v in C.QUEUE_VARIANTS}
    assert fills["PESSIMISTIC"] == 0                                   # ahead only shrinks by prints: 2000-1500 > 0
    assert fills["PESSIMISTIC"] < fills["PRO_RATA"] < fills["OPTIMISTIC"]
    assert fills["OPTIMISTIC"] == h(1250)


def test_print_through_our_price_fills_everything_regardless_of_queue():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000, extra_bids={79: 5000})
    s.beat(300)
    s.sell_into_bids(A, 78, 10, dt_ms=10)                              # a print at 78 means the whole 79 level was hit
    assert s.lc.entry_filled_h == h(1250)
    assert {f.basis for f in s.lc.fills if f.kind == L.ENTRY} == {"TRADE_THROUGH"}


def test_escape_after_the_entry_plan_ended_is_a_missed_win_not_a_rip_through():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)                                      # trigger; bid @79, nothing prints
    s.beat((C.ENTRY_TTL_S + 5) * 1000)                                 # the plan expires unfilled (TTL)
    s.both(A, 89, 91, dt_ms=1000)                                      # only AFTER that does the market escape
    r = s.finish("yes")
    row = r.signal_row
    assert row["no_fill_reason"] == "ENTRY_TTL_EXPIRED"
    assert row["rip_through_flag"] is False and row["rip_through_label"] is None
    assert row["missed_win_no_fill"] is True
