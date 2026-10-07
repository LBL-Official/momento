"""Execution-realism scenarios (required tests 1-12, 23-25, 28-29). Each drives the real MatchEngine."""
from __future__ import annotations

import json

import pytest

from helpers import A, B, Sim, h
from tfx import lifecycle as L


def climb_and_fill_at_80(sim, qty=3000):
    """78/80 (mid 79: trigger) -> 79/81 (mid 80: climb) -> a sell print at 80 fills the amended 80 bid."""
    sim.open_below(76, 78)
    sim.both(A, 78, 80, dt_ms=1000)                                   # trigger: mid 79.0 (order @79 live at +250ms)
    sim.both(A, 79, 81, dt_ms=100)                                    # mid 80.0 -> climb decision (amend effective +250ms)
    sim.wait(600)
    sim.sell_into_bids(A, 80, qty)                                    # prints at 80: the amended 80 bid is first in line


def test_01_clean_78_79_80_actual_fill_then_85_target_fill_is_winner():
    s = Sim()
    climb_and_fill_at_80(s)
    lc = s.lc
    assert lc.entry_filled_h == h(1250)
    assert {f.price for f in lc.fills if f.kind == L.ENTRY} == {8000}
    s.both(A, 84, 86, dt_ms=300)                                      # mid 85.0 (target live since fill + 250ms)
    s.buy_from_asks(A, 85, 4000, dt_ms=10)                            # a taker buys YES at 85: our resting 85 sell fills
    r = s.finish("yes")
    row = r.signal_row
    assert row["barrier_outcome"] == "TARGET_ALL"
    assert row["execution_outcome"] == "FULL_FILL"
    assert row["entry_vwap_c"] == pytest.approx(80.0)
    assert row["target_vwap_c"] == pytest.approx(85.0)
    assert row["gross_pnl_usd"] == pytest.approx(0.05 * 1250)         # +5c on 1250 contracts
    assert row["net_pnl_usd"] < row["gross_pnl_usd"]                  # maker fees on both legs (ATP tour fee type)
    assert row["exec_first_barrier"] == "TARGET"
    assert r.trade_row is not None and row["strategy_trade"]
    assert row["shadow_basis"].startswith("SHADOW_QUEUE_V1")          # never labelled ACTUAL


def test_02_79_resting_order_fills_then_80_fills_then_85_is_valid():
    s = Sim(size=1250)
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)                                      # trigger (order @79 live at +250ms, nobody ahead)
    s.wait(300)
    s.sell_into_bids(A, 79, 400)                                       # 400 fill at 79
    s.both(A, 79, 81, dt_ms=10)                                        # mid 80 -> remaining amends to 80
    s.wait(600)
    s.sell_into_bids(A, 80, 5000)                                      # the rest fills at 80
    lc = s.lc
    assert sorted({f.price for f in lc.fills if f.kind == L.ENTRY}) == [7900, 8000]
    assert lc.entry_filled_h == h(1250)
    s.both(A, 84, 86, dt_ms=300)
    s.buy_from_asks(A, 85, 4000, dt_ms=10)
    r = s.finish("yes")
    assert r.signal_row["barrier_outcome"] == "TARGET_ALL"
    assert 79.0 < r.signal_row["entry_vwap_c"] < 80.0


def test_03_79_to_90_with_no_finer_data_is_no_confirmed_trade():
    """Only coarse book states 78/80 -> 89/91 and no print at or below our price: nothing proves a fill."""
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 89, 91, dt_ms=400)                                       # the market escapes upward in one step
    r = s.finish("yes")
    row = r.signal_row
    assert row["execution_outcome"] == "NO_FILL"
    assert row["no_fill_reason"] == "TARGET_REACHED_BEFORE_ENTRY_FILL"
    assert row["filled_contracts"] == 0
    assert row["rip_through_flag"] is True and row["rip_through_label"] == "RIP_THROUGH_80_NO_FILL"
    assert row["missed_win_no_fill"] is True
    assert row["naive_candle_outcome"] == "NAIVE_WIN"                  # the false result a candle backtest would report
    assert r.trade_row is None
    assert row["gross_pnl_usd"] == 0.0 and row["net_pnl_usd"] == 0.0   # unfilled contracts never earn P&L


def test_04_79_to_90_fine_grained_proves_80_fill_before_target_is_valid_even_with_90_high():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)                                      # trigger
    s.wait(300)
    s.sell_into_bids(A, 79, 3000)                                      # fill proven inside the minute
    s.both(A, 84, 86, dt_ms=300)                                       # up through 85 ...
    s.buy_from_asks(A, 85, 2000, dt_ms=10)                             # ... our resting 85 sell fills
    s.both(A, 90, 92, dt_ms=300)                                       # ... and then the minute's high is 91
    r = s.finish("yes")
    row = r.signal_row
    assert row["barrier_outcome"] == "TARGET_ALL"
    assert row["same_minute_85_flag"] is True                          # a one-minute candle could not have ordered this
    assert row["strategy_trade"] is True


