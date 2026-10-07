"""Adversarial review of the fill-conditioning audit (PREREGISTRATION amendment 8).

HIGH-1  quote-driven crosses: the primary model credits prints only; a CROSS_AWARE sensitivity and diagnostics size the omission
HIGH-2  the no-fill-minus-fill 'adverse selection' gap fires in a world with NO information; the null-calibrated drift does not
MED-3..9 outcome-free exclusion share, bounded structural cells, contract-level breakeven, other outcomes, EV-bounded conclusion guard,
         INDETERMINATE exposure, checkpoints gated on earlier-candidate resolution
LOW-11  ties on the same nanosecond must not let a LATER event change an entry class (found by adding faults to the streams)
"""
from __future__ import annotations

import functools
import json
import random

import pytest

from helpers import A, B, Sim, h
from test_fill_audit import climb_to_80_fill, fresh, random_stream
from tfx import aggregate as AG
from tfx import config as C
from tfx import fillaudit as FA
from tfx import study
from tfx.lifecycle import LCConfig
from tfx.match_engine import CROSS_LABEL, PRIMARY_LABEL


def cross_sim(**kw):
    return Sim(extra_cfgs=[LCConfig(label=CROSS_LABEL, size_h=h(1250), cross_aware=True)], **kw)


def sig(s, result="no"):
    return s.finish(result).signal_row


# ================================================================================================ HIGH-1: quote-driven crosses


def test_collapse_without_prints_is_no_fill_in_the_primary_and_a_loss_under_cross_aware():
    """The reviewer's fixture: 78/80 -> 70/72 -> 62/64 with NO print. The primary (prints only, frozen) says NO_FILL_OTHER at $0; the same
    stream with one 50-lot print says ACTUAL_FILL at a loss. The cross-aware sensitivity must give the loss without any print."""
    s = cross_sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(300)
    s.both(A, 70, 72, dt_ms=500)
    s.both(A, 62, 64, dt_ms=500, bq=100_000)
    s.beat(2000)
    r = sig(s)
    assert r["entry_class"] == "NO_FILL_OTHER" and r["net_pnl_usd"] == 0.0            # the primary is UNCHANGED
    assert r["xa_entry_class"] == "ACTUAL_FILL" and r["xa_barrier_outcome"] == "STOP_ALL"
    assert r["xa_net_pnl_usd"] < 0 and "QUOTE_CROSS" in r["xa_fill_basis"]
    # and the same path WITH one print is the already-credited loss, identical in both
    s2 = cross_sim()
    s2.open_below(76, 78)
    s2.both(A, 78, 80, dt_ms=1000)
    s2.beat(300)
    s2.both(A, 70, 72, dt_ms=500)
    s2.sell_into_bids(A, 77, 50)
    s2.both(A, 62, 64, dt_ms=500, bq=100_000)
    s2.beat(2000)
    r2 = sig(s2)
    assert r2["entry_class"] == "ACTUAL_FILL" and r2["net_pnl_usd"] == pytest.approx(r["xa_net_pnl_usd"])


def test_diagnostics_count_the_cross_in_the_primary_without_crediting_it():
    s = cross_sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(300)
    s.both(A, 70, 72, dt_ms=500)
    s.both(A, 62, 64, dt_ms=500, bq=100_000)
    s.beat(2000)
    r = sig(s)
    assert r["diag_cross_entry_events"] >= 1 and r["diag_cross_entry_contracts"] > 0
    assert r["filled_contracts"] == 0                                                   # counted, not credited


