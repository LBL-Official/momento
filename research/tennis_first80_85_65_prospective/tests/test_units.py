"""Fees (#26), net breakeven (#27), exact statistics, tier classification, phase gating, freeze tool, static safety."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

import tfx  # noqa: F401
from helpers import A, Sim, h
from tfx import aggregate as AG
from tfx import classify as CL
from tfx import config as C
from tfx import fees as F
from tfx import freeze as FZ
from tfx import phase as PH
from tfx import statsx as S
from tfx import study


# ------------------------------------------------------------------------------------------- fees (#26)


def centicents(micro):                      # repo reference rounds up to $0.0001
    return -(-micro // 100)


def test_26_fee_reference_values_match_the_repo_verified_table():
    # research/vital/bots/nba-001/FEES.md section 3: 1538 contracts, M = 1, centicents
    assert centicents(F.fee_micro(F.TAKER, 153800, 7800, "quadratic_with_maker_fees", 1000)) == 184_745
    assert centicents(F.fee_micro(F.MAKER, 153800, 7800, "quadratic_with_maker_fees", 1000)) == 46_187
    assert centicents(F.fee_micro(F.TAKER, 153800, 4000, "quadratic_with_maker_fees", 1000)) == 258_384
    assert centicents(F.fee_micro(F.TAKER, 153800, 5000, "quadratic_with_maker_fees", 1000)) == 269_150


def test_26_study_legs_fee_by_series_fee_type():
    # ATP / WTA tour: maker-fee type. Challenger / ITF: plain quadratic (makers pay nothing).
    assert F.fee_micro(F.MAKER, 125000, 8000, "quadratic_with_maker_fees", 1000) == 3_500_000          # $3.50
    assert F.fee_micro(F.MAKER, 125000, 8500, "quadratic_with_maker_fees", 1000) == 2_789_063          # $2.7890625 rounded up to the micro-dollar
    assert F.fee_micro(F.TAKER, 125000, 6500, "quadratic_with_maker_fees", 1000) == 19_906_250         # $19.90625
    assert F.fee_micro(F.MAKER, 125000, 8000, "quadratic", 1000) == 0
    assert F.fee_micro(F.TAKER, 125000, 6500, "quadratic", 1000) == 19_906_250
    assert F.fee_micro(F.TAKER, 125000, 6500, "quadratic_with_maker_fees", 500) == 9_953_125             # multiplier 0.5
    assert F.fee_micro(F.TAKER, 125000, 0, "quadratic", 1000) == 0                                       # settlement: no fee
    assert F.fee_micro(F.TAKER, 125000, 10000, "quadratic", 1000) == 0
    with pytest.raises(F.FeeUnverified):
        F.fee_micro(F.TAKER, 100, 5000, "flat", 1000)
    with pytest.raises(F.FeeUnverified):
        F.fee_micro(F.TAKER, 100, 5000, None, None)


def test_multiplier_parsing_is_exact():
    assert F.multiplier_milli(1) == 1000 and F.multiplier_milli("0.5") == 500 and F.multiplier_milli("1.250") == 1250
    assert F.multiplier_milli("abc") is None and F.multiplier_milli(None) is None and F.multiplier_milli(-1) is None


def test_unverified_fee_type_produces_no_net_pnl_but_keeps_gross():
    s = Sim(fee_type="flat")
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.both(A, 79, 81, dt_ms=100)
    s.wait(600)
    s.sell_into_bids(A, 80, 3000)
    s.both(A, 84, 86, dt_ms=300)
    s.buy_from_asks(A, 85, 4000, dt_ms=10)
    r = s.finish("yes")
    assert r.signal_row["fee_unverified"] is True and r.signal_row["net_pnl_usd"] is None
    assert r.signal_row["gross_pnl_usd"] == pytest.approx(62.5)


# ------------------------------------------------------------------------------------------- breakeven (#27)


def test_27_gross_and_net_breakeven_probabilities():
    assert C.P_BE_GROSS == pytest.approx(0.75)
    f = F.per_contract_fee_c
    w = 5 - f(F.MAKER, 80, "quadratic_with_maker_fees", 1000) - f(F.MAKER, 85, "quadratic_with_maker_fees", 1000)
    l = 15 + f(F.MAKER, 80, "quadratic_with_maker_fees", 1000) + f(F.TAKER, 65, "quadratic_with_maker_fees", 1000)
    p = F.net_breakeven_p(w, l)
    assert w == pytest.approx(5 - 0.28 - 0.223125) and l == pytest.approx(15 + 0.28 + 1.5925)
    assert p == pytest.approx(l / (w + l)) and 0.75 < p < 0.80
    # Challenger / ITF (maker fee 0): a higher winner, so a lower breakeven than ATP tour at the same stop
    w2 = 5.0
    l2 = 15 + f(F.TAKER, 65, "quadratic", 1000)
    assert F.net_breakeven_p(w2, l2) < p
    # slippage moves it: a 62c stop is a worse loser than a 65c stop
    l3 = 18 + f(F.MAKER, 80, "quadratic_with_maker_fees", 1000) + f(F.TAKER, 62, "quadratic_with_maker_fees", 1000)
    assert F.net_breakeven_p(w, l3) > p


# ------------------------------------------------------------------------------------------- statistics


def test_exact_binomial_and_clopper_pearson_against_closed_forms():
    lo, hi = S.clopper_pearson(0, 10, 0.95)
    assert lo == 0.0 and hi == pytest.approx(1 - 0.025 ** 0.1, abs=1e-6)
    lo, hi = S.clopper_pearson(10, 10, 0.95)
    assert hi == 1.0 and lo == pytest.approx(0.025 ** 0.1, abs=1e-6)
    assert S.binom_test_greater(8, 10, 0.5) == pytest.approx(56 / 1024, abs=1e-12)
    assert S.binom_test_greater(11, 11, 0.75) == pytest.approx(0.75 ** 11, abs=1e-12)      # the 11-0 sequence vs 75%: p = 0.0422
    assert math.isnan(S.binom_test_greater(0, 0, 0.75))
    assert S.breakeven_p(5, 15) == pytest.approx(0.75) and S.ev_cents(0.75, 5, 15) == pytest.approx(0)


def test_bootstrap_is_deterministic_and_cluster_aware():
    v = [1.0, -2.0, 3.0, 0.5, -1.0, 2.0] * 5
    a = S.bootstrap_mean(v, 400, 1)
    b = S.bootstrap_mean(v, 400, 1)
    assert a == b and a[0] < sum(v) / len(v) < a[1]
    cl = [i % 3 for i in range(len(v))]
    c = S.bootstrap_mean(v, 400, 1, clusters=cl)
    assert c[0] <= c[1]
    assert S.quantiles([]) == {} and S.quantiles([5])["p50"] == 5


def test_aggregate_prop_helper_reports_exact_p_vs_75():
    p = AG.prop(11, 11, 0.75)
    assert p["rate"] == 1.0 and p["p_value_one_sided_gt_p0"] == pytest.approx(0.75 ** 11)
    assert AG.prop(0, 0)["n"] == 0


# ------------------------------------------------------------------------------------------- classification


@pytest.mark.parametrize("tour,name,tier", [
    ("ATP", "ATP Shanghai", "ATP_1000"), ("ATP", "ATP Chengdu", "ATP_250"), ("ATP", "ATP Beijing", "ATP_500"),
    ("ATP", "Wimbledon", "GRAND_SLAM"), ("WTA", "WTA Seoul", "WTA_250"), ("WTA", "WTA Wuhan", "WTA_1000"),
    ("WTA", "WTA Tokyo", "WTA_500"), ("ATP Challenger", "ATP Challenger Genoa 2", "ATP_CHALLENGER"),
    ("WTA Challenger", "WTA 125K Porto", "WTA_125"), ("ITF", "M25 Falun", "ITF"), ("ITF", "W50 Nanao", "ITF"),
    ("Davis Cup", "Davis Cup", "OTHER_UNKNOWN"), (None, None, "OTHER_UNKNOWN"),
])
def test_tier_classification(tour, name, tier):
    assert CL.classify_tier(tour, name)[0] == tier


def test_itf_level_and_round_parsing():
    assert CL.itf_level("M25 Falun") == "M25" and CL.itf_level("W50 Nanao") == "W50" and CL.itf_level("ATP Shanghai") is None
    assert CL.parse_round("...in the 2026 ATP Shanghai Round Of 128 after a ball...") == "Round Of 128"
    assert CL.surface_for("Roland Garros") == "CLAY" and CL.surface_for("M25 Falun") == "UNKNOWN"


# ------------------------------------------------------------------------------------------- phase


def test_phase_state_vocabulary():
    assert PH.state_of("not_started", "none") == PH.PRE
    assert PH.state_of("live", "live") == PH.LIVE and PH.state_of("inprogress", "live") == PH.LIVE
    assert PH.state_of("started", "live") == PH.LIVE                        # the status Kalshi actually publishes in play
    assert PH.state_of("interrupted", "live") == PH.INTERRUPT
    assert PH.state_of("suspended", "live") == PH.INTERRUPT                  # NOT live, although widget_status says live
    assert PH.state_of("postponed", "none") == PH.INTERRUPT
    assert PH.state_of("closed", "finished") == PH.FINISHED and PH.state_of("cancelled", "none") == PH.CANCELLED
    assert PH.state_of("weird", "none") == PH.UNKNOWN
    assert PH.state_of("weird", "live") == PH.UNKNOWN                        # unrecognised status fails CLOSED, never 'live'
    assert PH.state_of(None, None) == PH.UNKNOWN


def test_phase_timeline_classification():
    tl = PH.PhaseTimeline()
    for t, st in ((10, PH.PRE), (20, PH.PRE), (30, PH.LIVE), (40, PH.INTERRUPT), (50, PH.LIVE), (60, PH.FINISHED)):
        tl.add(PH.Poll(t * 10**9, st))
    ns = 10**9
    assert tl.classify_time(5 * ns) == PH.LIVE_STATE_UNAVAILABLE                 # before any poll
    assert tl.classify_time(21 * ns) == PH.INPLAY_BOUNDARY_UNCERTAIN              # PRE poll before, LIVE poll after
    assert tl.classify_time(31 * ns) == PH.INPLAY_CONFIRMED
    assert tl.classify_time(41 * ns) == PH.INTERRUPTED
    assert tl.classify_time(61 * ns) == PH.POST_MATCH
    assert tl.classify_time(500 * ns) == PH.LIVE_STATE_STALE                      # last poll far older than the limit
    tl2 = PH.PhaseTimeline()
    tl2.add(PH.Poll(10 * ns, PH.PRE))
    assert tl2.classify_time(15 * ns) == PH.PREMATCH


def test_live_data_body_parsing_batch_and_single_and_garbage():
    b = json.dumps({"live_datas": [{"milestone_id": "a", "details": {"status": "live"}}, {"milestone_id": "b", "details": {}}]}).encode()
    assert [x["milestone_id"] for x in PH.parse_live_data_body(b)] == ["a", "b"]
    s = json.dumps({"live_data": {"milestone_id": "c", "details": {"status": "closed"}}}).encode()
    assert PH.parse_live_data_body(s)[0]["milestone_id"] == "c"
    assert PH.parse_live_data_body(b"not json") == [] and PH.parse_live_data_body(b"") == []


def test_trade_without_taker_side_credits_nothing_and_is_flagged():
    s = Sim()
    s.open_below(76, 78)
    s.both(A, 78, 80, dt_ms=1000)
    s.beat(300)
    s.trade(A, 79, 5000, None)
    assert s.lc.entry_filled_h == 0
    r = s.finish("yes")
    assert "TRADE_SIDE_MISSING" in json.loads(r.signal_row["data_quality_flags"])


# ------------------------------------------------------------------------------------------- freeze + safety


def test_freeze_manifest_detects_unlogged_changes(tmp_path):
    d = tmp_path
    (d / "src" / "tfx").mkdir(parents=True)
    (d / "tests").mkdir()
    (d / "PREREGISTRATION.md").write_text("v1")
    (d / "src" / "tfx" / "a.py").write_text("x=1")
    (d / "tests" / "t.py").write_text("pass")
    doc = FZ.write_freeze(d, d, study_start_utc="2026-10-07T00:00:00.000000Z")
    assert doc["n_files"] == 3 and FZ.verify(d)["ok"]
    (d / "src" / "tfx" / "a.py").write_text("x=2")
    v = FZ.verify(d)
    assert not v["ok"] and v["unlogged"] == ["src/tfx/a.py"]
    (d / "CHANGELOG_AFTER_FREEZE.md").write_text("| src/tfx/a.py | labelling only | no outcome viewed |")
    assert FZ.verify(d)["ok"] and FZ.verify(d)["changed"] == ["src/tfx/a.py"]
    (d / "tests" / "new.py").write_text("pass")
    assert FZ.verify(d)["unlogged"] == ["tests/new.py"]
    assert FZ.read_freeze(d)["study_start_ns"] == 1_791_331_200 * 10**9


def test_study_source_contains_no_order_or_signing_code():
    inv = study.static_invariants(Path(__file__).resolve().parents[1])
    assert inv["no_order_or_signing_code_in_study_source"]["ok"], inv["no_order_or_signing_code_in_study_source"]


def test_public_client_has_no_write_method_and_refuses_non_get_prefixes():
    from tfx.kalshi_pub import PublicClient
    names = {n for n in dir(PublicClient) if not n.startswith("_")}
    assert not ({"post", "put", "delete", "create_order", "submit"} & names)
    c = PublicClient(transport=lambda *a: (200, {}, b"{}"), sleep=lambda s: None)
    for bad in ("/portfolio/orders", "/exchange/../portfolio/orders", "/trade-api/v2/orders", "orders"):
        with pytest.raises(ValueError):
            c.url(bad)


def test_frozen_parameters_match_the_specification():
    assert (C.ENTRY_REGION_C, C.ENTRY_MAX_C, C.TARGET_C, C.STOP_C) == (79, 80, 85, 65)
    assert (C.MID2_ARM, C.MID2_80, C.MID2_TARGET, C.MID2_STOP) == (15800, 16000, 17000, 13000)
    assert C.PRIMARY_CONTRACTS == 1250 and C.CAPACITY_CONTRACTS == (250, 500, 750, 1000, 1250, 1500, 2000)
    assert C.CHECKPOINTS == (25, 50, 100, 200) and C.P0 == 0.75
    assert len(C.frozen_hash()) == 64


def test_freeze_fills_preregistration_placeholders_before_hashing_and_includes_the_shim(tmp_path):
    d = tmp_path / "study"
    (d / "src" / "tfx").mkdir(parents=True)
    (d / "PREREGISTRATION.md").write_text("start {{STUDY_START_UTC}} head {{PARENT_GIT_HEAD}} params {{FROZEN_PARAMS_HASH}}")
    (tmp_path / "replay_tennis_first80").write_text("#!/bin/bash\n")
    doc = FZ.write_freeze(d, d, study_start_utc="2026-10-07T00:00:00.000000Z")
    t = (d / "PREREGISTRATION.md").read_text()
    assert "{{" not in t and "2026-10-07T00:00:00.000000Z" in t and doc["frozen_hash"] in t
    rec = (d / "FREEZE.sha256").read_text()
    assert "PREREGISTRATION.md" in rec and "../replay_tennis_first80" in rec
    assert FZ.verify(d)["ok"]
