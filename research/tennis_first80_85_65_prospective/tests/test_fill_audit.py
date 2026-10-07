"""FILL-CONDITIONING BIAS AUDIT: the fillability decision must be causal (no look-ahead) and identical for winners and losers.

* truncation invariance: running the engine on a PREFIX of a random event stream yields exactly the same entry/target fills as
  the full run restricted to that prefix -> no fill is decided using later information;
* adversarial identical-prefix fixtures: the same pre-entry book + the same fill, followed by an immediate 85 winner vs a 65 loser,
  must get the same pre-entry class, the same entry class, the same fill, the same fill phase;
* the entry-side / position-side data-quality split (the old exclusion window ended at the OUTCOME time).
"""
from __future__ import annotations

import dataclasses
import json
import random

import pytest

from helpers import A, B, Sim, h
from tfx import config as C
from tfx import fillability as FA
from tfx import lifecycle as L
from tfx.match_engine import MatchEngine, PRIMARY_LABEL


def climb_to_80_fill(s, qty=3000):
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 79, 81, dt_ms=100)
    s.wait(600)
    s.sell_into_bids(A, 80, qty)


def sig(s, result="yes"):
    return s.finish(result).signal_row


# ------------------------------------------------------------------------------------------------ truncation invariance


def random_stream(seed):
    rnd = random.Random(seed)
    s = Sim(size=1250, variant=rnd.choice(["PESSIMISTIC", "PRO_RATA", "OPTIMISTIC"]))
    s.open_below(76, 78)
    mid = 77.0
    for _ in range(rnd.randint(25, 60)):
        s.wait(rnd.choice([30, 120, 400, 900]))
        mid = max(55.0, min(94.0, mid + rnd.gauss(0.5, 2.0)))
        bid, ask = int(mid) - 1, int(mid) + 1
        s.both(A, bid, ask, bq=rnd.choice([100, 800, 3000]), aq=rnd.choice([100, 800, 3000]))
        r = rnd.random()
        if r < 0.35:
            s.sell_into_bids(A, rnd.choice([bid, bid - 1, 80, 79]), rnd.choice([10, 200, 3000]))
        elif r < 0.6:
            s.buy_from_asks(A, rnd.choice([ask, ask + 1, 85, 86]), rnd.choice([10, 200, 3000]))
        if rnd.random() < 0.15:
            s.live(dt_ms=rnd.choice([100, 600]))
        # review LOW-11: the streams must also contain the awkward events a real tape has - sequence faults followed by a
        # resnapshot, prints with no taker side, a missing-update silence on the other ticker - or the invariance is only proved on
        # clean data
        q = rnd.random()
        if q < 0.06:
            s.fault(A)
            s.resnapshot(A, {bid: rnd.choice([100, 800, 3000])}, {ask: rnd.choice([100, 800, 3000])}, dt_ms=rnd.choice([50, 400]))
        elif q < 0.12:
            s.trade(A, rnd.choice([bid, ask, 80]), rnd.choice([10, 200]), rnd.choice([None, ""]))
        elif q < 0.15:
            s.resnapshot(A, {bid: 1500}, {ask: 1500}, dt_ms=30)
    return s


def fresh(s):
    return MatchEngine(s.spec, s.study_start_ns, configs=[dataclasses.replace(c) for c in s.cfgs])


ENTRY_DECISION_KEYS = ("candidate_ns", "pre_entry_fillability", "first_fill_ts", "fill_phase", "entry_queue_ahead_contracts",
                       "dq_entry_side", "entry_class", "rip_through_flag")
# entry_end_reason is only an ENTRY-DECISION field when the entry never filled (otherwise the plan legitimately ends after the first
# fill, e.g. a partial fill followed by 85 or the rest of the size), so it is compared for no-fill streams only


def decision_event_index(events, s):
    """Index of the event at which the ENTRY was decided in the full run: the first entry fill, or (never filled) the event at which
    the entry plan closed. Everything the entry classification is allowed to know exists at or before this event."""
    eng = fresh(s)
    first_fill = plan_closed = None
    for i, ev in enumerate(events):
        eng.feed(ev)
        lc = eng.lcs.get(PRIMARY_LABEL)
        if lc is None:
            continue
        if first_fill is None and lc.entry_filled_h > 0:
            first_fill = i
        if plan_closed is None and lc.t_trigger is not None and not lc.entry_open and lc.entry_end_reason is not None:
            plan_closed = i
    return first_fill if first_fill is not None else plan_closed