def test_cross_aware_still_respects_the_queue_ahead_of_us():
    """2000 contracts displayed at our price 80 are ahead of us. New sell volume smaller than that cannot reach us; once the cumulative
    new volume exceeds it, the excess fills us (same pessimism as the primary queue)."""
    s = cross_sim()
    s.open_below(76, 78)
    s.both(A, 80, 82, dt_ms=1000, bq=2000)                       # trigger straight into the 80 region; 2000 ahead of our 80 bid
    s.beat(400)
    s.book(A, {70: 1000}, {79: 1500}, dt_ms=100)                 # 1500 new sell volume at 79 <= our 80, the 80 bids vanished with no print
    s.beat(100)
    r_mid = s.eng.lcs[CROSS_LABEL]
    assert r_mid.entry_filled_h == 0                             # 1500 < 2000 ahead
    s.book(A, {70: 1000}, {79: 3500}, dt_ms=100)                 # +2000 more: 3500 - 2000 = 1500 reach us (>= the 1250 requested)
    s.beat(100)
    assert r_mid.entry_filled_h == h(1250)
    assert s.eng.lcs[PRIMARY_LABEL].entry_filled_h == 0


def test_a_new_bid_through_our_resting_85_sell_fills_the_target_only_under_cross_aware():
    s = cross_sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 79, 81, dt_ms=100)
    s.wait(600)
    s.sell_into_bids(A, 80, 3000)                                # entry fills (both orders)
    s.beat(400)
    s.both(A, 88, 90, dt_ms=300, bq=5000)                        # new bids at 88 >= our 85 sell, no print
    s.beat(500)
    s.both(A, 62, 64, dt_ms=500, bq=100_000)
    s.beat(2000)
    r = sig(s)
    assert r["barrier_outcome"] == "TARGET_MID_REACHED_NO_FILL_THEN_STOP"                # primary: a loss
    assert r["xa_target_fill_qty"] > 0 and r["xa_net_pnl_usd"] > r["net_pnl_usd"]
    assert r["diag_cross_target_events"] >= 1


@pytest.mark.parametrize("seed", range(12))
def test_the_cross_aware_sensitivity_never_changes_the_primary_row(seed):
    """Adding the sensitivity order to the engine must leave every primary field untouched (independent shadow orders)."""
    base = random_stream(seed)
    rnd_cfg = LCConfig(label=CROSS_LABEL, size_h=h(1250), cross_aware=True)
    from tfx.match_engine import MatchEngine
    a = MatchEngine(base.spec, base.study_start_ns, configs=[base.cfgs[0]])
    b = MatchEngine(base.spec, base.study_start_ns, configs=[base.cfgs[0], rnd_cfg])
    for ev in base.events:
        a.feed(ev)
        b.feed(ev)
    ra = a.finish(base.events[-1].t + 10 * 10**9).signal_row
    rb = b.finish(base.events[-1].t + 10 * 10**9).signal_row
    if ra is None:
        pytest.skip("no candidate")
    for k, v in ra.items():
        assert rb.get(k) == v, (seed, k)


def test_cross_sensitivity_block_summarises_transitions_and_economics():
    rows = [
        {"entry_class": "NO_FILL_OTHER", "xa_entry_class": "ACTUAL_FILL", "xa_barrier_outcome": "STOP_ALL", "xa_net_pnl_usd": -200.0,
         "xa_filled_contracts": 1250, "diag_cross_entry_events": 2, "diag_cross_target_events": 0, "target_fill_qty": 0},
        {"entry_class": "ACTUAL_FILL", "xa_entry_class": "ACTUAL_FILL", "barrier_outcome": "TARGET_ALL", "xa_barrier_outcome": "TARGET_ALL",
         "net_pnl_usd": 60.0, "xa_net_pnl_usd": 60.0, "filled_contracts": 1250, "xa_filled_contracts": 1250, "strategy_trade": True,
         "diag_cross_entry_events": 0, "diag_cross_target_events": 1, "target_fill_qty": 1250},
    ]
    out = FA.cross_sensitivity(rows)
    assert out["fills_only_under_cross_aware"] == 1
    assert out["transitions"]["NO_FILL_OTHER -> ACTUAL_FILL"] == 1
    assert out["diag_entry_cross_event_but_no_primary_fill"] == 1
    assert out["cross_aware"]["net_usd"] == pytest.approx(-140.0) and out["primary"]["net_usd"] == pytest.approx(60.0)


# ================================================================================================ HIGH-2: null world


