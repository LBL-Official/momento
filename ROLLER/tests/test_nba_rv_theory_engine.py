"""End-to-end synthetic scenarios for the NBA RV Theory engine (shadow entries, fills at several
latencies, convergence / invalidation / timeout / settlement exits, counterfactuals, locks)."""

from __future__ import annotations

import json

import pytest

from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.engine import SIGNAL_STRUCTURAL
from roller.nba_rv_theory.store import EventStore
from tests.nba_rv_fixtures import GAME, SPREAD_EV, TOTAL_EV, WINNER_EV, Scenario, fresh_engine

IND_WIN = f"{WINNER_EV}-IND"
MIN_WIN = f"{WINNER_EV}-MIN"
TOT = f"{TOTAL_EV}-225"   # over 224.5, p ~ 0.49: no complement lock exists on a ladder strike


def _dislocate_total(sc, a, cents=15):
    """Quote the 224.5 total 15c below its fair value; returns (fair_c, cheap)."""
    fair_c = int(round(a.fit.fairs[TOT].p_fair * 100))
    cheap = fair_c - cents
    sc.requote(TOT, cheap - 1, cheap + 1)
    return fair_c, cheap


def _read(store: EventStore, stream: str, day=None):
    store.maybe_flush(force=True)
    store.close()   # gzip members are readable to the last sync point; closing is exact
    rows = []
    for d in store.days():
        for g in store.games(d) + [None]:
            rows.extend(store.iter_stream(d, g, stream))
    return rows


def test_coherent_ladder_produces_no_episodes():
    eng, store, _ = fresh_engine()
    sc = Scenario(eng)
    sc.markets()
    sc.betonline()
    sc.snapshots()
    sc.tick()
    a = eng.actors[GAME]
    assert a.fit is not None and a.fit.points_used > 20
    assert a.stats["episodes"] == 0
    assert eng.router.live_submission_calls == 0


def test_dislocation_opens_one_episode_and_fills_at_all_latencies():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets()
    sc.betonline()
    sc.snapshots()
    sc.state("in", 2, 300.0, 55, 50)
    sc.tick()
    a = eng.actors[GAME]
    fair = a.fit.fairs[IND_WIN].p_fair
    cheap = int(round(fair * 100)) - 15
    # the winner contract drops 15c while every other contract is unchanged: a dislocation
    sc.requote(IND_WIN, cheap - 1, cheap + 1)
    for _ in range(20):
        sc.delta(IND_WIN, "yes", cheap - 2, 100, dt_ms=5)     # irrelevant deeper-level churn
    sc.tick()
    sc.tick(dt_ms=1000)
    assert a.stats["episodes"] == 1, "one persistent dislocation == one episode"
    sigs = [s for s in _read(store, "signals") if s.get("signal_type") == SIGNAL_STRUCTURAL]
    assert len(sigs) == 1
    sig = sigs[0]
    assert sig["side"] == "YES" and sig["target_price_excluded"] is True and sig["shadow_order_generated"] is True
    assert sig["z_score"] < -cfg.signal.z_entry and sig["rv_score"] < 0.05
    fills = [f for f in _read(store, "shadow_fills") if f["liquidity"] == "TAKER" and f["purpose"] == "ENTRY"]
    scen = sorted(int(f["scenario_ms"]) for f in fills)
    assert scen == sorted(cfg.execution.latencies_ms)
    assert all(f["status"] == "FILLED" and abs(f["avg_price_c"] - (cheap + 1)) < 1e-9 for f in fills)
    pos = [p for p in _read(store, "positions") if p["event"] == "OPEN"]
    assert sorted(p["scenario_ms"] for p in pos) == sorted(cfg.execution.position_scenarios_ms)
    assert eng.router.live_submission_calls == 0


def test_convergence_exit_realises_pnl_and_counterfactuals_record_lifetime():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c, cheap = _dislocate_total(sc, a)
    sc.tick(dt_ms=1200)  # resolve 1 s latency fills
    assert a.open_positions(100)
    # the market converges back to fair
    sc.requote(TOT, fair_c - 1, fair_c + 1)
    sc.tick(dt_ms=300)
    exits = _read(store, "exits")
    assert any(e.get("reason") == "RESIDUAL_CONVERGED" and e.get("scenario_ms") == 100 for e in exits)
    closed = [p for p in _read(store, "positions") if p["event"] == "CLOSE" and p["scenario_ms"] == 100][0]
    # bought at cheap+1, sold at fair_c-1, minus fees: profit must be positive and near 13c/contract
    assert closed["realized_c"] > 0
    assert 10 * (fair_c - 1 - (cheap + 1)) - 10 > closed["realized_c"] > 10 * (fair_c - 1 - (cheap + 1)) - 60
    cfs = _read(store, "counterfactual")
    horizons = sorted({c["horizon_ms"] for c in cfs})
    assert horizons[:3] == [10, 50, 100]
    early = [c for c in cfs if c["horizon_ms"] <= 1000]
    assert all(c["signal_still_exists"] for c in early)
    assert eng.global_stats["convergence"] >= 1