@pytest.mark.parametrize("seed", list(range(60)))
def test_entry_classification_is_the_same_when_all_later_events_are_removed(seed):
    """NO LOOK-AHEAD: stop the stream at the event where the entry was decided (and call finish there). Every entry-side field,
    the pre-entry class and the entry class must equal the full-stream result. If any of them used the later price path,
    removing that path would change it."""
    s = random_stream(seed)
    events = s.events
    idx = decision_event_index(events, s)
    if idx is None:
        pytest.skip("no entry decision in this random stream")
    full = fresh(s)
    for ev in events:
        full.feed(ev)
    frow = full.finish(events[-1].t + 10 * 10**9).signal_row
    part = fresh(s)
    for ev in events[: idx + 1]:
        part.feed(ev)
    prow = part.finish(events[idx].t).signal_row
    if frow is None or prow is None:
        pytest.skip("candidate not simulated")
    keys = ENTRY_DECISION_KEYS + tuple(k for k in frow if k.startswith("pre_"))
    if frow.get("filled_contracts") == 0:
        keys += ("entry_end_reason",)
    for k in keys:
        assert frow.get(k) == prow.get(k), (seed, k, frow.get(k), prow.get(k))


def test_the_random_streams_actually_exercise_fills_and_no_fills():
    fills = nofills = faults = sideless = resnaps = 0
    for seed in range(60):
        s = random_stream(seed)
        eng = fresh(s)
        for ev in s.events:
            eng.feed(ev)
        faults += sum(1 for e in s.events if type(e).__name__ == "FaultEv")
        resnaps += sum(1 for e in s.events if type(e).__name__ == "SnapshotEv")
        sideless += sum(1 for e in s.events if type(e).__name__ == "TradeEv" and e.taker_side not in ("yes", "no"))
        lc = eng.lcs.get(PRIMARY_LABEL)
        if lc is not None:
            fills += lc.entry_filled_h > 0
            nofills += lc.entry_filled_h == 0
    assert fills >= 5 and nofills >= 5, (fills, nofills)       # the invariance test is vacuous otherwise
    assert faults >= 10 and sideless >= 10 and resnaps >= 20, (faults, sideless, resnaps)


# ------------------------------------------------------------------------------------------------ adversarial identical prefixes


def branch(s, kind):
    if kind == "WIN":
        s.both(A, 84, 86, dt_ms=300)
        s.buy_from_asks(A, 85, 4000, dt_ms=10)
        return sig(s, "yes")
    s.both(A, 62, 64, dt_ms=500, bq=100_000)
    s.beat(2000)
    return sig(s, "no")


FILL_KEYS = ("entry_class", "pre_entry_fillability", "entry_vwap_c", "filled_contracts", "fill_phase", "first_fill_ts",
             "entry_queue_ahead_contracts", "entry_execution_confidence", "dq_entry_side", "candidate_ns")


def test_identical_prefix_with_a_fill_gets_the_same_entry_class_for_winner_and_loser():
    rows = {}
    for kind in ("WIN", "LOSS"):
        s = Sim()
        climb_to_80_fill(s)
        rows[kind] = branch(s, kind)
    for k in FILL_KEYS:
        assert rows["WIN"][k] == rows["LOSS"][k], k
    assert rows["WIN"]["entry_class"] == "ACTUAL_FILL" and rows["WIN"]["barrier_outcome"] == "TARGET_ALL"
    assert rows["LOSS"]["barrier_outcome"] == "STOP_ALL"
    for k in [k for k in rows["WIN"] if k.startswith("pre_")]:
        assert rows["WIN"][k] == rows["LOSS"][k], k          # every pre-entry feature identical