def driftless_stream(seed, momentum=0.0, steps=420):
    """A midpoint random walk with prints and a book that follow it. momentum > 0 = an informed-seller world (a down-move predicts more).
    The walk is a martingale in the region that matters: the price clamps sit at 3 / 97, far enough that they cannot bias a 60 s mark-out."""
    rnd = random.Random(seed)
    s = Sim(size=1250)
    s.open_below(76, 78)
    mid, last = 77, 0
    for _ in range(steps):
        s.wait(rnd.choice([200, 600, 1500]))
        step = round(rnd.gauss(0.0, 1.0) - (momentum if last < 0 else 0.0))
        new = int(max(3, min(97, mid + step)))
        if new == mid:
            s.live(dt_ms=50)
            continue
        if new < mid:
            for px in range(mid - 1, new - 1, -1):
                s.sell_into_bids(A, px, 500, dt_ms=5)
        else:
            for px in range(mid + 1, new + 1):
                s.buy_from_asks(A, px, 500, dt_ms=5)
        last = new - mid
        mid = new
        s.both(A, mid - 1, mid + 1, dt_ms=20, bq=1500, aq=1500)
        s.live(dt_ms=50)
    return s.finish("yes" if mid >= 85 else "no").signal_row


@functools.lru_cache(maxsize=None)
def world(momentum, n, start):
    rows = []
    for seed in range(start, start + n):
        r = driftless_stream(seed, momentum)
        if r is not None and r.get("in_signal_primary"):
            rows.append(r)
    return rows


# Calibration record (development log, 1,500 independent null-world streams in three blocks of 500, ~400 fills each): the engine-measured D was
# +0.45, -0.32 and +0.31 c (se ~0.46 each), pooled +0.15 c (se 0.27); the generator's own TRUE path gave +0.40, -0.37, +0.24. A first block of
# 150 streams (seeds 0-149) gave -1.9 c (se 0.9), a 2-sigma draw: with a 95% interval about one block in twenty excludes 0 by chance, so this test
# runs on ONE fixed block of 300 streams and the verdict is documented as descriptive (not a test with a preserved error rate across repeated runs).
NULL_BLOCK = (0.0, 300, 1000)
INFORMED_BLOCK = (1.5, 100, 0)


def test_null_world_the_old_gap_fires_but_the_null_calibrated_verdict_does_not():
    rows = world(*NULL_BLOCK)
    ad = FA.adverse_selection(rows)
    gap = ad["mechanical_gap"]
    # the OLD statistic: a large positive gap whose bootstrap interval excludes 0 -> it printed 'EVIDENCE OF MAKER ADVERSE SELECTION'
    assert gap["bootstrap95_pp"][0] > 10.0, gap
    assert "not evidence of adverse selection" in ad["mechanical_gap_note"]
    nc = ad["null_calibrated"]
    assert nc["n_with_reference_and_barrier"] >= 150
    lo, hi = nc["drift_c"]["ci95"]
    assert lo <= 0.0 <= hi, nc["drift_c"]                              # a driftless world has zero post-fill drift
    assert hi - lo < 3.0                                              # and the test has the power to say so
    assert not ad["verdict"].startswith("ADVERSE"), ad["verdict"]
    assert ad["verdict"].startswith("NO CLEAR EVIDENCE")


def test_informed_seller_world_is_flagged_by_the_null_calibrated_verdict():
    ad = FA.adverse_selection(world(*INFORMED_BLOCK))
    assert ad["verdict"].startswith("ADVERSE POST-FILL DRIFT"), ad["verdict"]
    assert ad["null_calibrated"]["drift_c"]["ci95"][1] < 0


def test_signal_benchmark_uses_the_trigger_price_not_a_fixed_75():
    rows = [{"struct_label_trigger": "85_BEFORE_65", "trigger_mid_c": 79.5}, {"struct_label_trigger": "65_BEFORE_85", "trigger_mid_c": 79.5}]
    b = FA.signal_benchmark(rows)
    assert b["null_benchmark_A"] == pytest.approx((79.5 - 65) / 20) and b["fixed_p0"] == 0.75


