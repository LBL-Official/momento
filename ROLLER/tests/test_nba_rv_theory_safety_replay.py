"""Shadow safety, deterministic replay, episode hysteresis and hot-path latency."""

from __future__ import annotations

import json
import os
import statistics
import tempfile
import time

import pytest

from roller.nba_rv_theory import LIVE_EXECUTION, MODE
from roller.nba_rv_theory.config import Config
from roller.nba_rv_theory.replay import compare, digest, load_events, replay_day, run_events
from roller.nba_rv_theory.safety import LiveBarrierViolation, assert_shadow, forbidden_import_scan, self_test
from roller.nba_rv_theory.schemas import EV_KALSHI_DELTA, Event
from roller.nba_rv_theory.shadow_exec import LiveSubmissionAttempted, ShadowExecutionRouter
from roller.nba_rv_theory.store import day_of
from tests.nba_rv_fixtures import GAME, TOTAL_EV, Scenario, fresh_engine

TOT = f"{TOTAL_EV}-225"


def _trade_scenario(cfg=None):
    eng, store, root = fresh_engine(cfg or Config())
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[TOT].p_fair * 100))
    sc.requote(TOT, fair_c - 16, fair_c - 14)
    sc.tick(dt_ms=1200)
    sc.requote(TOT, fair_c - 1, fair_c + 1)
    sc.tick(dt_ms=300)
    sc.tick(dt_ms=300)
    return eng, store, root, sc, a


def test_mode_constants_and_env_barrier(monkeypatch):
    assert MODE == "SHADOW" and LIVE_EXECUTION is False
    assert self_test()["forbidden_hits"] == 0
    assert forbidden_import_scan() == []
    monkeypatch.setenv("NBA_RV_LIVE_EXECUTION", "true")
    with pytest.raises(LiveBarrierViolation):
        assert_shadow()


def test_trade_true_produces_zero_live_submission_calls():
    eng, store, root, sc, a = _trade_scenario()
    assert a.stats["entries"] >= 1 and eng.global_stats["entries"] >= 1
    assert eng.router.live_submission_calls == 0
    with pytest.raises(LiveSubmissionAttempted):
        eng.router.submit_live("anything")
    # even a direct call is refused and counted, never executed
    assert eng.router.live_submission_calls == 1
    src = open(os.path.join(os.path.dirname(__file__), "..", "roller", "nba_rv_theory", "shadow_exec.py")).read()
    for needle in ("urllib", "http", "websocket", "socket", "requests", "aws", "secret"):
        assert needle not in src.lower() or needle == "socket" and "websocket" not in src.lower()


def test_replay_is_deterministic():
    cfg = Config()
    eng, store, root, sc, a = _trade_scenario(cfg)
    day = day_of(sc.events[0].wall_ns)
    store.maybe_flush(force=True)
    rec_digest = digest(store, day)
    assert rec_digest["signals"]["count"] >= 1 and rec_digest["shadow_fills"]["count"] >= 1
    events = load_events(store, day)
    assert len(events) == len(sc.events)
    rep = replay_day(root, day, cfg)
    assert compare(rep["recorded"], rep["replayed"]) == {}
    # a second replay of the replay is identical too
    rep2 = replay_day(root, day, cfg)
    assert rep2["replayed"] == rep["replayed"]
    # a different config fingerprint is a different run
    cfg2 = Config(); cfg2.signal.z_entry = 1.0
    rep3 = replay_day(root, day, cfg2)
    assert rep3["config_fingerprint"] != rep["config_fingerprint"]


def test_one_persistent_dislocation_is_one_episode_under_oscillation():
    cfg = Config()
    eng, store, root = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fair_c = int(round(a.fit.fairs[TOT].p_fair * 100))
    # oscillate around the entry threshold 200 times: a dislocation of ~12-16c flickering
    for i in range(200):
        off = 12 + (i % 5)
        sc.requote(TOT, fair_c - off - 1, fair_c - off + 1)
        if i % 10 == 0:
            sc.tick(dt_ms=260)
    sc.tick(dt_ms=1200)
    assert a.stats["episodes"] == 1
    assert eng.global_stats["entries"] == 1


def test_fast_path_latency_benchmark():
    """Kalshi delta -> book update -> cached fair -> safe edge -> gate -> shadow decision, measured locally."""
    cfg = Config()
    eng, store, root = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    tk = TOT
    bid = a.tops[tk]["bid_e4"]
    samples = []
    t = sc.t
    seq = sc.seq
    for i in range(3000):
        t += 1_000_000
        seq += 1
        ev = Event(EV_KALSHI_DELTA, t, t, GAME, {"ticker": tk, "side": "yes", "price_e4": bid - 100, "delta_h": 100 if i % 2 == 0 else -100, "sid": 1, "seq": seq}, seq)
        t0 = time.perf_counter_ns()
        eng.on_event(ev)
        samples.append(time.perf_counter_ns() - t0)
    med = statistics.median(samples) / 1000.0
    p99 = sorted(samples)[int(0.99 * len(samples))] / 1000.0
    print(f"\nfast path: median {med:.1f} us, p99 {p99:.1f} us over {len(samples)} deltas")
    assert med < 500, f"fast path median {med} us is too slow"
    rep = {"median_us": med, "p99_us": p99, "n": len(samples)}
    with open(os.path.join(tempfile.gettempdir(), "nba_rv_fastpath_bench.json"), "w") as fh:
        json.dump(rep, fh)