def test_identical_pre_entry_state_with_no_fill_gets_the_same_pre_entry_class():
    out = {}
    for kind in ("RIP_UP", "FALL"):
        s = Sim()
        s.open_below(76, 78)
        s.both(A, 78, 80, dt_ms=1000)
        s.beat(300)
        if kind == "RIP_UP":
            s.both(A, 89, 91, dt_ms=200)
            out[kind] = sig(s, "yes")
        else:
            s.both(A, 62, 64, dt_ms=200, bq=100_000)
            out[kind] = sig(s, "no")
    for k in [k for k in out["RIP_UP"] if k.startswith("pre_")] + ["candidate_ns"]:
        assert out["RIP_UP"][k] == out["FALL"][k], k
    assert out["RIP_UP"]["filled_contracts"] == 0 == out["FALL"]["filled_contracts"]
    # the two no-fill classes differ ONLY because one market escaped above 80 while our bid was live (an observed event), not
    # because of any fillability judgement
    assert out["RIP_UP"]["entry_class"] == "RIP_THROUGH_NO_FILL" and out["FALL"]["entry_class"] == "NO_FILL_OTHER"


def test_pullback_fill_after_an_escape_is_a_real_fill_labelled_post_escape_not_hidden():
    for kind in ("WIN", "LOSS"):
        s = Sim()
        s.open_below(76, 78)
        s.both(A, 78, 80, dt_ms=1000)
        s.beat(300)
        s.both(A, 82, 84, dt_ms=500)                                    # escape above 80: best bid 82 > 80
        s.both(A, 79, 81, dt_ms=2000)                                   # ... then back down through our resting bid
        s.sell_into_bids(A, 79, 4000, dt_ms=50)                         # prints at 79: a REAL fill of the resting order
        row = branch(s, kind)
        assert row["entry_class"] == "ACTUAL_FILL" and row["fill_phase"] == "POST_ESCAPE_PULLBACK"


def test_fill_before_any_escape_is_pre_escape():
    s = Sim()
    climb_to_80_fill(s)
    assert branch(s, "WIN")["fill_phase"] == "PRE_ESCAPE"


# ------------------------------------------------------------------------------------------------ pre-entry features


def test_pre_entry_velocity_and_flow_features_use_only_the_past():
    s = Sim()
    s.pre()
    s.snapshot(A, {70: 1000}, {72: 1000}, dt_ms=1)
    s.snapshot(B, {28: 1000}, {30: 1000}, dt_ms=1)
    s.wait(5000)
    s.pre()
    s.wait(60_000)
    s.live()
    s.both(A, 75, 77, dt_ms=1000)                                      # mid 76 (<= 77 and <= 78, > 75)
    s.sell_into_bids(A, 78, 900, dt_ms=20_000)                         # taker sells 20 s later (inside the 30 s window)
    s.both(A, 78, 80, dt_ms=4000)                                      # trigger 4 s after the last mid <= 77
    r = s.finish("yes")
    row = r.signal_row
    assert row["pre_t_since_le77_s"] == pytest.approx(24.0, abs=0.1)
    assert row["pre_t_since_le78_s"] == pytest.approx(24.0, abs=0.1)
    assert row["pre_sell_through_30s"] == pytest.approx(900)
    assert row["pre_buy_30s"] == 0
    assert row["pre_spread_c"] == pytest.approx(2.0)
    assert row["pre_entry_fillability"] == FA.HIGH                     # spread 2, time since <=77 is 24 s, sells 900 >= 625


def test_a_jump_through_the_region_is_not_high_confidence_even_with_flow():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 75, 77, dt_ms=1000)                                      # mid 76
    s.sell_into_bids(A, 76, 3000, dt_ms=300)
    s.both(A, 78, 80, dt_ms=200)                                       # trigger 0.5 s after the mid was <= 77: a jump
    assert s.finish("yes").signal_row["pre_entry_fillability"] == FA.LOW


def test_too_little_history_is_indeterminate_not_guessed():
    f = FA.pre_entry_features(10 * 10**9, [(9 * 10**9, 15800)], [], spread_c=1.0, bid_depth_best_h=1, bid79_h=1, bid80_h=1,
                              ask_depth3_h=1, requested_h=125000)
    assert FA.classify_pre_entry(f) == FA.INDETERMINATE
    f2 = dict(f, spread_c=None)
    assert FA.classify_pre_entry(f2) == FA.INDETERMINATE