def test_post_fill_reference_markouts_and_barrier_are_read_from_the_stream():
    s = Sim()
    climb_to_80_fill(s)                                              # fill at 80 with the book at 79 / 81 (mid 80)
    # full-book snapshots: ONE event per state, so each mid below is exactly what is observed (the delta helper emits one event per level)
    s.snapshot(A, {78: 1000}, {80: 1000}, dt_ms=500)                 # +0.5 s: mid 79
    s.snapshot(A, {77: 1000}, {79: 1000}, dt_ms=1500)                # +2.0 s: mid 78
    s.snapshot(A, {80: 1000}, {82: 1000}, dt_ms=4000)                # +6.0 s: mid 81
    s.snapshot(A, {86: 1000}, {88: 1000}, dt_ms=34000)               # +40 s: mid 87 -> first 85 barrier
    s.beat(30000)                                                    # the clock passes +60 s
    r = sig(s, "yes")
    # the reference is the mid DISPLAYED at fill + 1 s (the last observation at or before it): 79 from the +0.5 s snapshot
    assert r["fill_mid_c"] == 80.0 and r["ref_mid_c"] == 79.0
    assert r["ref_barrier"] == "85" and r["ref_barrier_mid_c"] == 87.0 and r["ref_drift_c"] == pytest.approx(8.0)
    assert r["markout_event_1s_c"] == pytest.approx(-1.0)            # 79 - 80
    assert r["markout_event_5s_c"] == pytest.approx(-2.0)            # last mid at or before +5 s is 78
    assert r["markout_event_30s_c"] == pytest.approx(1.0)            # 81 - 80
    assert r["markout_ref_30s_c"] == pytest.approx(2.0)              # 81 - 79
    assert r["markout_event_60s_c"] == pytest.approx(7.0)            # 87 - 80


def test_markout_is_not_reported_when_the_data_does_not_reach_the_horizon():
    s = Sim()
    climb_to_80_fill(s)
    s.both(A, 78, 80, dt_ms=500)
    r = sig(s)                                                       # finish a few seconds after the fill: 30 s / 60 s never observed
    assert r["markout_event_30s_c"] is None and r["markout_event_60s_c"] is None


def test_latency_buckets_group_fills_by_time_since_the_trigger():
    rows = [{"entry_class": "ACTUAL_FILL", "strategy_trade": True, "fill_latency_from_trigger_s": v, "barrier_outcome": "TARGET_ALL",
             "net_pnl_usd": 1.0, "filled_contracts": 100, "net_cents_per_contract": 1.0, "exec_first_barrier": "TARGET"}
            for v in (0, 5, 10, 10.5, 45, 100, 599)]
    lb = FA.latency_buckets(rows)
    assert [lb[k]["n"] for k in ("<=10 s", "10-30 s", "30-60 s", "60-120 s", "120-600 s (TTL)")] == [3, 1, 1, 1, 1]


# ================================================================================================ MED-3: exclusion share


def row(**kw):
    r = {"ticker": "KXATPMATCH-26OCT06AAABBB-AAA", "struct_label_trigger": "85_BEFORE_65", "entry_class": "ACTUAL_FILL",
         "strategy_trade": True, "outcome_censored": False,
         "data_quality_flags": "[]", "barrier_outcome": "TARGET_ALL", "net_pnl_usd": 10.0, "filled_contracts": 1250,
         "net_cents_per_contract": 0.8}
    r.update(kw)
    return r


def test_excluded_share_ignores_the_old_outcome_window_flags():
    rows = [row(data_quality_flags=json.dumps(["ORDERBOOK_GAP"])) for _ in range(6)] + [row() for _ in range(4)]
    m = AG.missingness_block(rows)
    assert m["excluded_share"] == 0.0 and m["legacy_outcome_window_share_NOT_USED"] == 0.6        # the legacy share is shown, not used
    rows2 = rows + [row(entry_class="INDETERMINATE", strategy_trade=False), row(outcome_censored=True)]
    m2 = AG.missingness_block(rows2)
    assert m2["entry_indeterminate"]["n"] == 1 and m2["outcome_censored"]["n"] == 1
    assert m2["excluded_share"] == pytest.approx(2 / 12)


