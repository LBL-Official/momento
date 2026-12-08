"""Registry interface, multi-model runs, availability reruns, live pairings, per-model / live / Kalshi evaluation."""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

from ncaab_machine import evaluation as EV
from ncaab_machine import multi
from ncaab_machine import registry as REG
from ncaab_machine import supervisor as SUP
from ncaab_machine.shadow import FileLinesSource, ShadowCollector

from test_runtime import TIP, Clock, FakeProvider, cs, make  # noqa: F401

UTC = dt.timezone.utc


class FakeModel:
    def __init__(self, mid, reads=False, p=0.6, fail=None, market=False):
        self.model_id, self.version, self.status = mid, f"{mid}-test-1", "development"
        self.reads_availability, self.uses_market, self.p, self.fail, self.calls, self.seen = reads, market, p, fail, 0, []

    def predict(self, inp):
        self.calls += 1
        self.seen.append(inp)
        if self.fail == "eligible" and self.calls == 1:
            raise REG.NotEligible("training not through yesterday")
        if self.fail == "unavailable":
            raise REG.Unavailable("no player data")
        return REG.Forecast(self.model_id, self.version, self.p, margin={"mean": 4.0}, total={"mean": 141.0}, provenance={"seed": inp.seed})


class FakeLive:
    def __init__(self, lid="L2", pairs=("M2",)):
        self.live_id, self.version, self.pairs_with, self.status, self.needs_kinds = lid, f"{lid}-test-1", pairs, "development", ("score_state",)

    def start(self, inp, pregame):
        return {"p0": pregame.p_home}

    def update(self, st, obs):
        p = min(0.99, max(0.01, st["p0"] + 0.01 * (obs.home_score - obs.away_score)))
        return st, REG.LiveForecast(self.live_id, "M2", obs.gid, obs.received_ns, obs.received_ns, p)


def reg_with(*items):
    r = REG.Registry()
    for it in items:
        (r.add_model if hasattr(it, "model_id") else r.add_live)(it)
    return r


def test_registry_validation_and_pairings():
    r = reg_with(FakeModel("M2"), FakeModel("M5"), FakeLive("L2", ("M2",)), FakeLive("L6", ("M5",)))
    assert r.active_pairings() == [("M2", "L2"), ("M5", "L6")]             # every cell is a candidate; the adapter's pairs_with decides
    assert ("M5", "L2") not in r.active_pairings()                         # L2 does not declare M5
    with pytest.raises(ValueError):
        r.add_model(FakeModel("M9"))
    with pytest.raises(TypeError):
        r.add_model(object())
    d = r.describe()
    assert "M1" in d["missing_models"] and d["interface"] == REG.INTERFACE_VERSION


def test_discover_loads_register_files_and_records_failures(tmp_path):
    (tmp_path / "m3").mkdir(); (tmp_path / "m4").mkdir(); (tmp_path / "l2").mkdir()  # noqa: E702
    (tmp_path / "m3" / "register.py").write_text(
        "from ncaab_machine import registry as R\n"
        "class M:\n model_id='M3'; version='x'; status='development'; reads_availability=False; uses_market=False\n"
        " def predict(self, i): return R.Forecast('M3','x',0.5)\n"
        "def register(reg): reg.add_model(M())\n")
    (tmp_path / "m4" / "register.py").write_text("raise RuntimeError('boom')\n")
    (tmp_path / "l2" / "register.py").write_text("def register(reg): pass\n")
    r = REG.Registry().discover(tmp_path)
    assert "M3" in r.models and "m4" in r.load_errors and "boom" in r.load_errors["m4"]


def test_multi_models_initial_lineup_and_blocked_retry(tmp_path, cs, monkeypatch):
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    m2, m3, m4, m5 = FakeModel("M2", reads=True), FakeModel("M3", reads=False), FakeModel("M4", fail="eligible"), FakeModel("M5", fail="unavailable")
    sup.registry = reg_with(m2, m3, m4, m5)
    r = sup.cycle()
    assert r["error"] is None, r
    st = {x["model_id"]: x["status"] for x in sup.db.execute("SELECT model_id, status FROM model_status").fetchall()}
    assert st == {"M2": "done", "M3": "done", "M4": "done", "M5": "unavailable"}   # M4 blocked once, retried in the same cycle
    assert m4.calls == 2 and m2.calls == 1 and m5.calls == 1
    # availability change: only M2 (reads_availability) reruns; M3 skipped
    clock.adv(hours=6)
    prov.signals.append((clock.t, "p1", "out", "g1"))
    sup.cycle()
    assert m2.calls == 2 and m3.calls == 1
    rows = sup.db.execute("SELECT model_id, count(*) n, sum(superseded_by IS NULL) pub FROM forecasts GROUP BY model_id").fetchall()
    by = {r_["model_id"]: (r_["n"], r_["pub"]) for r_ in rows}
    assert by["M2"] == (2, 1) and by["M3"] == (1, 1) and by["M1"] == (2, 1)
    # PIT / market isolation: availability fp reflects only receipt <= cutoff; market hidden from non-market models
    assert all(i.cutoff <= i.now <= TIP and i.market is None for i in m2.seen)
    assert m2.seen[0].seed != m2.seen[1].seed and m2.seen[0].seed == multi.seed_for("g1", "M2", m2.seen[0].cutoff.isoformat())
    f = multi.published(sup, "g1", "M2")
    assert dt.datetime.fromisoformat(f["received_at"]) <= TIP and multi.load_forecast(sup, f["forecast_id"]).model_id == "M2"


