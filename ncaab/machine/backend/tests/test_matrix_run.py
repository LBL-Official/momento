"""Matrix harness: every cell attempted, per-cell statuses, deadline stats, any M's forecast reaches any L, /api/matrix."""
from __future__ import annotations

import datetime as dt
import time

import pytest

from ncaab_machine import matrix_run as MR, multi, registry as REG
from test_multi import FakeLive, FakeModel, _obs
from test_runtime import TIP, make, cs  # noqa: F401


class MLive(FakeLive):
    """Live adapter that records which model's forecast it was started from (any M must reach any L)."""
    seen: list = []

    def __init__(self, lid, pairs=(), sleep=0.0, boom=False, silent=False):
        super().__init__(lid, pairs)
        self.sleep, self.boom, self.silent = sleep, boom, silent
        self.seen = []

    def start(self, inp, pregame):
        self.seen.append(pregame.model_id)
        if self.boom:
            raise RuntimeError("adapter exploded")
        return {"p0": pregame.p_home}

    def update(self, st, obs):
        time.sleep(self.sleep)
        if self.silent:
            return st, None
        return super().update(st, obs)

    def _lf(self, obs):
        return REG.LiveForecast(self.live_id, "Mx", obs.gid, obs.received_ns, obs.received_ns, 0.5)


def test_registry_candidate_table_is_all_64():
    assert len(REG.DEFAULT_PAIRINGS) == 64 and ("M7", "L3") in REG.DEFAULT_PAIRINGS


def test_matrix_runs_every_cell_and_aggregates(tmp_path, cs, monkeypatch):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    models = {m: FakeModel(m, p=0.55) for m in ("M2", "M3", "M5")}
    models["M3"].fail = "unavailable"                                          # M3 has no pregame forecast -> NO_PREGAME on every cell
    reg = REG.Registry()
    for m in models.values():
        reg.add_model(m)
    lives = {"L2": MLive("L2", ("M2",)), "L3": MLive("L3", ()), "L5": MLive("L5", ("M5",), sleep=0.02), "L6": MLive("L6", ("M6",), boom=True),
             "L7": MLive("L7", ("M7",), silent=True)}
    for a in lives.values():
        reg.add_live(a)
    sup.registry = reg
    sup.cycle()
    prov.obs = {"g1": _obs("g1", int(TIP.timestamp() * 1e9) + 1)}
    live = multi.LiveRunner(sup, reg, clock)
    clock.t = TIP + dt.timedelta(hours=1)
    monkeypatch.setattr(MR, "DEADLINE_S", 0.01)
    r = MR.run_matrix(live, ["g1"], lambda g: clock.t, tmp_path, run_id="t1")
    assert r["rows"] == 64
    agg = MR.aggregate(tmp_path, reg, "t1")
    assert agg["n_games"] == 1 and len(agg["cells"]) == 64 and agg["cells_total"] == 64
    c = agg["cells"]
    assert c["M2xL2"]["status"] == "RUNS" and c["M2xL2"]["declared"] and c["M2xL2"]["served"] == 1
    assert c["M5xL2"]["status"] == "RUNS" and not c["M5xL2"]["declared"]          # undeclared cell is still run and measured
    assert c["M2xL3"]["status"] == "RUNS" and c["M5xL3"]["status"] == "RUNS"          # any M's forecast reaches any L
    assert c["M3xL2"]["status"] == "NO_PREGAME"
    assert c["M2xL6"]["status"] == "ERROR" and "exploded" in c["M2xL6"]["errors"][0]
    assert c["M2xL7"]["status"] == "SILENT"
    assert c["M2xL1"]["status"] == "NOT_REGISTERED" and c["M1xL2"]["status"] == "RUNS"     # M1 forecasts come from the supervisor core path even if not in this test registry
    assert c["M5xL5"]["deadline"]["max_s"] >= 0.02 and c["M5xL5"]["deadline"]["over_105s"] > 0   # DEADLINE patched to 10 ms
    assert agg["summary"]["RUNS"] >= 9 and sum(agg["summary"].values()) == 64
    assert set(lives["L3"].seen) == {"M1", "M2", "M5"}                                  # L3 (declares nothing) received both models' forecasts


def test_matrix_rerun_is_idempotent_status(tmp_path, cs):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    reg = REG.Registry(); reg.add_model(FakeModel("M2")); reg.add_live(MLive("L2", ("M2",)))   # noqa: E702
    sup.registry = reg
    sup.cycle()
    prov.obs = {"g1": _obs("g1", int(TIP.timestamp() * 1e9) + 1)}
    clock.t = TIP + dt.timedelta(hours=1)
    live = multi.LiveRunner(sup, reg, clock)
    a = live.run_cell("g1", "M2", "L2", clock.t)
    b = live.run_cell("g1", "M2", "L2", clock.t)
    assert a["status"] == b["status"] == "SERVED" and a["n_forecasts"] > 0 and b["n_forecasts"] == 0 and b["n_emitted"] == a["n_emitted"]


def test_api_matrix_route(tmp_path, cs, monkeypatch):
    from fastapi.testclient import TestClient
    from ncaab_machine import api
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    monkeypatch.setitem(api._rt, "sup", sup)
    monkeypatch.setitem(api._rt, "shadow", None)
    d = TestClient(api.app).get("/api/matrix").json()
    assert d["contract"] == "ncaab-matrix/1.0" and len(d["cells"]) == 64 and d["summary"]["NOT_RUN"] == 64
