"""V2 calibrated model: loading, versioning, functional form, late-game multipliers, ablation stream, V1 immutability."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from roller.nba_rv_theory import MODEL_VERSION_V1, MODEL_VERSION_V2
from roller.nba_rv_theory.config import Config, apply_calibration, load_config
from roller.nba_rv_theory.model import _state_prior, active_model_version, margin_bucket
from roller.nba_rv_theory.schemas import GameState, Prior
from tests.nba_rv_fixtures import GAME, TOTAL_EV, Scenario, fresh_engine

CAL = Path(__file__).resolve().parents[2] / "research/nba_rv_theory/calibration/CALIBRATION_V2.json"


def _v2_cfg():
    cfg = Config()
    apply_calibration(cfg, str(CAL))
    return cfg


def test_calibration_file_loads_and_versions_everything():
    cal = json.loads(CAL.read_text())
    cfg = _v2_cfg()
    m = cfg.model
    assert active_model_version(cfg.model) == MODEL_VERSION_V2 and active_model_version(Config().model) == MODEL_VERSION_V1
    assert m.calibration_version == cal["calibration_version"] and m.calibration_hash == cal["calibration_hash"] and len(m.calibration_hash) == 16
    assert m.sigma_margin_full == cal["sigma_margin_full"] and m.margin_time_exponent == cal["margin_time_exponent"]
    assert 0.3 < m.margin_time_exponent < 0.6 and 0.2 < m.total_time_exponent < 0.7
    assert m.q4_late_margin_multipliers["0-3"] > 1.2 and m.q4_late_margin_multipliers["8-12"] < 1.0
    assert cfg.engine_fingerprint() != Config().engine_fingerprint(), "calibration changes the config fingerprint"
    # loading through the config file path
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        json.dump({"model": {"calibration_file": str(CAL)}}, fh)
    cfg2 = load_config(fh.name)
    assert cfg2.model.calibration_hash == m.calibration_hash
    with pytest.raises(FileNotFoundError):
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh2:
            json.dump({"model": {"calibration_file": "/nonexistent/CAL.json"}}, fh2)
        load_config(fh2.name)


def test_functional_form_and_late_game_multipliers():
    cfg = _v2_cfg().model
    prior = Prior(sigma_margin=cfg.sigma_margin_full, sigma_total=cfg.sigma_total_full)
    st = GameState(status="in", period=4, clock_s=120.0, home_score=100, away_score=99)   # f = 120/2880 = 0.0417, tied-ish
    f = 120 / 2880
    mu, var, sig = _state_prior("M", st, prior, cfg, f)
    base = cfg.sigma_margin_full * f ** cfg.margin_time_exponent
    assert sig == pytest.approx(max(cfg.sigma_margin_floor, base * cfg.q4_late_margin_multipliers["0-3"]))
    st2 = GameState(status="in", period=4, clock_s=120.0, home_score=110, away_score=99)  # |d| = 11
    _, _, sig2 = _state_prior("M", st2, prior, cfg, f)
    assert sig2 == pytest.approx(max(cfg.sigma_margin_floor, base * cfg.q4_late_margin_multipliers["8-12"]))
    assert sig > sig2, "late tied games carry more margin uncertainty than late blowouts"
    st3 = GameState(status="in", period=2, clock_s=300.0, home_score=55, away_score=54)
    f3 = (2880 - (720 + 420)) / 2880
    _, _, sig3 = _state_prior("M", st3, prior, cfg, f3)
    assert sig3 == pytest.approx(cfg.sigma_margin_full * f3 ** cfg.margin_time_exponent), "no multiplier outside Q4_late"
    _, _, sigT = _state_prior("T", st3, prior, cfg, f3)
    assert sigT == pytest.approx(cfg.sigma_total_full * f3 ** cfg.total_time_exponent)
    assert margin_bucket(-3) == "0-3" and margin_bucket(21) == "21+"


def test_v2_engine_stamps_versions_and_logs_prior_only_ablation():
    cfg = _v2_cfg()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    fv = a.fit.fairs[f"{TOTAL_EV}-225"]
    assert fv.model_version == MODEL_VERSION_V2 and fv.calibration_hash == cfg.model.calibration_hash and fv.model_id == "STRUCTURAL_RV"
    po = a.fit.ablations["PRIOR_ONLY"][f"{TOTAL_EV}-225"]
    assert po.model_id == "PRIOR_ONLY" and po.n_points == 0 and po.p_fair != fv.p_fair
    fair_c = int(round(fv.p_fair * 100))
    sc.requote(f"{TOTAL_EV}-225", fair_c - 16, fair_c - 14); sc.tick(dt_ms=1200)
    store.maybe_flush(force=True); store.close()
    day = store.days()[0]
    sigs = [r for r in store.iter_stream(day, GAME, "signals") if r.get("signal_type") == "STRUCTURAL_RV"]
    assert sigs and all(r["model_version"] == MODEL_VERSION_V2 and r["calibration_hash"] == cfg.model.calibration_hash and r["code_commit"] not in ("", None) for r in sigs)
    abl = list(store.iter_stream(day, GAME, "fair_ablation"))
    assert abl and {r["model_id"] for r in abl} == {"PRIOR_ONLY", "NO_SAME_FAMILY"}
    models = list(store.iter_stream(day, GAME, "model"))
    assert models[-1]["calibration_version"] == cfg.model.calibration_version and models[-1]["code_commit"]


def test_v1_defaults_unchanged_without_calibration():
    m = Config().model
    assert (m.sigma_margin_full, m.sigma_total_full, m.margin_time_exponent, m.total_time_exponent) == (13.0, 20.0, 0.5, 0.5)
    assert m.q4_late_margin_multipliers == {} and m.calibration_version == "UNCALIBRATED_PRIOR_DEFAULTS"


def test_no_same_family_ablation_is_logged_and_distinct():
    cfg = _v2_cfg()
    eng, store, _ = fresh_engine(cfg)
    sc = Scenario(eng)
    sc.markets(); sc.betonline(); sc.snapshots(); sc.state("in", 2, 300.0, 55, 50); sc.tick()
    a = eng.actors[GAME]
    from tests.nba_rv_fixtures import SPREAD_EV, WINNER_EV
    sp = f"{SPREAD_EV}-IND5"
    base, nsf, po = a.fit.fairs[sp], a.fit.ablations["NO_SAME_FAMILY"][sp], a.fit.ablations["PRIOR_ONLY"][sp]
    assert nsf.model_id == "NO_SAME_FAMILY" and nsf.n_points < base.n_points and nsf.n_points > 0, "spread target keeps winner points only"
    assert base.p_fair != nsf.p_fair and nsf.p_fair != po.p_fair
    tot = f"{TOTAL_EV}-225"
    assert a.fit.ablations["NO_SAME_FAMILY"][tot].n_points == 0, "total target without its ladder has no market information"
    win = f"{WINNER_EV}-IND"
    assert a.fit.ablations["NO_SAME_FAMILY"][win].p_fair == a.fit.fairs[win].p_fair, "winner baseline already excludes its family"
    store.maybe_flush(force=True); store.close()
    day = store.days()[0]
    ids = {r["model_id"] for r in store.iter_stream(day, GAME, "fair_ablation")}
    assert ids == {"PRIOR_ONLY", "NO_SAME_FAMILY"}