def test_feature_table_marks_every_future_quantity_as_unavailable():
    unavailable = [name for name, _when, ok in FA.FEATURE_TABLE if not ok]
    assert any("later decline" in n for n in unavailable) and any("future" in n for n in unavailable)
    assert all(ok for name, _w, ok in FA.FEATURE_TABLE if name.startswith(("t_since", "n_quote", "spread", "sell_through")))


# ------------------------------------------------------------------------------------------------ DQ split


def test_gap_before_the_fill_makes_the_entry_class_indeterminate():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(400)
    s.fault(A, "GAP", dt_ms=100)                                        # the entry window is corrupted
    s.resnapshot(A, {78: 1000}, {80: 1000}, dt_ms=500)
    s.sell_into_bids(A, 79, 5000, dt_ms=500)
    row = sig(s, "yes")
    assert row["entry_class"] == "INDETERMINATE" and "ORDERBOOK_GAP" in json.loads(row["dq_entry_side"])


def test_gap_after_the_fill_keeps_the_actual_fill_and_censors_only_the_outcome():
    s = Sim()
    climb_to_80_fill(s)
    s.beat(300)
    s.fault(A, "GAP", dt_ms=100)                                        # AFTER the fill: the position's path is not fully observed
    s.resnapshot(A, {78: 1000}, {80: 1000}, dt_ms=500)
    row = sig(s, "yes")
    assert row["entry_class"] == "ACTUAL_FILL"                          # the fill itself is unaffected
    assert row["outcome_censored"] is True and "ORDERBOOK_GAP" in json.loads(row["dq_position_side"])
    assert json.loads(row["dq_entry_side"]) == []


def test_flag_times_come_from_the_lifecycle_clock():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(300)
    s.trade(A, 79, 5000, None)
    lc = s.lc
    assert "TRADE_SIDE_MISSING" in lc.flags and lc.flags.first_t["TRADE_SIDE_MISSING"] > lc.t_trigger


# ------------------------------------------------------------------------------------------------ fast candle + attribution


def test_fast_candle_audit_fields_79_to_90_with_a_proven_fill():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.wait(300)
    s.sell_into_bids(A, 79, 3000)
    s.both(A, 84, 86, dt_ms=300)
    s.buy_from_asks(A, 85, 2000, dt_ms=10)
    s.both(A, 90, 92, dt_ms=300)
    row = sig(s, "yes")
    assert row["trigger_bar_high_ge85"] and row["trigger_bar_high_ge87"] and row["trigger_bar_high_ge90"]
    assert row["order_live_before_mid85"] is True and row["fill_before_mid85"] is True
    assert row["entry_class"] == "ACTUAL_FILL" and row["barrier_outcome"] == "TARGET_ALL"


def test_fast_candle_where_85_arrives_before_our_order_is_even_live_is_no_trade():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 89, 91, dt_ms=100)                                        # 100 ms < the 250 ms submit latency
    row = sig(s, "yes")
    assert row["order_live_before_mid85"] is False and row["fill_before_mid85"] is False
    assert row["entry_class"] == "RIP_THROUGH_NO_FILL"


def test_contract_attribution_counts_partial_target_then_stop_exactly():
    s = Sim(size=1000)
    climb_to_80_fill(s, 5000)
    s.both(A, 84, 86, dt_ms=300)
    s.buy_from_asks(A, 85, 400, dt_ms=10)                               # 400 of 1000 exit at the target
    s.wait(3000)
    s.both(A, 62, 64, dt_ms=500, bq=100_000)
    s.beat(2000)
    row = sig(s, "no")
    tq, sq = row["ca_target_qty_h"], row["ca_stop_qty_h"]
    assert tq == h(400) and sq == h(600)
    assert (row["ca_net_target_micro"] + row["ca_net_stop_micro"]) / 1e6 == pytest.approx(row["net_pnl_usd"], abs=2e-6)
    w_c = row["ca_net_target_micro"] / tq / 100.0                       # cents per contract that exited on the target
    l_c = -row["ca_net_stop_micro"] / sq / 100.0                        # cents per contract that exited on the stop
    assert w_c == pytest.approx(5 - 0.28 - 0.223125, abs=1e-3)          # +5c less maker fees at 80 and 85
    assert l_c > 15                                                     # a 15c nominal loss + slippage + fees
