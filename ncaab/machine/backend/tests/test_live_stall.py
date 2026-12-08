"""Runtime stall fix (2026-12-07, docs/live/RUNTIME_STALL_FIX.md): incremental + bounded live loop, deadline, deferral fairness, finished-game skip, health / watchdog."""
from __future__ import annotations

import datetime as dt
import gc
import json
import os
import socket
import tempfile
import time
import tracemalloc
from pathlib import Path

import numpy as np
import pytest

from ncaab_machine import livehealth
from ncaab_machine import multi
from ncaab_machine import registry as REG
from ncaab_machine import supervisor as SUP
from ncaab_machine.rules import active_rules

from test_estimation import synth_rows
from test_multi import FakeModel, reg_with
from test_runtime import TIP, Clock, FakeProvider, cs  # noqa: F401

UTC = dt.timezone.utc
NS = 10 ** 9


class CountLive:
    """Deterministic live adapter: forecast depends only on how many observations the state consumed, so every path (incremental, restart, eviction) must agree."""
    def __init__(self, lid="L2", pairs=("M2",), sleep=0.0):
        self.live_id, self.version, self.pairs_with, self.status, self.needs_kinds = lid, f"{lid}-t", pairs, "development", ("score_state",)
        self.sleep, self.updates, self.ffs, self.starts = sleep, 0, 0, 0

    def start(self, inp, pregame):
        self.starts += 1
        return {"n": 0, "p0": pregame.p_home}

    def _eat(self, st):
        return {"n": st["n"] + 1, "p0": st["p0"]}

    def update(self, st, obs):
        self.updates += 1
        if self.sleep:
            time.sleep(self.sleep)
        st = self._eat(st)
        return st, REG.LiveForecast(self.live_id, "M2", obs.gid, obs.received_ns, obs.received_ns, min(0.99, 0.30 + 0.01 * st["n"] + 0.001 * (obs.home_score - obs.away_score)))

    def fast_forward(self, st, obs):
        self.ffs += 1
        return self._eat(st)


