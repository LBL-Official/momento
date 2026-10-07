"""Exploratory reconciliation uses the engine's causal rule (through-prints credit a fill; at-level prints are queue-unknown)."""
from __future__ import annotations

import csv
import json

import pytest

import tfx  # noqa: F401
from tfx import reconcile_exploratory as R

T0 = 1_800_000_000


def pr(sec, price_c, count, taker):
    from datetime import datetime, timezone
    t = datetime.fromtimestamp(T0 + sec, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    return {"created_time": t, "yes_price_dollars": f"{price_c / 100:.4f}", "count_fp": f"{count:.2f}", "taker_side": taker}


def prints(rows):
    return R.parse_prints([pr(*r) for r in rows])


BASE = [(0, 60, 10, "yes"), (10, 70, 10, "yes"), (20, 75, 10, "yes"), (30, 77, 10, "yes"), (40, 78, 10, "yes")]


def test_sell_through_the_bid_is_a_credible_fill_then_target_by_a_buyer_through_85():
    p = prints(BASE + [(50, 79, 10, "yes"), (52, 78, 400, "no"), (60, 84, 10, "yes"), (70, 86, 50, "yes")])
    r = R.reconstruct(p)
    assert r["category"] == "CREDIBLE_SHADOW_TRADE" and r["outcome"] == "TARGET" and r["target_fill"] == "CREDITED_BUYER_THROUGH_85"
    assert r["entry_vwap_c"] == 79.0 and r["pre_entry_fillability"] == "INDETERMINATE"


def test_jump_to_90_with_no_sell_at_or_below_80_is_a_proven_rip_through():
    p = prints(BASE + [(50, 79, 10, "yes"), (51, 83, 10, "yes"), (52, 90, 10, "yes")])
    r = R.reconstruct(p)
    assert r["category"] == "RIP_THROUGH_NO_FILL" and r["rip_through"] and r["outcome"] == "NO_TRADE"


def test_sells_exactly_at_the_level_are_queue_unknown_never_a_fill():
    p = prints(BASE + [(50, 79, 10, "yes"), (51, 80, 3000, "no"), (52, 90, 10, "yes")])
    r = R.reconstruct(p)
    assert r["category"] == "INSUFFICIENT_DATA" and "QUEUE_UNKNOWN" in r["reason"] and r["credible_shadow_fill"] is False


def test_a_pullback_through_our_bid_after_an_escape_is_credited_and_flagged():
    p = prints(BASE + [(50, 79, 10, "yes"), (60, 84, 10, "yes"), (120, 78, 500, "no"), (130, 87, 50, "yes")])
    r = R.reconstruct(p)
    assert r["category"] == "CREDIBLE_SHADOW_TRADE" and r["pullback_after_escape"] is True        # a real resting order would fill


def test_the_fill_decision_ignores_everything_after_the_order_life():
    """Identical prints up to the 85 print that cancels the order; two different futures must classify identically."""
    head = BASE + [(50, 79, 10, "yes"), (60, 86, 10, "yes")]
    a = R.reconstruct(prints(head + [(200, 62, 10, "no")]))                     # later it collapses (a 'loser')
    b = R.reconstruct(prints(head + [(200, 95, 10, "yes")]))                    # later it goes to 95 (a 'winner')
    for k in ("category", "outcome", "rip_through", "credible_shadow_fill", "first80_state", "trigger_ts"):
        assert a.get(k) == b.get(k), k


def test_started_in_region_and_too_few_prints_are_insufficient():
    assert R.reconstruct(prints([(0, 85, 10, "yes")] * 6))["reason"] == "STARTED_IN_REGION"
    assert R.reconstruct(prints(BASE[:3]))["reason"] == "TOO_FEW_PRINTS"


def test_actual_fill_record_overrides_the_model(tmp_path):
    p = prints(BASE + [(50, 79, 10, "yes"), (60, 86, 10, "yes")])
    r = R.reconstruct(p, actual={"price_c": 80.0, "qty": 700})
    assert r["category"] == "ACTUAL_EXECUTABLE_TRADE" and r["filled_qty"] == 700


def test_csv_pipeline_counts_executable_wins_and_losses(tmp_path):
    data = {"T-WIN": BASE + [(50, 79, 10, "yes"), (52, 78, 400, "no"), (60, 86, 50, "yes")],
            "T-RIP": BASE + [(50, 79, 10, "yes"), (51, 90, 10, "yes")],
            "T-LOSS": BASE + [(50, 79, 10, "yes"), (52, 78, 400, "no"), (60, 64, 50, "no")]}
    csv_path = tmp_path / "e.csv"
    with open(csv_path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["ticker", "recorded_outcome"])
        w.writerows([["T-WIN", "W"], ["T-RIP", "W"], ["T-LOSS", "L"]])
    s = R.run(csv_path, tmp_path / "out", prints_for=lambda tk: (prints(data[tk]), {"yes_sub_title": "P " + tk}))
    assert s["recorded"] == {"wins": 2, "losses": 1}
    assert s["wins_executable"] == 1 and s["losses_executable"] == 1          # the recorded 'win' that was a rip-through is NOT executable
    assert s["wins_by_category"]["RIP_THROUGH_NO_FILL"] == 1
    assert (tmp_path / "out" / "EXPLORATORY_RECONCILIATION.md").exists()