def test_mislabelled_or_junk_forecast_is_an_error_not_stored(tmp_path, cs):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    bad = FakeModel("M2", p=1.2)
    sup.registry = reg_with(bad)
    sup.cycle()
    assert sup.db.execute("SELECT status FROM model_status WHERE model_id='M2'").fetchone()[0] == "error"
    assert sup.db.execute("SELECT count(*) FROM forecasts WHERE model_id='M2'").fetchone()[0] == 0


def _obs(gid, base_ns, n=6):
    return [REG.Observation(gid, base_ns + i * 60_000_000_000, 2 if i > 2 else 1, 600.0 - 60 * i, 30 + 2 * i, 28 + i, None, "score_state", {"source": "test"})
            for i in range(n)] + [REG.Observation(gid, base_ns + 9 * 60_000_000_000, 2, 0.0, 70, 60, None, "final", {})]


def test_live_pairing_replays_stamps_receipt_and_never_looks_ahead(tmp_path, cs, monkeypatch):
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    sup.registry = reg_with(FakeModel("M2"), FakeLive("L2"), FakeLive("L4", ("M4",)))
    sup.cycle()
    base = int(TIP.timestamp() * 1e9) + 60_000_000_000
    prov.obs = {"g1": _obs("g1", base)}
    clock.t = TIP + dt.timedelta(minutes=4)                                   # only 3-4 observations received so far
    live = multi.LiveRunner(sup, sup.registry, clock)
    r = live.cycle()
    assert r["pairings"] == ["M2xL2"] and 0 < r["live_forecasts"] <= 4
    recs = live.records("g1")
    assert all(x["received_ns"] <= int(clock.t.timestamp() * 1e9) for x in recs) and all(x["pairing"] == "M2xL2" for x in recs)
    n1 = len(recs)
    assert live.cycle()["live_forecasts"] == 0                                # idempotent: nothing new
    clock.t = TIP + dt.timedelta(minutes=15)
    live.cycle()
    assert len(live.records("g1")) > n1 and "g1" in live.done_games          # state rebuilt by replay, continued, final seen
    assert not any(x["pairing"] == "M4xL4" for x in live.records("g1"))       # L4 declared for M4 only; no M4 forecast


def test_live_adapter_cannot_restamp(tmp_path, cs):
    class Liar(FakeLive):
        def update(self, st, obs):
            return st, REG.LiveForecast("L2", "M2", obs.gid, obs.received_ns + 5, obs.received_ns + 5, 0.5)
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    sup.registry = reg_with(FakeModel("M2"), Liar())
    sup.cycle()
    prov.obs = {"g1": _obs("g1", int(TIP.timestamp() * 1e9) + 1)}
    clock.t = TIP + dt.timedelta(minutes=30)
    assert multi.LiveRunner(sup, sup.registry, clock).cycle()["live_forecasts"] == 0


def test_shadow_model_freeze_and_per_model_kalshi_evaluation(tmp_path, cs, monkeypatch):
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    inp = tmp_path / "market_in"; inp.mkdir()                                  # noqa: E702
    cap = lambda m, src, p: {"captured_at_ns": int((TIP - dt.timedelta(minutes=m)).timestamp() * 1e9), "gid": "g1", "source": src, "p_home": p,  # noqa: E731
                             "spread_home": -3.0, "total": 140.0}
    (inp / "a.jsonl").write_text(json.dumps(cap(780, "kalshi", 0.56)) + "\n")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    sup.registry = reg_with(FakeModel("M2", p=0.7), FakeModel("M3", p=0.4))
    sh = ShadowCollector(prov, tmp_path, sources=[FileLinesSource(inp)], clock=clock).attach(sup)
    sup.market_fn, sup.line_fn = sh.market_at, sh.line_at
    sh.cycle(); sup.cycle()                                                    # noqa: E702
    with (inp / "a.jsonl").open("a") as f:
        f.write(json.dumps(cap(10, "kalshi", 0.60)) + "\n")
    clock.t = TIP - dt.timedelta(minutes=5)
    sh.cycle()
    clock.t = TIP + dt.timedelta(minutes=5)
    assert sh.cycle()["models_frozen"] == 3                                    # M1, M2, M3
    prov.finals["g1"] = {"home_score": 80, "away_score": 70, "completed_at_ns": 1}
    sh.cycle()
    rep = EV.evaluate(sh)
    assert set(rep["models"]) == {"M1", "M2", "M3"}
    m2 = rep["models"]["M2"]
    assert m2["population"]["with_outcome"] == 1 and m2["markets"]["kalshi"]["closing"]["comparison"]["n_paired"] == 1
    assert m2["markets"]["kalshi"]["closing"]["comparison"]["benchmark"]["mean_forecast"] == pytest.approx(0.60)
    assert rep["model_vs_model"]["M2_vs_M3"]["n_paired"] == 1
    assert sh.cycle()["models_frozen"] == 0                                    # frozen once