def make_world(tmp_path, cs, n_games=1, n_obs=8, live=None, tip=TIP, step_s=60, provider_cls=FakeProvider, budget=None, **lr_kw):
    Path(tmp_path).mkdir(parents=True, exist_ok=True)
    games = [SUP.Game(f"g{i}", "T00", "T01", tip, False, "2026-12-04") for i in range(n_games)]
    prov = provider_cls(games)
    clock = Clock(tip - dt.timedelta(hours=12))
    bundle = SUP.Bundle(cs, active_rules(), "test-release", "test", n_sims=200)
    live = live or CountLive()
    reg = reg_with(FakeModel("M2"), live)
    sup = SUP.Supervisor(prov, tmp_path, clock=clock, model_loader=lambda: bundle, settings={"n_sims": 200, "epistemic": False, "horizon_days": 2, "release": "none", "max_per_cycle": 10 ** 6, "lineup_watch": False}, registry=reg)
    sup.cycle()
    base = int(tip.timestamp() * NS) + 30 * NS
    prov.obs = {g.gid: [REG.Observation(g.gid, base + k * step_s * NS, 1 if k < n_obs // 2 else 2, 600.0 - k, 30 + k, 28 + (k // 2), None, "score_state", {"source": "test"})
                        for k in range(n_obs)] + [REG.Observation(g.gid, base + n_obs * step_s * NS, 2, 0.0, 30 + n_obs, 30, None, "final", {})] for g in games}
    logs = []
    runner = multi.LiveRunner(sup, reg, clock, log=logs.append, budget_s=budget, **lr_kw)
    return sup, prov, clock, runner, live, logs


def strip(recs):
    return sorted([{k: v for k, v in r.items() if k not in ("computed_ns",)} for r in recs], key=lambda r: (r["gid"], r["pairing"], r["received_ns"]))


def test_incremental_equals_full_replay(tmp_path, cs):
    sup, prov, clock, run, live, _ = make_world(tmp_path / "a", cs, n_games=3, n_obs=10)
    for k in range(1, 14):                                         # one observation arrives per cycle
        clock.t = TIP + dt.timedelta(seconds=30 + 60 * k)
        run.cycle()
    inc = strip(run.records())
    sup2, prov2, clock2, run2, live2, _ = make_world(tmp_path / "b", cs, n_games=3, n_obs=10)
    clock2.t = TIP + dt.timedelta(hours=1)
    run2.cycle()                                                   # everything at once
    assert inc and inc == strip(run2.records())
    # and the legacy full replay of one cell (run_cell / _run_pair, unchanged) agrees too
    sup3, prov3, clock3, run3, live3, _ = make_world(tmp_path / "c", cs, n_games=3, n_obs=10)
    clock3.t = TIP + dt.timedelta(hours=1)
    for g in ("g0", "g1", "g2"):
        run3.run_cell(g, "M2", "L2", clock3.t)
    assert strip(run3.records()) == inc


def test_each_observation_is_consumed_once_per_pairing(tmp_path, cs):
    sup, prov, clock, run, live, _ = make_world(tmp_path, cs, n_games=2, n_obs=10)
    for k in range(1, 14):
        clock.t = TIP + dt.timedelta(seconds=30 + 60 * k)
        run.cycle()
    assert live.updates == 2 * 11 and live.starts == 2          # 10 + final per game, never replayed from 0; adapter.start once per pairing


def test_restart_fast_forwards_without_recomputing_or_duplicating(tmp_path, cs):
    sup, prov, clock, run, live, _ = make_world(tmp_path, cs, n_games=2, n_obs=10)
    clock.t = TIP + dt.timedelta(minutes=7)
    run.cycle()
    n_before = len(run.records())
    assert n_before > 0 and live.ffs == 0
    clock.t = TIP + dt.timedelta(hours=1)
    run2 = multi.LiveRunner(sup, run.registry, clock, log=lambda s: None)     # a restart: fresh process memory, same files
    u0 = live.updates
    run2.cycle()
    ref = strip(run2.records())
    assert live.ffs > 0                                                       # the stored part was only fast-forwarded
    assert live.updates == 2 * 11 and live.ffs == u0                          # ... every observation went through a full update exactly once in total: nothing recomputed
    sup3, _, clock3, run3, _, _ = make_world(tmp_path.parent / (tmp_path.name + "_ref"), cs, n_games=2, n_obs=10)
    clock3.t = TIP + dt.timedelta(hours=1)
    run3.cycle()
    assert ref == strip(run3.records())                                       # identical records, no duplicates


def test_state_eviction_lru_rebuilds_identically(tmp_path, cs):
    sup, prov, clock, run, live, _ = make_world(tmp_path, cs, n_games=6, n_obs=10, max_states=2)
    for k in range(1, 14):
        clock.t = TIP + dt.timedelta(seconds=30 + 60 * k)
        run.cycle()
        assert len(run._pairs) <= 2
    sup3, _, clock3, run3, _, _ = make_world(tmp_path.parent / (tmp_path.name + "_ref"), cs, n_games=6, n_obs=10)
    clock3.t = TIP + dt.timedelta(hours=1)
    run3.cycle()
    assert strip(run.records()) == strip(run3.records())


def test_deadline_honoured_with_slow_adapter(tmp_path, cs):
    live = CountLive(sleep=0.05)
    sup, prov, clock, run, live, logs = make_world(tmp_path, cs, n_games=30, n_obs=10, live=live, budget=0.6)
    clock.t = TIP + dt.timedelta(hours=1)
    t0 = time.perf_counter()
    out = run.cycle()
    wall = time.perf_counter() - t0
    assert wall < 0.6 * 1.5 + 0.25, wall                                      # budget (soft) x1.5 (hard) + one adapter update
    assert out["deferred"] > 0 and any("deferred=" in l and "deferred=0" not in l for l in logs)


def test_deferred_games_make_progress_and_none_starves(tmp_path, cs):
    live = CountLive(sleep=0.01)
    sup, prov, clock, run, live, logs = make_world(tmp_path, cs, n_games=20, n_obs=10, live=live, budget=0.3)
    clock.t = TIP + dt.timedelta(hours=1)
    first_seen: dict = {}
    for c in range(1, 80):
        run.cycle()
        for r in run.records():
            first_seen.setdefault(r["gid"], c)
        if len(run.done_games) == 20:
            break
    assert len(run.done_games) == 20, "deferred games must finish in later cycles"
    assert len(first_seen) == 20 and max(first_seen.values()) <= 40           # every game got served early (least recently served first)
    sup3, _, clock3, run3, _, _ = make_world(tmp_path.parent / (tmp_path.name + "_ref"), cs, n_games=20, n_obs=10)
    clock3.t = TIP + dt.timedelta(hours=1)
    run3.cycle()
    assert strip(run.records()) == strip(run3.records())                      # nothing lost by deferral


def test_every_cycle_logs_a_line_with_the_fields(tmp_path, cs):
    sup, prov, clock, run, live, logs = make_world(tmp_path, cs, n_games=2, n_obs=6)
    clock.t = TIP + dt.timedelta(minutes=4)
    run.cycle()
    run.cycle()
    assert logs and all(l.startswith("live cycle=") for l in logs)
    for key in ("rss_mb=", " s=", "games=", "pairings_run=", "obs=", "deferred=", "caches="):
        assert key in logs[0], key
    assert run.last_cycle["games_live"] == 2


def test_finished_game_is_marked_evicted_and_skipped_after_restart(tmp_path, cs):
    sup, prov, clock, run, live, _ = make_world(tmp_path, cs, n_games=2, n_obs=6)
    clock.t = TIP + dt.timedelta(hours=1)
    run.cycle()
    assert run.done_games == {"g0", "g1"} and (run.dir / "g0.done").exists()
    assert not run._pairs and not run._feeds and not run._sig                 # state dropped
    u, f, s = live.updates, live.ffs, live.starts
    run2 = multi.LiveRunner(sup, run.registry, clock, log=lambda s: None)     # restart: the marker keeps finished games out
    run2.cycle()
    assert (live.updates, live.ffs, live.starts) == (u, f, s) and not run2._pairs


def test_caches_bounded_over_many_cycles(tmp_path, cs):
    games_n = 40
    sup, prov, clock, run, live, _ = make_world(tmp_path, cs, n_games=games_n, n_obs=12)
    peak_pairs = 0
    for k in range(1, 400):                                                   # ~6.5 h of 1-minute cycles: games finish, then leave the 4.5 h window
        clock.t = TIP + dt.timedelta(minutes=k)
        run.cycle()
        peak_pairs = max(peak_pairs, len(run._pairs))
        assert len(run._pairs) <= games_n and all(len(v) <= 200 for v in run.timings.values())
    sizes = run._cache_sizes()
    assert sizes["pairs"] == 0 and sizes["feeds"] == 0 and sizes["sig"] == 0 and sizes["done"] == 0 and sizes["errors"] == 0
    gc.collect()
    tracemalloc.start()
    a = tracemalloc.take_snapshot()
    for k in range(400, 700):
        clock.t = TIP + dt.timedelta(minutes=k)
        run.cycle()
    gc.collect()
    b = tracemalloc.take_snapshot()
    tracemalloc.stop()
    grown = sum(s.size_diff for s in b.compare_to(a, "filename") if "multi.py" in str(s.traceback) or "livehealth" in str(s.traceback))
    assert grown < 100_000, grown                                             # 300 idle cycles: no retained growth in the live loop


def test_adapter_error_backs_off_and_does_not_stop_others(tmp_path, cs):
    class Bad(CountLive):
        def update(self, st, obs):
            if obs.gid == "g0":
                raise RuntimeError("boom")
            return super().update(st, obs)
    live = Bad()
    sup, prov, clock, run, live, _ = make_world(tmp_path, cs, n_games=2, n_obs=6, live=live)
    clock.t = TIP + dt.timedelta(minutes=5)
    for _ in range(5):
        out = run.cycle()
    assert ("g0", "M2xL2") in run.errors and run.records("g1")
    assert live.updates < 3 * 8                                               # g0 is not retried every cycle (exponential back-off)


# ------------------------------------------------------------------------------------------------------------------------------ provider (poller store)
def _row(i, receipt, typ="JumpShot", per=1):
    return {"row": "play", "play_id": f"p{i}", "seq": i, "period": per, "clock_seconds": 1000.0 - i, "type_text": typ, "text": "x", "team_id": None, "athlete_id_1": None, "scoring": False,
            "score_value": 0, "home_score": i, "away_score": 0, "wallclock_ns": receipt, "receipt_ns": receipt, "prev_poll_ns": 0, "request_sent_ns": receipt - 1}


def test_provider_tail_reads_only_complete_new_lines_and_finished_root(tmp_path, monkeypatch):
    from live_poller import poller as PL
    root = tmp_path / "live_obs"
    root.mkdir()
    prov = PL.LiveObsProvider(root, None)
    f = root / "g1.jsonl"
    f.write_text("".join(json.dumps(_row(i, 1000 + i)) + "\n" for i in range(3)) + json.dumps(_row(3, 1003))[:30])     # half-written last line
    got, off = prov.tail("g1", 0)
    assert [o.payload["seq"] for o in got] == [0, 1, 2]
    with f.open("a") as fh:
        fh.write(json.dumps(_row(3, 1003))[30:] + "\n" + json.dumps(_row(4, 1004)) + "\n")
    got2, off2 = prov.tail("g1", off)
    assert [o.payload["seq"] for o in got2] == [3, 4] and off2 == f.stat().st_size
    assert [o.payload["seq"] for o in prov.observations("g1", 0)] == [0, 1, 2, 3, 4]
    assert prov.tail("nope", 0) is None
    # done marker / final response -> is_final; archive moves a finished, idle game out of the scanned directory but it stays readable on demand
    assert not prov.is_final("g1")
    (root / "g1.final.json.gz").write_bytes(b"x")
    assert prov.is_final("g1")
    old = time.time() - 10 * 3600
    for p in root.glob("g1.*"):
        os.utime(p, (old, old))
    assert PL.archive_finished(root, 8) == ["g1"] and not list(root.glob("g1.*"))
    assert prov.is_final("g1") and prov.signature("g1") is not None and len(prov.observations("g1", 0)) == 5


def test_archive_never_moves_a_game_that_is_still_written(tmp_path):
    from live_poller import poller as PL
    root = tmp_path / "live_obs"
    root.mkdir()
    (root / "g2.jsonl").write_text("{}\n")
    (root / "g2.final.json.gz").write_bytes(b"x")
    assert PL.archive_finished(root, 8) == [] and (root / "g2.jsonl").exists()


def test_live_loop_does_not_scan_finished_games_with_a_final_marker_after_consumption(tmp_path, cs):
    from live_poller import poller as PL
    root = tmp_path / "obs"
    root.mkdir()

    class Prov(FakeProvider):
        def __init__(self, games):
            super().__init__(games)
            self.reads = 0

        def observations(self, gid, since_ns):
            self.reads += 1
            return super().observations(gid, since_ns)

        def is_final(self, gid):
            return (root / f"{gid}.final.json.gz").exists()
    sup, prov, clock, run, live, _ = make_world(tmp_path / "rt", cs, n_games=4, n_obs=6, provider_cls=Prov)
    for g in ("g0", "g1", "g2", "g3"):
        (root / f"{g}.final.json.gz").write_bytes(b"x")
    clock.t = TIP + dt.timedelta(hours=1)
    run.cycle()
    assert run.done_games == {"g0", "g1", "g2", "g3"}
    r0 = prov.reads
    for _ in range(5):
        run.cycle()
    assert prov.reads == r0                                                   # consumed + marked: never read again


# ------------------------------------------------------------------------------------------------------------------------------ health / watchdog
def test_health_stale_flag_and_fields(tmp_path):
    hb = livehealth.Heartbeat(tmp_path)
    assert livehealth.read(tmp_path.parent / "nothing")["stale"] is None
    hb.beat(cycle=5, games_live=3)
    d = livehealth.read(tmp_path)
    assert d["stale"] is False and d["cycle_age_s"] < 5 and d["last_cycle_ts"] and d["last_cycle"]["games_live"] == 3 and d["rss_mb"]
    old = livehealth.read(tmp_path, now=time.time() + 181)
    assert old["stale"] is True and old["cycle_age_s"] > 180
    assert livehealth.read(tmp_path, now=time.time() + 100)["stale"] is False


def test_api_health_reports_cycle_age_and_stale(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setenv("NCAAB_MACHINE_DATA", str(tmp_path))
    from ncaab_machine import api
    c = TestClient(api.app)
    r = c.get("/api/health").json()
    assert r["ok"] is True and r["stale"] is None
    livehealth.Heartbeat(tmp_path).beat(cycle=1)
    r = c.get("/api/health").json()
    assert r["ok"] and r["stale"] is False and r["cycle_age_s"] is not None and "rss_mb" in r and "last_cycle_ts" in r
    (tmp_path / livehealth.FILE).write_text(json.dumps({"last_cycle_ts": time.time() - 400, "pid": os.getpid()}))
    r = c.get("/api/health").json()
    assert r["ok"] is True and r["stale"] is True and r["cycle_age_s"] > 399


def test_watchdog_pings_only_while_the_loop_makes_progress(tmp_path, monkeypatch):
    d = tempfile.mkdtemp(dir="/tmp")
    sock_path = os.path.join(d, "n.sock")
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    srv.bind(sock_path)
    srv.settimeout(0.05)
    monkeypatch.setenv("NOTIFY_SOCKET", sock_path)
    monkeypatch.setenv("WATCHDOG_USEC", "600000")                              # WatchdogSec=0.6 -> ping every 0.2 s
    hb = livehealth.Heartbeat(tmp_path, progress_s=0.5)
    assert hb.start_watchdog()

    def drain():
        n = 0
        while True:
            try:
                m = srv.recv(100)
            except socket.timeout:
                return n
            n += m == b"WATCHDOG=1"
    t_end = time.time() + 1.0
    got = 0
    while time.time() < t_end:
        hb.beat()                                                               # a healthy loop
        got += drain()
    assert got >= 2
    time.sleep(0.9)                                                             # a hung loop: no beat for longer than progress_s
    drain()
    time.sleep(0.8)
    assert drain() == 0
    hb.stop()
    srv.close()


def test_runtime_runner_writes_heartbeat_each_cycle_and_wraps_supervisor_cycle(tmp_path, cs):
    sup, prov, clock, run, live, logs = make_world(tmp_path, cs, n_games=1, n_obs=4, runtime=True)
    p = tmp_path / livehealth.FILE
    clock.t = TIP + dt.timedelta(minutes=3)
    run.cycle()
    t1 = json.loads(p.read_text())["last_cycle_ts"]
    time.sleep(0.02)
    sup.cycle()                                                                 # a supervisor cycle is progress too (pregame work)
    assert json.loads(p.read_text())["last_cycle_ts"] > t1
    multi.PROGRESS = None


def test_api_live_routes_are_bounded(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    root = tmp_path / "obs"
    root.mkdir()
    monkeypatch.setenv("NCAAB_LIVE_OBS", str(root))
    monkeypatch.setenv("NCAAB_MACHINE_DATA", str(tmp_path / "rt"))
    (tmp_path / "rt").mkdir()
    for i in range(200):                                                        # 200 finished games with big polls files
        (root / f"{i}.polls.jsonl").write_text("".join(json.dumps({"row": "poll", "receipt_ns": k, "http_status": 200, "game_state": "post"}) + "\n" for k in range(2000)))
    from ncaab_machine import api
    t0 = time.perf_counter()
    r = TestClient(api.app).get("/api/live").json()
    assert len(r["games"]) == 60 and time.perf_counter() - t0 < 3.0


def test_api_live_game_never_loads_the_registry_and_reads_archived_games(tmp_path, monkeypatch, cs):
    """GET /api/live/<gid> / records(): one game's files only, no registry discovery (that imported every model package in the API process), archived games stay readable."""
    from fastapi.testclient import TestClient
    from live_poller import poller as PL
    root = tmp_path / "live_obs"
    root.mkdir()
    fin = tmp_path / "live_obs_finished"
    fin.mkdir()
    (fin / "g9.jsonl").write_text("".join(json.dumps(_row(i, 1000 + i)) + "\n" for i in range(4)))
    (fin / "g9.polls.jsonl").write_text(json.dumps({"row": "poll", "receipt_ns": 5, "http_status": 200, "game_state": "post"}) + "\n")
    rt = tmp_path / "rt"
    rt.mkdir()
    monkeypatch.setenv("NCAAB_LIVE_OBS", str(root))
    monkeypatch.setenv("NCAAB_LIVE_OBS_FINISHED", str(fin))
    monkeypatch.setenv("NCAAB_MACHINE_DATA", str(rt))
    monkeypatch.setenv("NCAAB_API_READONLY", "1")
    monkeypatch.setattr(REG, "get", lambda *a, **k: (_ for _ in ()).throw(AssertionError("registry discovery must not run for a records read")))
    from ncaab_machine import api
    api._rt.clear()
    sup = SUP.Supervisor(FakeProvider([]), rt, clock=Clock(TIP), registry=reg_with(FakeModel("M2")))
    api._rt["sup"], api._rt["shadow"] = sup, None
    r = TestClient(api.app).get("/api/live/g9")
    assert r.status_code == 200 and r.json()["feed"]["n_observations"] == 4 and r.json()["feed"]["last_game_state"] == "post"
    api._rt.clear()
