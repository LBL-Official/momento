"""Fee model per family (winner verified-by-analogy, spread/total FEE_UNVERIFIED with buffer), metadata mismatch gate."""

from __future__ import annotations

import pytest

from roller.nba_rv_theory.config import Config, SignalConfig
from roller.nba_rv_theory.fees import (MAKER, NBA_LADDER_FEES, NBA_WINNER_FEES, TAKER, UNVERIFIED_FEE_BUFFER_C, check_series_metadata,
                                       fee_cents_per_contract, fee_model_for_series, order_fee_centicents, unverified_buffer_c)
from roller.nba_rv_theory.rv import SIDE_NO, SIDE_YES, edges
from roller.nba_rv_theory.schemas import Event
from tests.nba_rv_fixtures import GAME, TOTAL_EV, Scenario, fresh_engine

TOT = f"{TOTAL_EV}-225"


@pytest.mark.parametrize("series,verified", [("KXNBAGAME", True), ("KXNBASPREAD", False), ("KXNBATOTAL", False)])
def test_fee_formula_per_family_and_labels(series, verified):
    m = fee_model_for_series(series)
    assert m.verified is verified and m.fee_type == "quadratic_with_maker_fees" and m.multiplier_milli == 1000
    # 10 contracts at 50c taker: 0.07*10*50*50 = 1750 centicents; maker 0.0175 -> 437.5 -> 438
    assert order_fee_centicents(TAKER, 10, 50, m) == 1750
    assert order_fee_centicents(MAKER, 10, 50, m) == 438
    assert fee_cents_per_contract(TAKER, 78, m) == pytest.approx(1.21, abs=1e-9)  # ceil(120.12 cc) for one contract
    assert unverified_buffer_c(m) == (0.0 if verified else UNVERIFIED_FEE_BUFFER_C)


def test_unverified_buffer_enters_safe_edge_for_ladders_only():
    from roller.nba_rv_theory.model import FairValue
    fv = FairValue("t", "total", "T", 0.5, 0.1, 0.45, 0.55, 0, 1, 0, 0, (), True, True, 1, None, 1, "m", 0, 1, "in", 0.5, True, "x")
    e_w = edges(fv, 4800, 5000, 1000, 1000, SignalConfig(), NBA_WINNER_FEES)
    e_l = edges(fv, 4800, 5000, 1000, 1000, SignalConfig(), NBA_LADDER_FEES)
    assert e_l[SIDE_YES].fee_c == pytest.approx(e_w[SIDE_YES].fee_c + UNVERIFIED_FEE_BUFFER_C)
    assert e_l[SIDE_NO].fee_c == pytest.approx(e_w[SIDE_NO].fee_c + UNVERIFIED_FEE_BUFFER_C)
    assert e_l[SIDE_YES].safe_edge_c == pytest.approx(e_w[SIDE_YES].safe_edge_c - UNVERIFIED_FEE_BUFFER_C)


def test_metadata_check_and_mismatch_gate_blocks_family():
    assert check_series_metadata("KXNBATOTAL", "quadratic_with_maker_fees", 1)["ok"]
    assert check_series_metadata("KXNBATOTAL", "quadratic_with_maker_fees", "1.0")["ok"]
    bad = check_series_metadata("KXNBATOTAL", "quadratic", 1)
    assert not bad["ok"] and bad["verified_by_fills"] is False
    assert check_series_metadata("KXWNBASPREAD", "quadratic", 1)["ok"] is False   # not modelled at all
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    sc.emit("fee_metadata", {"series": {"KXNBATOTAL": bad}}, game_key=None)
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[TOT].p_fair * 100))
    sc.requote(TOT, fair_c - 16, fair_c - 14)
    sc.tick(dt_ms=1200)
    assert not a.open_positions()
    store.maybe_flush(force=True); store.close()
    rejects = [r for d in store.days() for g in store.games(d) for r in store.iter_stream(d, g, "rejects")]
    assert any("FEE_MISMATCH" in r.get("reasons", []) for r in rejects)