# ================================================================================================ MED-4 / 6: bounds


def test_uncertain_structural_labels_are_bounded_in_every_cell_not_dropped():
    fills = [row(struct_label_trigger=l) for l in ["85_BEFORE_65"] * 3 + ["65_BEFORE_85"] * 2 + ["UNCERTAIN"] * 2 + ["NEITHER"]]
    cell = FA._struct_cell(fills)
    assert cell["n"] == 5 and cell["uncertain"] == 2 and cell["neither"] == 1
    assert cell["bounds"]["lower"] == pytest.approx(3 / 7) and cell["bounds"]["upper"] == pytest.approx(5 / 7)
    ad = FA.adverse_selection(fills)
    assert ad["fills"]["struct"]["uncertain"] == 2 and "bounds" in ad["fills"]["struct"]
    vel = FA.velocity([dict(r, pre_t_since_le75_s=5.0) for r in fills])
    assert vel["pre_t_since_le75_s"]["<10 s (jump from <=75)"]["struct_85_before_65_all"]["uncertain"] == 2
    fc = FA.fast_candles([dict(r, trigger_bar_high_ge85=True) for r in fills])
    assert fc["high_ge_85"]["struct_85_before_65"]["uncertain"] == 2


def test_other_resolved_outcomes_stay_in_the_win_bounds():
    rows = ([row() for _ in range(6)] + [row(barrier_outcome="STOP_ALL", net_pnl_usd=-5.0) for _ in range(2)]
            + [row(barrier_outcome="PARTIAL_TARGET_THEN_STOP") for _ in range(2)] + [row(barrier_outcome="SETTLED_WIN") for _ in range(1)]
            + [row(outcome_censored=True) for _ in range(1)])
    cr = FA.class_row(rows)
    assert cr["n_other_outcomes"] == 3 and cr["other_outcomes"]["PARTIAL_TARGET_THEN_STOP"] == 2
    b = cr["exec_win_bounds_all"]
    assert b["lower"] == pytest.approx(6 / 12) and b["upper"] == pytest.approx(10 / 12) and b["n_total"] == 12


# ================================================================================================ MED-5: contract-level breakeven


def test_contract_level_breakeven_is_compared_with_the_contract_share_not_the_trade_rate():
    # 3 clean wins, 1 loss, plus 1 partial trade: 400 contracts exited on the target, 100 on the stop (share 0.8) while the TRADE win rate is 3/4
    fills = [row(ca_target_qty_h=100, ca_stop_qty_h=0, ca_net_target_micro=100 * 80_000, ca_net_stop_micro=0, ca_settle_qty_h=0, net_cents_per_contract=0.8)
             for _ in range(3)]
    fills.append(row(barrier_outcome="STOP_ALL", net_pnl_usd=-4.0, ca_target_qty_h=0, ca_stop_qty_h=100, ca_net_target_micro=0,
                     ca_net_stop_micro=-100 * 150_000, ca_settle_qty_h=0, net_cents_per_contract=-15.0))
    fills.append(row(barrier_outcome="PARTIAL_TARGET_THEN_STOP", ca_target_qty_h=100, ca_stop_qty_h=0, ca_net_target_micro=100 * 80_000,
                     ca_net_stop_micro=0, ca_settle_qty_h=0))
    b = FA.breakeven(fills)
    cl = b["vs_contract_level_breakeven"]
    assert cl["contract_share_exited_on_target"] == pytest.approx(400 / 500)
    assert b["actual_fill_win_rate"]["k"] == 3 and b["actual_fill_win_rate"]["n"] == 4        # the trade rate is a different number
    assert b["n_other_outcomes_not_in_wl"] == 1
    assert "bootstrap95" in cl and cl["bootstrap_p_share_le_breakeven"] is not None