def test_05_79_to_90_fine_grained_proves_no_fill_at_80_is_no_trade():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.wait(300)
    s.buy_from_asks(A, 80, 700)                                        # buyers lift the ask: nothing hits a 79 bid
    s.both(A, 83, 85, dt_ms=100)
    s.both(A, 89, 91, dt_ms=100)
    r = s.finish("yes")
    assert r.signal_row["execution_outcome"] == "NO_FILL"
    assert r.signal_row["filled_contracts"] == 0
    assert r.trade_row is None


def test_06_target_85_before_entry_fill_is_no_trade_and_order_is_cancelled():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 84, 86, dt_ms=500)                                       # mid 85 before any fill
    s.wait(2000)
    s.sell_into_bids(A, 79, 5000)                                      # a later print must NOT fill a cancelled order
    r = s.finish("yes")
    lc = s.lc
    assert lc.entry_end_reason == "TARGET_REACHED_BEFORE_ENTRY_FILL"
    assert all(o.state in (L.CANCELLED, L.REJECTED) for o in lc.orders.values() if o.kind == L.ENTRY)
    assert r.signal_row["execution_outcome"] == "NO_FILL"


def test_07_partial_80_fill_before_85_only_filled_quantity_counts():
    s = Sim(size=1250)
    climb_and_fill_at_80(s, qty=300)                                   # only 300 contracts print at 80
    assert s.lc.entry_filled_h == h(300)
    s.both(A, 84, 86, dt_ms=400)                                       # 85 reached before the rest fills
    s.buy_from_asks(A, 85, 10_000, dt_ms=10)
    r = s.finish("yes")
    row = r.signal_row
    assert row["entry_outcome"] == "PARTIAL_FILL"
    assert row["filled_contracts"] == pytest.approx(300)
    assert row["fill_fraction"] == pytest.approx(300 / 1250)
    assert row["target_fill_qty"] == pytest.approx(300)
    assert row["gross_pnl_usd"] == pytest.approx(0.05 * 300)           # never 1250


def test_08_remaining_entry_cancelled_when_85_reached():
    s = Sim(size=1250)
    climb_and_fill_at_80(s, qty=300)
    s.both(A, 84, 86, dt_ms=400)
    s.wait(1000)
    s.sell_into_bids(A, 80, 5000)                                      # would fill the remainder if it were still live
    s.finish("yes")
    lc = s.lc
    assert lc.entry_end_reason == "TARGET_REACHED_AFTER_PARTIAL_FILL"
    assert lc.entry_filled_h == h(300)
    assert all(o.state != L.LIVE for o in lc.orders.values() if o.kind == L.ENTRY)


def test_09_midpoint_reaches_85_but_target_order_gets_no_fill_then_stop():
    s = Sim()
    climb_and_fill_at_80(s)
    s.both(A, 84, 86, dt_ms=500)                                       # mid 85, but NO buyer ever prints at 85
    assert s.lc.target_mid_reached_no_fill_t is not None
    s.wait(5000)
    s.both(A, 66, 68, dt_ms=1000, bq=100_000)                          # collapse: mid 67
    s.both(A, 62, 64, dt_ms=500, bq=100_000)                           # mid 63 -> stop
    s.beat(2000)
    r = s.finish("no")
    row = r.signal_row
    assert row["target_mid_reached_no_fill"] is True
    assert row["barrier_outcome"] == "TARGET_MID_REACHED_NO_FILL_THEN_STOP"
    assert row["struct_label_trigger"] == "85_BEFORE_65"               # structurally a winner
    assert row["exec_first_barrier"] == "STOP"                         # but the resting 85 never filled: a loser
    assert row["net_pnl_usd"] < 0


def test_10_partial_target_then_65_stop():
    s = Sim(size=1000)
    climb_and_fill_at_80(s, qty=5000)
    assert s.lc.entry_filled_h == h(1000)
    s.both(A, 84, 86, dt_ms=300)
    s.buy_from_asks(A, 85, 400, dt_ms=10)                              # only 400 of 1000 sell at 85
    assert s.lc.target_filled_h == h(400)
    s.wait(3000)
    s.both(A, 62, 64, dt_ms=500, bq=100_000)                           # stop
    s.beat(2000)
    r = s.finish("no")
    row = r.signal_row
    assert row["barrier_outcome"] == "PARTIAL_TARGET_THEN_STOP"
    assert row["target_fill_qty"] == pytest.approx(400)
    assert row["stop_fill_qty"] == pytest.approx(600)
    exp = 400 * 0.05 + 600 * (row["stop_fill_vwap_c"] - 80) / 100
    assert row["gross_pnl_usd"] == pytest.approx(exp)