def test_thesis_invalidation_exit():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c, cheap = _dislocate_total(sc, a)
    sc.tick(dt_ms=1200)
    assert a.open_positions(100)
    # the whole non-target surface moves: a defensive game, so the fair for "over 224.5" collapses
    sc.state("in", 3, 400.0, 48, 50)
    for tk, spec in list(a.specs.items()):
        if tk == TOT:
            continue
        from tests.nba_rv_fixtures import true_prob
        p = true_prob(spec, mu_m=-2.0, sig_m=9.0, mu_t=196.0, sig_t=14.0)
        c = int(round(p * 100))
        if 2 <= c <= 98:
            sc.requote(tk, c - 1, c + 1)
    sc.tick(dt_ms=300)
    sc.tick(dt_ms=300)
    exits = _read(store, "exits")
    reasons = {e.get("reason") for e in exits}
    assert "THESIS_INVALIDATED" in reasons or "RESIDUAL_CONVERGED" in reasons
    assert not a.open_positions(100)


def test_timeout_and_settlement():
    cfg = Config()
    cfg.execution.max_hold_seconds = 5
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c, cheap = _dislocate_total(sc, a)
    sc.tick(dt_ms=1200)
    assert a.open_positions(100)
    sc.tick(dt_ms=6000)
    assert any(e["reason"] == "TIMEOUT" for e in _read(store, "exits"))
    # a second dislocation after reset, then the game ends: open positions settle on the final score
    sc.requote(TOT, fair_c - 1, fair_c + 1)
    sc.tick(dt_ms=3000)
    sc.requote(TOT, cheap - 1, cheap + 1)
    sc.tick(dt_ms=1200)
    assert a.open_positions(100)
    sc.state("post", 4, 0.0, 115, 112, final=True)
    assert a.settled and not a.open_positions()
    settle = _read(store, "settlement")[0]
    assert settle["final_margin"] == 3 and settle["final_total"] == 227
    assert settle["labels"][IND_WIN] is True and settle["labels"][MIN_WIN] is False and settle["labels"][TOT] is True
    closed = [p for p in _read(store, "positions") if p["event"] == "CLOSE" and p["exit_reason"] == "SETTLED"]
    assert closed and all(p["realized_c"] > 0 for p in closed)


def test_winner_complement_lock_is_detected_and_simulated():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[IND_WIN].p_fair * 100))
    cheap = fair_c - 15
    sc.requote(IND_WIN, cheap - 1, cheap + 1)
    sc.tick(dt_ms=1200)
    pos = a.open_positions(100)
    assert pos and pos[0].side == "YES"
    entry = pos[0].entry_price_c
    # MIN YES becomes available cheaply enough that entry + MIN ask + fees < 100
    min_ask = int(100 - entry - 6)
    sc.requote(MIN_WIN, min_ask - 1, min_ask)
    sc.tick(dt_ms=300)
    locks = _read(store, "locks")
    assert locks and locks[0]["kind"] == "WINNER_COMPLEMENT" and locks[0]["profit_c"] > 0
    closed = [p for p in _read(store, "positions") if p["event"] == "CLOSE" and p["exit_reason"] == "LOCKED"]
    assert closed and closed[0]["locked_with"] == MIN_WIN and closed[0]["realized_c"] > 0


def test_stale_kalshi_and_sequence_gap_block_entries():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[IND_WIN].p_fair * 100))
    cheap = fair_c - 15
    # a negative-quantity delta == sequence corruption: the book is unsynced and the gap flag set
    sc.delta(IND_WIN, "yes", 1, -100_00)
    assert a.seq_gap and not a.books[IND_WIN].synced
    sc.requote(MIN_WIN, 100 - cheap - 1, 100 - cheap + 1)   # MIN rich == same dislocation on the other contract
    sc.tick()
    rejects = _read(store, "rejects")
    assert any("BOOK_SEQUENCE_GAP" in r.get("reasons", []) for r in rejects)
    assert not a.open_positions()
    # a fresh snapshot resyncs; then stale Kalshi (no traffic 20 s) blocks too
    sc.requote(IND_WIN, fair_c - 1, fair_c + 1)
    assert not a.seq_gap
    sc.tick(dt_ms=20_000)
    sc.tick(dt_ms=3_000)
    sc.emit("game_state", {"status": "in", "period": 2, "clock_s": 200.0, "home_score": 56, "away_score": 50})
    reasons = __import__("roller.nba_rv_theory.gates", fromlist=["x"]).game_gate_reasons(sc.t, a, cfg.freshness, cfg.model)
    assert "STALE_KALSHI" in reasons


def test_stale_betonline_blocks_when_required():
    cfg = Config()
    cfg.freshness.external_required_for_entry = True
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50)
    sc.tick(dt_ms=cfg.freshness.external_max_age_ms + 1000)
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[IND_WIN].p_fair * 100))
    sc.requote(IND_WIN, fair_c - 16, fair_c - 14)
    sc.tick()
    rejects = _read(store, "rejects")
    assert any("STALE_EXTERNAL" in r.get("reasons", []) for r in rejects)
    assert not a.open_positions()


def test_game_state_anomaly_blocks():
    cfg = Config()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    sc.state("in", 2, 400.0, 55, 50)   # clock went backwards in the same period
    a = eng.actors[GAME]
    assert a.state.anomaly == "CLOCK_BACKWARD"
    from roller.nba_rv_theory import gates
    assert "GAME_STATE_UNCERTAIN" in gates.game_gate_reasons(sc.t, a, cfg.freshness, cfg.model)