# ================================================================================================ MED-7: EV-bounded conclusion guard


def conclusion(censored_share, lo, hi, *, net=0.8, boot=(0.1, 1.5), pv=0.01, st_lo=0.70, pt=0.80):
    sig_ = {"n_signals": 150, "from_trigger": {"p_85_before_65": {"rate": pt, "ci90": [st_lo, 0.9]}}}
    exe = {"n_execution_realistic": 120, "win_rate": {}, "p_breakeven_net": 0.7, "pool_all_exec_realistic": {"net_cents_per_contract": net},
           "net_c_per_contract_bootstrap95_match": list(boot), "win_rate_vs_p_breakeven_net": {"p_value_one_sided_gt_p0": pv}}
    fa = {"ev_bounds": {"censored_share_of_fills": censored_share, "ev_c_per_contract_lower": lo, "ev_c_per_contract_upper": hi}}
    return AG.conclude(sig_, exe, {"excluded_share": 0.05}, {"coverage_fraction_min_ticker": {"median": 0.99}}, fa)["label"]


def test_censoring_cannot_flip_a_positive_verdict():
    assert conclusion(0.20, -5.0, 9.0) == "PROMISING_BUT_INCONCLUSIVE"       # worst-case net EV negative and censoring is material
    assert conclusion(0.20, 0.4, 9.0) == "SUPPORTED"                          # even the worst case is positive
    assert conclusion(0.05, -5.0, 9.0) == "SUPPORTED"                         # censoring immaterial


def test_censoring_cannot_flip_a_negative_verdict_either():
    neg = dict(net=-0.5, boot=(-1.0, 0.0), pv=0.9, st_lo=0.76)               # structural edge but executable net <= 0
    assert conclusion(0.05, -5.0, 3.0, **neg) == "EXECUTION_DESTROYS_STRUCTURAL_EDGE"
    assert conclusion(0.20, -5.0, 3.0, **neg) == "PROMISING_BUT_INCONCLUSIVE"   # the best case is positive
    assert conclusion(0.20, -5.0, -0.1, **neg) == "EXECUTION_DESTROYS_STRUCTURAL_EDGE"


def test_ev_bounds_use_the_extreme_economic_outcomes_of_censored_positions():
    res = row(net_pnl_usd=10.0, filled_contracts=100, entry_cost_usd=80.0, fees_usd=0.3, entry_vwap_c=80.0)
    cen = row(outcome_censored=True, net_pnl_usd=None, filled_contracts=100, entry_cost_usd=80.0, fees_usd=0.3, entry_vwap_c=80.0)
    b = FA.ev_bounds([res, cen])
    assert b["n_resolved"] == 1 and b["n_censored"] == 1
    assert b["ev_c_per_contract_resolved_only"] == pytest.approx(10.0)                     # 10 USD / 100 contracts
    assert b["ev_c_per_contract_lower"] == pytest.approx(100 * (10.0 - 80.3) / 200)        # censored expires worthless
    assert b["ev_c_per_contract_upper"] == pytest.approx(100 * (10.0 + 20.0 - 0.3) / 200)  # censored settles at 100


# ================================================================================================ MED-8: INDETERMINATE exposure


def test_indeterminate_exposure_by_label_by_window_and_class_bounds():
    rows = ([row(entry_window_s=5.0) for _ in range(4)] + [row(entry_class="INDETERMINATE", strategy_trade=False, entry_window_s=400.0,
                                                                struct_label_trigger="65_BEFORE_85") for _ in range(3)]
            + [row(entry_class="RIP_THROUGH_NO_FILL", strategy_trade=False, entry_window_s=500.0, struct_label_trigger="65_BEFORE_85")])
    e = FA.indeterminate_exposure(rows)
    assert e["n_indeterminate"] == 3 and e["by_struct_label"]["65_BEFORE_85"]["indeterminate"] == 3
    assert e["by_struct_label"]["85_BEFORE_65"]["indeterminate"] == 0
    assert e["by_entry_window"][">300 s"]["share_indeterminate"]["k"] == 3 and e["by_entry_window"]["<=10 s"]["share_indeterminate"]["k"] == 0
    assert e["class_share_bounds"]["ACTUAL_FILL"] == {"share_lower": 0.5, "share_upper": 0.875}