def test_live_report_scores_checkpoints_vs_kalshi():
    rng = np.random.default_rng(3)
    live, out, mk = [], {}, []
    for i in range(60):
        gid = f"g{i}"
        win = rng.uniform() < 0.5
        out[gid] = {"home_score": 70 + (5 if win else -5), "away_score": 70}
        for per, clk in ((1, 900.0), (2, 1000.0), (2, 600.0), (2, 100.0)):
            ns = 10**18 + i * 10**12 + (1 if per == 1 else 2) * 10**9 + int(clk) * 10**6
            p = 0.8 if win else 0.2
            live.append({"pairing": "M2xL2", "gid": gid, "received_ns": ns, "p_home": p, "obs_state": {"period": per, "clock_s": clk}})
            mk.append({"source": "kalshi", "gid": gid, "captured_at_ns": ns - 5 * 10**9, "p_home": 0.5})
    rep = EV.live_report(live, out, mk)["M2xL2"]
    cp = rep["checkpoints"]["50%"]
    assert cp["n"] == 60 and cp["brier"] == pytest.approx(0.04) and cp["vs_kalshi"]["verdict"] == "better"
    assert EV.live_report([], {}, []) == {}


def test_freeze_writes_immutable_prediction_store_and_daily_report(tmp_path, cs, monkeypatch):
    from ncaab_machine.prediction_store import PredictionStore
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    sup.registry = reg_with(FakeModel("M2", p=0.7))
    sh = ShadowCollector(prov, tmp_path, sources=[], clock=clock).attach(sup)
    sup.cycle()
    clock.t = TIP + dt.timedelta(minutes=5)
    assert sh.cycle()["models_frozen"] == 2                          # M1 + M2
    ps = PredictionStore(tmp_path)
    r = ps.get("g1", "pregame", "pregame", "M2", None, "receipt_time_recorded")
    assert r["original"] and r["payload"]["p_home"] == 0.7 and ps.verify()["ok"] and ps.verify()["n"] == 2
    assert sh.cycle()["models_frozen"] == 0 and ps.verify()["n"] == 2   # frozen once: nothing re-saved
    rep = __import__("ncaab_machine.evaluation", fromlist=["x"]).evaluate(sh)
    q = rep["markets"]["kalshi"]["quality"]
    assert q["scored_games"] == 0 and q["missing_closing"] == 0


def test_export_upcoming_lists_all_models_with_status_or_reason(tmp_path, cs, monkeypatch):
    import importlib.util, json as _j  # noqa: E401
    spec = importlib.util.spec_from_file_location("export_upcoming", __file__.replace("tests/test_multi.py", "tools/export_upcoming.py"))
    eu = importlib.util.module_from_spec(spec); spec.loader.exec_module(eu)  # noqa: E702
    monkeypatch.setenv("NCAAB_WATCH_EVERY_CYCLE", "1")
    sup, prov, clock = make(tmp_path, cs, TIP - dt.timedelta(hours=12))
    sup.registry = reg_with(FakeModel("M2", p=0.7), FakeModel("M5", fail="unavailable"))
    sup.cycle()
    out = tmp_path / "exp"
    r = eu.build(tmp_path, None, out, now=TIP - dt.timedelta(hours=11))
    assert r["games"] == 1
    d = _j.loads((out / "upcoming" / "g1.json").read_text())
    assert d["game"]["phase"] == "upcoming" and d["forecasts"]["M2"]["status"] == "ok" and d["forecasts"]["M2"]["p_home"] == 0.7
    assert d["forecasts"]["M5"]["status"] == "unavailable" and "no player data" in d["forecasts"]["M5"]["reason"]
    assert d["forecasts"]["M1"]["status"] == "ok" and d["forecasts"]["M3"]["status"] == "not_run" and d["n_models_ok"] == 2
    idx = _j.loads((out / "upcoming_index.json").read_text())
    assert idx["n_games"] == 1 and idx["games"][0]["models"]["M5"] == "unavailable"
