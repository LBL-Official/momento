import time, datetime as dt, pytest
from lcommon import deadline as DL
from lcommon.interface import METHODS, LiveMethod, LiveForecast
from helpers import *
import l3


def test_budget_plans_fewer_sims_when_time_is_short():
    b = DL.Budget(deadline_s=105.0, n_sims_max=5000, est_sims_per_s=1000.0)
    assert b.plan_sims() == 5000
    b.started -= 100.0                                      # 5 s left at 1000 sims/s -> 3000
    assert DL.MIN_SIMS <= b.plan_sims() <= 3100
    b.started -= 10.0
    assert b.plan_sims() == DL.MIN_SIMS


def test_arrival_and_report():
    assert DL.classify_arrival(0, int(100e9)) == "ON_TIME" and DL.classify_arrival(0, int(106e9)) == "LATE"
    r = DL.Budget(trigger="MEDIA_TIMEOUT").report(3.0)
    assert r["on_time"] and r["usable_in_stoppage"] and r["stoppage_nominal_s"] == 120.0
    assert not DL.Budget(trigger="MEDIA_TIMEOUT").report(110.0)["on_time"]


def test_late_forecast_flagged_not_on_time():
    class Slow(LiveMethod):
        id = "LX"
        def _forecast(self, snap, budget):
            time.sleep(0.05)
            return LiveForecast("LX", "0", "OK", p_home=0.5)
    f = Slow().forecast(snap(), DL.Budget(deadline_s=0.01))
    assert f.deadline["on_time"] is False


def _registry_pregame():
    from lcommon.providers import _backend
    _backend()
    from ncaab_machine.registry import Forecast, GameInputs
    now = dt.datetime(2026, 12, 1, 23, 0, tzinfo=dt.timezone.utc)
    inp = GameInputs("g1", H, A, now, "2026-12-01", False, now - dt.timedelta(minutes=1), now, 1)
    pre = Forecast("M3", "m3-test", 0.6, margin={"mean": 3.0, "sd": 11.0}, total={"mean": 146.0, "sd": 17.0})
    return inp, pre


def test_adapter_publishes_only_at_triggers_stamped_with_receipt():
    from lcommon.adapter import WrappedAdapter
    from ncaab_machine.registry import Observation
    inp, pre = _registry_pregame()
    ad = WrappedAdapter("L3", ("M3",), l3.L3Method)
    st = ad.start(inp, pre)
    out, t = [], 1_800_000_000 * NS
    seq = [("JumpShot", 1, 1180, 2, 0, "score_state"), ("JumpShot", 1, 1100, 2, 3, "score_state"), ("OfficialTVTimeOut", 1, 960, 2, 3, "timeout"),
           ("JumpShot", 1, 900, 4, 3, "score_state"), ("End Period", 1, 0, 30, 28, "score_state"), ("JumpShot", 2, 1100, 32, 28, "score_state")]
    for i, (typ, per, clk, h, a, kind) in enumerate(seq):
        o = Observation("g1", t + i * 30 * NS, per, clk, h, a, None, kind, {"type": typ, "text": "", "team_id": H if i % 2 == 0 else A, "seq": i})
        st, lf = ad.update(st, o)
        if lf is not None:
            assert lf.received_ns == o.received_ns and lf.live_id == "L3" and lf.model_id == "M3" and 0 < lf.p_home < 1
            assert lf.provenance["label"] == "EXPERIMENTAL"
            out.append((i, lf.provenance["trigger"]))
    assert out == [(0, "TIP"), (2, "MEDIA_TIMEOUT"), (4, "HALFTIME")]
    assert st.published == 3 and st.late == 0


def test_registry_discovery_and_pairings():
    from lcommon.providers import _backend
    _backend()
    from ncaab_machine import registry as RG
    r = RG.Registry()
    from ncaab_machine.m1_adapter import M1Model
    r.add_model(M1Model())
    r.discover()
    assert not {k: v for k, v in r.load_errors.items() if k.startswith("l")}, r.load_errors
    assert set(r.live) >= {f"L{i}" for i in range(1, 9)}
    assert ("M1", "L1") in r.active_pairings() and ("M1", "L8") in r.active_pairings()
    from lcommon.matrix import PAIRS_WITH
    assert all(m in PAIRS_WITH[l] for m, l in r.active_pairings())               # only declared pairings go active (M2xL2, M3xL3, M4xL4 when those models register)
    assert {("M2", "L2"), ("M3", "L3"), ("M4", "L4")} & set(r.active_pairings()) or "M2" not in r.models