# ================================================================================================ MED-9: checkpoints


def trade(i, cand_ns):
    return {"match_id": f"M{i}", "candidate_ns": cand_ns, "candidate_ts": f"2026-10-07T00:00:{i:02d}.000000Z", "barrier_outcome": "TARGET_ALL",
            "filled_contracts": 100, "gross_pnl_usd": 1.0, "net_pnl_usd": 1.0, "fees_usd": 0.0, "entry_cost_usd": 80.0, "net_pnl": 1.0}


def test_a_checkpoint_waits_for_every_earlier_candidate_to_resolve():
    ex = [trade(i, 1_000 + i) for i in range(25)]
    last = ex[-1]["candidate_ns"]
    # an unresolved signal whose candidate time precedes the 25th trade's would be over-selected against: NOT_YET_VALID
    cp = AG.checkpoint_stats(ex, pending_candidate_ns=[1_010])
    assert cp["25"]["status"] == "NOT_YET_VALID" and cp["25"]["unresolved_earlier_candidates"] == 1
    # an unresolved signal that is LATER than the 25th trade cannot change the first 25
    assert AG.checkpoint_stats(ex, pending_candidate_ns=[last + 1])["25"]["status"] == "VALID"
    assert AG.checkpoint_stats(ex, pending_candidate_ns=[])["25"]["status"] == "VALID"


def test_a_not_yet_valid_checkpoint_is_not_written(tmp_path):
    ex = [trade(i, 1_000 + i) for i in range(25)]
    agg = {"checkpoints": AG.checkpoint_stats(ex, pending_candidate_ns=[1_010])}
    out = study.persist_checkpoints(tmp_path, ex, agg)
    assert out["25"]["ok"] and "NOT_YET_VALID" in out["25"]["detail"]
    assert not (tmp_path / "checkpoints" / "checkpoint_25.json").exists()


# ================================================================================================ LOW-11: same-nanosecond ties


def test_a_fault_in_the_same_nanosecond_but_after_the_fill_is_position_side_not_entry_side():
    """Found by adding faults to the truncation streams: a fault with the SAME timestamp as the fill but LATER in event order was counted
    in the entry window of the full run and not of the truncated one, so the class depended on a later event."""
    s = Sim()
    climb_to_80_fill(s)                                           # the fill event
    s.fault(A, dt_ms=0)                                           # same timestamp, next event
    s.resnapshot(A, {79: 1000}, {81: 1000}, dt_ms=500)
    r = sig(s)
    assert r["entry_class"] == "ACTUAL_FILL"
    assert "ORDERBOOK_GAP" not in json.loads(r["dq_entry_side"])
    assert "ORDERBOOK_GAP" in json.loads(r["dq_position_side"])


def test_an_escape_in_the_same_nanosecond_after_the_fill_does_not_make_it_a_pullback():
    s = Sim()
    climb_to_80_fill(s)
    s.both(A, 83, 85, dt_ms=0)                                    # best bid > 80 at the same timestamp, LATER in order
    r = sig(s)
    assert r["entry_class"] == "ACTUAL_FILL" and r["fill_phase"] == "PRE_ESCAPE"


def test_an_escape_in_the_same_nanosecond_before_the_fill_is_a_pullback():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 79, 81, dt_ms=100)
    s.wait(600)
    s.both(A, 83, 85, dt_ms=0)                                    # escape ...
    s.sell_into_bids(A, 79, 3000)                                 # ... and a print THROUGH our 80 bid in the same nanosecond, after it
    r = sig(s)
    assert r["entry_class"] == "ACTUAL_FILL" and r["fill_phase"] == "POST_ESCAPE_PULLBACK"
