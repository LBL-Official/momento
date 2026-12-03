"""Tests for the NCAAB M2 / M3 / M4 transpositions: contract, PIT leakage (file-level), cold start, eligibility, determinism, simulator invariants."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from m234_synth import make_db   # noqa: E402
from ncaab_machine import m234_common as C   # noqa: E402
from ncaab_machine import registry as R      # noqa: E402

TARGET = dt.date(2026, 12, 21)       # day 50 of the synthetic season


@pytest.fixture(scope="module")
def dbs(tmp_path_factory):
    d = tmp_path_factory.mktemp("m234")
    return make_db(d / "a.duckdb"), make_db(d / "b.duckdb", garbage_from=TARGET)


@pytest.fixture(scope="module")
def reg():
    return R.Registry().discover()


def _hist(path):
    return C.load_history(path)


def _inputs(h, a, d=TARGET, neutral=False, cut=None, seed=11, n_sims=1000):
    tip = dt.datetime(d.year, d.month, d.day, 19, tzinfo=dt.timezone.utc)
    return R.GameInputs(gid="x", home=h, away=a, tip=tip, date_et=d.isoformat(), neutral=neutral, cutoff=cut or tip - dt.timedelta(minutes=30), now=tip - dt.timedelta(hours=1),
                        seed=seed, n_sims=n_sims)


def _model(reg, mid, path):
    m = reg.models[mid]
    return type(m)(hist_loader=lambda: _hist(path))


def test_registered_without_errors(reg):
    for m in ("m2", "m3", "m4"):
        assert m not in reg.load_errors, reg.load_errors.get(m)
    for mid in ("M2", "M3", "M4"):
        assert mid in reg.models and reg.models[mid].status == "development" and reg.models[mid].uses_market is False


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_contract_and_labels(reg, dbs, mid):
    f = _model(reg, mid, dbs[0]).predict(_inputs("3", "7"))
    assert f.model_id == mid and 0.0 < f.p_home < 1.0
    for blk in (f.margin, f.total):
        assert {"mean", "sd", "q05", "q50", "q95"} <= set(blk) and blk["q05"] <= blk["q50"] <= blk["q95"]
    lab = f.provenance["labels"]
    assert lab["status"] == "experimental" and lab["out_of_sample"] is False
    assert f.not_modelled and f.uncertainty and f.provenance["season"] == "2026-27" and f.provenance["season_gate"] == "ok"


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_pit_leakage_file_level(reg, dbs, mid):
    """DB b differs from DB a for every game dated >= TARGET (including the target game's own result and box). Output must be identical."""
    fa = _model(reg, mid, dbs[0]).predict(_inputs("3", "7"))
    fb = _model(reg, mid, dbs[1]).predict(_inputs("3", "7"))
    assert fa.p_home == fb.p_home and fa.margin == fb.margin and fa.total == fb.total
    # and the garbage really is different (the test can fail): total scoring differs on the later games
    ha, hb = _hist(dbs[0]), _hist(dbs[1])
    la, lb = [g for g in ha.games if g.date >= TARGET], [g for g in hb.games if g.date >= TARGET]
    assert la and [g.hp for g in la] != [g.hp for g in lb]
    assert [g.hp for g in ha.games if g.date < TARGET] == [g.hp for g in hb.games if g.date < TARGET]


def test_training_table_and_rows_before_strict(dbs):
    h = _hist(dbs[0])
    T = C.training_table(h, TARGET, C.pregame_features)
    assert T["dates"] and max(T["dates"]) < TARGET
    for t in ("3", "7"):
        assert all(g.date < TARGET for g, _ in h.rows_before(t, TARGET))
    same_day = [g for g in h.games if g.date == dt.date(2026, 12, 5)][0]
    assert all(g.date < same_day.date for g, _ in h.rows_before(same_day.home, same_day.date))


def test_pit_known_cutoff_excludes_late_games(dbs):
    h = _hist(dbs[0])
    g = [x for x in h.games if x.date == dt.date(2026, 12, 20)][0]
    early = int(dt.datetime(2026, 12, 20, 0, tzinfo=dt.timezone.utc).timestamp() * 1e9)       # before every 12-20 result was known
    a = h.rows_before(g.home, TARGET, early)
    b = h.rows_before(g.home, TARGET)
    assert len(a) == len(b) - 1 and all(x.pit_ns is None or x.pit_ns <= early for x, _ in a)


def test_availability_proxy_is_pit(dbs):
    h = _hist(dbs[0])
    full = C.miss_shares(h, "3", TARGET)
    # shrinking the horizon to an earlier date can only use earlier player rows
    early = C.miss_shares(h, "3", dt.date(2026, 11, 2))
    assert early["known"] == 0.0 and full["known"] == 1.0 and 0 <= full["miss_last"] <= 1.5


def test_season_gate_refuses_old_seasons(dbs):
    with pytest.raises(C.PitError):
        C.load_history(dbs[0], season="2025-26")
    h = C.load_history(dbs[0], season="2025-26", infra_only=True)      # no rows for that season in the synthetic DB; the flag must stamp it
    assert C.season_gate(h)["status"] == C.NOT_FOR_FORECASTS and len(h.games) == 0


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_cold_start_unavailable_never_filled(reg, dbs, mid):
    with pytest.raises(R.Unavailable):
        _model(reg, mid, dbs[0]).predict(_inputs("3", "7", d=dt.date(2026, 11, 2)))
    with pytest.raises(R.Unavailable):
        _model(reg, mid, dbs[0]).predict(_inputs("3", "zzz-unknown-team"))


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_not_eligible_with_little_history_and_after_tip(reg, dbs, mid):
    with pytest.raises(R.NotEligible):
        _model(reg, mid, dbs[0]).predict(_inputs("3", "7", d=dt.date(2026, 11, 14)))       # teams have history, the training pool is too small
    tip = dt.datetime(2026, 12, 21, 19, tzinfo=dt.timezone.utc)
    with pytest.raises(R.NotEligible):
        _model(reg, mid, dbs[0]).predict(_inputs("3", "7", cut=tip + dt.timedelta(minutes=5)))


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_deterministic_given_seed(reg, dbs, mid):
    a = _model(reg, mid, dbs[0]).predict(_inputs("3", "7", seed=5))
    b = _model(reg, mid, dbs[0]).predict(_inputs("3", "7", seed=5))
    assert a.p_home == b.p_home and a.margin == b.margin


def test_m4_event_parser_and_transitions():
    from ncaab_ext_m4 import events as E
    assert E.kind_of("JumpShot", "x made Three Point Jumper", True, 3) == E.K["3M"]
    assert E.kind_of("JumpShot", "x missed Three Point Jumper", False, 0) == E.K["3X"]
    assert E.kind_of("LayUpShot", "x missed", False, 0) == E.K["2X"]
    assert E.kind_of("MadeFreeThrow", "", False, 0) == E.K["FTX"] and E.kind_of("Substitution", "", False, 0) is None
    ev = {"kind": np.array([1, 8, 2, 7], np.int8), "team": np.array([0, 1, 1, 1], np.int8), "period": np.array([1, 1, 1, 2], np.int8),
          "clock": np.array([1180.0, 1170.0, 1150.0, 1190.0]), "hs": np.array([2, 2, 2, 2], np.int16), "as_": np.array([0, 0, 0, 0], np.int16)}
    tr = E.transitions(ev)
    assert list(tr["prev_kind"]) == [0, 1, 8, 0] and list(tr["flip"]) == [1, 1, 0, 1]        # period starts: START with the opposite team
    assert np.allclose(tr["dur"], [20.0, 10.0, 20.0, 10.0]) and list(tr["pclass"]) == [0, 0, 0, 1]


def test_m4_simulator_invariants_and_symmetry(reg, dbs):
    import ncaab_ext_m4.model as M
    h = _hist(dbs[0])
    b = M.fit_bundle(h, TARGET)
    v = np.array([0.5, 0.17, 0.3, 0.3, 0.38, 0.5, 0.17])
    r = M.simulate(b, v, v, 3000, seed=3, neutral=True)
    assert r["unfinished"] == 0 and (r["hs"] >= 0).all() and (r["as_"] >= 0).all()
    assert ((r["hs"] != r["as_"])).all()                      # games never end tied
    f = M.forecast_from_sims(r)
    assert abs(f["p_home"] - 0.5) < 4 * f["p_se"] + 0.01        # identical teams, no home term: symmetric
    r2 = M.simulate(b, v, v, 3000, seed=3, neutral=True)
    assert (r["hs"] == r2["hs"]).all()                          # same seed, same game
    assert 60 < f["total"]["mean"] < 260 and 0 <= f["p_ot"] < 0.3