def test_11_clean_80_fill_then_65_stop():
    s = Sim()
    climb_and_fill_at_80(s)
    s.both(A, 62, 64, dt_ms=500, bq=100_000)                           # mid 63 <= 65
    s.beat(2000)
    r = s.finish("no")
    row = r.signal_row
    assert row["barrier_outcome"] == "STOP_ALL"
    assert row["exec_first_barrier"] == "STOP"
    assert row["stop_fill_vwap_c"] == pytest.approx(62.0)              # sold into the displayed 62 bid
    assert row["gross_pnl_usd"] == pytest.approx(-0.18 * 1250)
    assert row["fees_usd"] > 0


def test_12_actual_stop_fills_at_63_or_worse_despite_65_trigger():
    s = Sim()
    climb_and_fill_at_80(s)
    s.both(A, 64, 66, dt_ms=500, bq=500)                               # mid exactly 65 triggers
    s.both(A, 62, 64, dt_ms=300, bq=100_000)                           # bids sink to 62 before the stop sell is live
    s.beat(2000)
    r = s.finish("no")
    row = r.signal_row
    assert row["stop_trigger_ts"] is not None
    assert row["stop_fill_vwap_c"] < 65.0
    assert row["stop_slippage_c"] > 0
    assert row["stop_latency_s"] >= 0.5                                # cancel ack + submit
    assert row["stop_best_bid_at_trigger_c"] == pytest.approx(64.0)


def test_23_target_order_activation_latency_print_inside_window_does_not_fill():
    s = Sim()
    climb_and_fill_at_80(s)                                            # fill at Tf
    s.both(A, 84, 86, dt_ms=50)
    s.buy_from_asks(A, 85, 4000, dt_ms=50)                             # Tf+100ms: target is not live until Tf+250ms
    assert s.lc.target_filled_h == 0
    s.buy_from_asks(A, 85, 4000, dt_ms=400)                            # after activation: it fills
    assert s.lc.target_filled_h == h(1250)
    r = s.finish("yes")
    assert r.signal_row["target_activation_latency_s"] == pytest.approx(0.25)


def test_24_post_only_rejection_when_ask_would_cross_and_plan_retries():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)                                      # trigger, order @79 pending
    s.both(A, 78, 79, dt_ms=100)                                       # ask falls to 79 BEFORE activation (+250ms)
    s.beat(300)                                                        # activation runs: ask 79 <= bid 79 -> rejected
    lc = s.lc
    assert lc.n_reject == 1 and "POST_ONLY_REJECT" in lc.flags
    assert any(l["ev"] == "REJECT" for l in lc.log)
    assert lc.entry_filled_h == 0
    s.wait(1500)
    s.both(A, 78, 81, dt_ms=10)                                        # ask moves away: re-submit
    s.beat(400)
    assert any(o.state == L.LIVE for o in lc.orders.values() if o.kind == L.ENTRY)


def test_25_1250_contract_partial_fill_reports_fill_fraction():
    s = Sim(size=1250)
    climb_and_fill_at_80(s, qty=700)
    r = s.finish("yes")
    row = r.signal_row
    assert row["entry_outcome"] == "PARTIAL_FILL"
    assert row["fill_fraction"] == pytest.approx(700 / 1250)
    assert row["requested_contracts"] == 1250


def test_28_market_closes_with_open_position_settles_at_result():
    s = Sim()
    climb_and_fill_at_80(s)
    r = s.finish("yes")                                                # neither barrier hit; settles YES
    row = r.signal_row
    assert row["barrier_outcome"] == "SETTLED_WIN"
    assert row["gross_pnl_usd"] == pytest.approx(0.20 * 1250)          # 100 - 80
    assert "CLOSED_WITH_OPEN_POSITION" in json.loads(row["data_quality_flags"])
    s = Sim()
    climb_and_fill_at_80(s)
    r = s.finish("no")
    assert r.signal_row["barrier_outcome"] == "SETTLED_LOSS"
    assert r.signal_row["gross_pnl_usd"] == pytest.approx(-0.80 * 1250)


def test_29_match_settlement_edge_case_unknown_result_is_not_valued():
    s = Sim()
    climb_and_fill_at_80(s)
    r = s.finish(None)                                                 # data ends: no result was ever seen
    row = r.signal_row
    assert row["barrier_outcome"] == "SETTLEMENT_UNKNOWN"
    assert row["net_pnl_usd"] is None
    assert "SETTLEMENT_UNKNOWN" in json.loads(row["data_quality_flags"])


def test_cancel_race_fill_after_target_reached_is_excluded_from_strategy_trades():
    """85 reached before any fill; our cancel is in flight; a print at our price still fills inside the window."""
    s = Sim(cancel_ms=2000)
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(300)
    s.both(A, 84, 86, dt_ms=100)                                       # 85 reached: cancel requested, effective +2 s
    s.sell_into_bids(A, 79, 5000, dt_ms=200)                           # fills inside the cancel window
    r = s.finish("yes")
    row = r.signal_row
    assert "CANCEL_RACE_FILL" in json.loads(row["data_quality_flags"])
    assert row["barrier_outcome"] == "CANCEL_RACE_NO_TRADE_FILL"
    assert row["strategy_trade"] is False and row["execution_outcome"] == "NO_FILL"
    assert r.trade_row is None
