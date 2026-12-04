"""M5-M8 (NCAAB): PIT / leakage, season guard, cold start, no placeholders, registry discovery, equation sanity. Synthetic history, no DB needed."""
from __future__ import annotations

import copy
import datetime as dt
import importlib.util
import sys
from pathlib import Path

import numpy as np
import pytest

from ncaab_machine import registry as REG
from ncaab_machine.mm import avail as AV, dataset as D, hist as H, stats as S, walk as W

MACHINE = Path(__file__).resolve().parents[2]


def mod(m):
    name = f"ncaab_ext_{m}"
    if f"{name}.model" not in sys.modules:
        d = MACHINE / m
        if name not in sys.modules:
            spec = importlib.util.spec_from_file_location(name, d / "__init__.py", submodule_search_locations=[str(d)])
            pm = importlib.util.module_from_spec(spec); sys.modules[name] = pm; spec.loader.exec_module(pm)
        importlib.import_module(f"{name}.model")
    return sys.modules[f"{name}.model"]


def synth(n_teams=24, days=30, seed=3) -> H.History:
    """Synthetic season with true team strengths so models have something to find."""
    rng = np.random.default_rng(seed)
    h = H.History.__new__(H.History)
    h.season, h.infra, h.db = "2026-27", False, None
    strength = rng.normal(0, 8, n_teams)
    games, k = [], 0
    d0 = dt.date(2026, 11, 1)
    for day in range(days):
        order = rng.permutation(n_teams)
        for i in range(0, n_teams - 1, 2):
            a, b = int(order[i]), int(order[i + 1])
            neutral = bool(rng.random() < 0.2)
            m = strength[a] - strength[b] + (0 if neutral else 3.5) + rng.normal(0, 11)
            tot = 140 + rng.normal(0, 14)
            hs, as_ = int(round((tot + m) / 2)), int(round((tot - m) / 2))
            def box(sc):
                fga = int(rng.integers(50, 65)); fgm = int(fga * rng.uniform(0.4, 0.5)); f3a = int(fga * 0.4); f3m = int(f3a * rng.uniform(0.28, 0.4)); fta = int(rng.integers(12, 25))
                return {"home": False, "points": sc, "fgm": fgm, "fga": fga, "fg3m": f3m, "fg3a": f3a, "ftm": int(fta * 0.7), "fta": fta, "oreb": int(rng.integers(6, 14)),
                        "dreb": int(rng.integers(18, 28)), "ast": int(rng.integers(8, 18)), "stl": 6, "blk": 3, "tov": int(rng.integers(8, 16)), "pf": 16}
            ta, tb = f"T{a}", f"T{b}"
            k += 1
            games.append({"gid": f"G{k}", "date": (d0 + dt.timedelta(days=day)).isoformat(), "tip": None, "home": ta, "away": tb, "hs": hs, "as": as_, "neutral": neutral, "conf": False,
                          "periods": 2, "hc": str(a % 3), "ac": str(b % 3), "box": {ta: box(hs), tb: box(as_)}})
    h.games = games
    h.by_gid = {g["gid"]: g for g in games}
    h._dates = [g["date"] for g in games]
    from collections import defaultdict
    h.team_games = defaultdict(list)
    for g in games:
        for t in (g["home"], g["away"]):
            h.team_games[t].append((g["date"], g["gid"]))
    h._tdates = {t: [d for d, _ in v] for t, v in h.team_games.items()}
    h.pgames = {}
    for g in games:
        for t in (g["home"], g["away"]):
            h.pgames[(g["gid"], t)] = {f"{t}p{j}": {"athlete_id": f"{t}p{j}", "name": f"{t}p{j}", "starter": j < 5, "did_not_play": False, "minutes": 32.0 - 3 * j, "fgm": 4, "fga": 9, "fg3m": 1,
                                                     "fg3a": 3, "ftm": 2, "fta": 3, "oreb": 1, "dreb": 3, "ast": 2, "stl": 1, "blk": 0, "tov": 2, "pf": 2, "pts": 11} for j in range(9)}
    return h


def test_season_guard_refuses_older_seasons():
    with pytest.raises(H.SeasonRefused):
        H.require_fit_season("2025-26")
    H.require_fit_season("2026-27")
    H.require_fit_season("2025-26", infra=True)        # infrastructure check only


def test_pit_before_excludes_same_day():
    h = synth()
    d = h.dates()[10]
    assert all(g["date"] < d for g in h.before(d)) and h.on(d)
    t = h.games[100]["home"]
    assert all(g["date"] < h.games[100]["date"] for g in h.team_prior(t, h.games[100]["date"]))


def test_m5_leakage_flip_future_outcomes_changes_nothing():
    m5 = mod("m5")
    h = synth(); d = h.dates()[20]
    spec = m5.Spec(lam_r=5, lam_h=10, lam_c=2, lam_t=5, level_window_days=14, variant="none")
    f1 = m5.Fit(h.before(d), d, spec)
    h2 = copy.deepcopy(h)
    for g in h2.games:
        if g["date"] >= d:
            g["hs"], g["as"] = g["as"] + 7, g["hs"] - 3         # flip / corrupt every outcome on or after the target date
    f2 = m5.Fit(h2.before(d), d, spec)
    g = h.on(d)[0]
    assert f1.contrast(g["home"], g["away"], g["neutral"]) == f2.contrast(g["home"], g["away"], g["neutral"])


def test_m5_swap_symmetry_on_neutral_court():
    m5 = mod("m5")
    h = synth(); d = h.dates()[20]
    fit = m5.Fit(h.before(d), d, m5.Spec(lam_c=2.0))
    a, b = "T1", "T2"
    m1, v1, t1, tv1 = fit.contrast(a, b, True); m2, v2, t2, tv2 = fit.contrast(b, a, True)
    assert abs(m1 + m2) < 1e-9 and abs(v1 - v2) < 1e-9 and abs(t1 - t2) < 1e-9


def test_m5_unseen_team_widens_uncertainty_and_cold_start_flag():
    m5 = mod("m5")
    h = synth(); d = h.dates()[20]
    spec = m5.Spec(variant="none")
    fit = m5.Fit(h.before(d), d, spec)
    seen = m5.forecast_game(fit, spec, None, {"gid": "X", "date": d, "home": "T1", "away": "T2", "neutral": False}, 1)
    unseen = m5.forecast_game(fit, spec, None, {"gid": "X", "date": d, "home": "T1", "away": "ZZZ", "neutral": False}, 1)
    assert unseen["uncertainty"]["parameter_sd_margin"] > seen["uncertainty"]["parameter_sd_margin"]
    assert unseen["extras"]["unseen_team"] == ["ZZZ"] and unseen["extras"]["cold_start"] is True
    assert 0 < seen["p_home"] < 1 and seen["margin"]["q05"] < seen["margin"]["q95"]


def test_m5_refuses_tiny_training_set():
    m5 = mod("m5")
    h = synth(days=3)
    with pytest.raises(ValueError):
        m5.Fit(h.games, "2026-11-04", m5.Spec())


def test_availability_layer_is_pit_and_values_finite():
    h = synth(days=12)
    layer = AV.AvailLayer(h)
    g = h.games[-1]
    c = layer.candidates(g["home"], g["gid"], g["date"])
    assert c and all(0 <= x["p_play"] <= 1 and np.isfinite(x["value"]) for x in c)
    # unplayed (placeholder) path gives the same candidates
    c2 = layer.candidates(g["home"], "NOT_A_GAME", g["date"])
    assert {x["athlete"] for x in c} == {x["athlete"] for x in c2}
    assert AV.BASIS == "PARTICIPATION_HISTORY_NO_REPORTS"


def test_cold_start_is_explicit_never_filled():
    h = synth(days=12)
    store = D.Store(h, None)
    g = h.games[0]
    b, info = store.game_blocks(g, ("roll", 10, 3))
    assert b is None and info["cold_start"] is True
    m6 = mod("m6")
    assert m6.features(store, g)[0] is None


def test_m6_stack_fits_and_returns_probabilities():
    m6, h = mod("m6"), synth(days=40, n_teams=30)
    layer = AV.AvailLayer(h); store = D.Store(h, layer)
    rows = m6.build_rows(store, h.games)
    assert len(rows) > 400
    tr, te = rows[:-60], rows[-60:]
    st = m6.Stack(seed=0).fit(tr)
    p = st.predict(np.array([r["x"] for r in te]))
    assert np.all((p["p"] > 0) & (p["p"] < 1)) and st.train_through == tr[-1]["date"]


def test_m7_forest_leaf_probability_mean_and_oor_flag():
    m7, h = mod("m7"), synth(days=40, n_teams=30)
    store = D.Store(h, AV.AvailLayer(h))
    rows = m7.build_rows(store, h.games, "roll10_diff", True)
    fo = m7.Forest({"max_depth": 3, "min_samples_leaf": 5}, 0).fit(rows[:-50])
    X = np.array([r["x"] for r in rows[-50:]])
    o = fo.predict(X)
    assert np.allclose(o["p_raw"], np.clip(fo.tree_probs(X).mean(0), S.EPS, 1 - S.EPS))
    assert fo.cal_status in ("FITTED_ON_OOF_2026_27", "IDENTITY_TOO_FEW_OOF")


def test_m8_published_reference_and_refit():
    m8, h = mod("m8"), synth(days=40, n_teams=30)
    zero = np.zeros(7)
    assert m8.published_margin(zero) == 0 and abs(float(S.sigmoid(m8.published_logit(zero))) - 0.5) < 1e-12
    assert m8.MARGIN_COEF["dFT"] == 0.196             # canonical table value (0.195 appears only in the paper's worked examples)
    store = D.Store(h, None)
    rows = m8.build_rows(store, h.games, "three_game_mean")
    fo = m8.Refit(True).fit(rows[:-40])
    o = fo.predict(np.array([r["x"] for r in rows[-40:]]))
    assert np.all((o["p"] >= m8.P_FLOOR) & (o["p"] <= 1 - m8.P_FLOOR))
    # a huge published-equation input saturates (the NBA clip caveat), the headline stays floored
    big = np.array([[40.0, 40.0, 40.0, 10.0, 10.0, -10.0, 10.0]])
    assert o["p"].max() <= 1 - m8.P_FLOOR and float(S.sigmoid(m8.published_logit(big))[0]) > 0.999999


def test_walk_forward_never_trains_on_test_date_or_later():
    seen = []
    rows = [{"gid": str(i), "date": f"2026-11-{1 + i // 3:02d}", "x": np.array([float(i)]), "y": i % 2} for i in range(60)]

    class Fit:
        def __init__(self, tr): seen.append(max(r["date"] for r in tr)); self.n = len(tr)
        def predict(self, X): return {"p": np.full(len(X), 0.5)}
    dates = sorted({r["date"] for r in rows})[10:]
    W.walk_forward(rows, dates, lambda tr: Fit(tr), step=1, min_train=10)
    for d, t in zip(dates, seen):
        assert t < d


def test_holm_and_superiority_rule():
    out = S.holm({"a": 0.001, "b": 0.02, "c": 0.5})
    assert out["a"]["reject"] and not out["c"]["reject"] and out["b"]["p_holm"] >= out["b"]["p_raw"]
    assert S.superiority_verdict({"ci95": [-0.1, -0.01]}, True).startswith("BETTER")
    assert S.superiority_verdict({"ci95": [-0.1, -0.01]}, False).startswith("NOMINALLY")
    assert S.superiority_verdict({"ci95": [-0.1, 0.05]}, False) == "NO_DIFFERENCE_DETECTED"


def test_registry_discovers_m5_to_m8_and_declares_status():
    r = REG.Registry().discover(MACHINE)
    for m in ("M5", "M6", "M7", "M8"):
        assert m in r.models, r.load_errors
        assert r.models[m].status == "development" and r.models[m].uses_market is False
    assert r.models["M8"].reads_availability is False and r.models["M5"].reads_availability is True
    assert not [k for k in r.load_errors if k in ("m5", "m6", "m7", "m8")]


def test_m5_heteroscedastic_sigma_lowers_probability_on_big_mismatch():
    m5 = mod("m5")
    h = synth(); d = h.dates()[25]
    base = m5.Spec(variant="none", sigma_g=12.0)
    het = m5.Spec(variant="none", sigma_g=12.0, sigma_a=168.0, sigma_k=0.09)
    fit = m5.Fit(h.before(d), d, base)
    g = {"gid": "X", "date": d, "home": "T1", "away": "ZZZ", "neutral": True}
    fit.bm[fit.idx["T1"]] += 40.0                           # force a 40-point mismatch
    a = m5.forecast_game(fit, base, None, g, 1)["p_home"]; b = m5.forecast_game(fit, het, None, g, 1)["p_home"]
    assert 0.5 < b < a <= 1.0


def test_calcheck_blocks_and_wilson():
    from ncaab_machine.mm import calcheck as K
    rng = np.random.default_rng(0)
    p = rng.uniform(0.05, 0.95, 600); y = (rng.random(600) < p).astype(float)
    r = K.chronological(p, y, [f"2026-11-{1 + i // 50:02d}" for i in range(600)])
    assert r["all"]["slope_ci95"][0] < 1 < r["all"]["slope_ci95"][1] and len(r) == 3
    assert abs(K.wilson_upper(0, 100) - 0.037) < 0.005


def test_derived_pace_pit_and_flags():
    from ncaab_machine.mm import derive as DV
    h = synth(days=12)
    d = h.dates()[6]
    pace, info = DV.expected_pace(h, "T1", "T2", d)
    assert 50 < pace < 90 and info["n_home"] >= 1
    # PIT: corrupting games on/after d changes nothing
    h2 = copy.deepcopy(h)
    for g in h2.games:
        if g["date"] >= d:
            for t in g["box"]: g["box"][t]["fga"] += 30
    assert DV.expected_pace(h2, "T1", "T2", d)[0] == pace
    p0, i0 = DV.expected_pace(h, "T1", "UNSEEN", d)
    assert any("PARTIAL_HISTORY_away_n0" in f for f in i0["flags"])
    _, i1 = DV.expected_pace(h, "A", "B", "2026-10-01")
    assert i1["flags"] == ["PACE_LEAGUE_FALLBACK"]


def test_margin_from_p_is_monotone_antisymmetric():
    from ncaab_machine.mm import derive as DV
    m5 = mod("m5"); sp = m5.Spec(sigma_a=168.0, sigma_k=0.09)
    a, b, c = (DV.margin_from_p(p, sp)[0] for p in (0.3, 0.5, 0.9))
    assert a < b < c and abs(b) < 1e-6
    assert abs(DV.margin_from_p(0.8, sp)[0] + DV.margin_from_p(0.2, sp)[0]) < 1e-6


def test_partial_history_fallback_is_explicit():
    m8 = mod("m8"); h = synth(days=12); store = D.Store(h, None)
    g = h.on(h.dates()[2])[0]                       # teams have 2 earlier games at most
    x, info = m8.features(store, g, "three_game_mean")
    assert x is None and info["cold_start"] is True
    x1, info1 = m8.features(store, g, "three_game_mean", min_games=1)
    assert x1 is not None and info1["home"]["n_games"] < 3


BANNED = [r"machine_validation", r"Momento-machine-v1", r"stryke-v1-dev", r"machine-stryke-v1", r"^\s*(from|import)\s+(machine|stryke|m5|m6|m7|m8|m5t|m8t)\b",
          r"\b48(\.0)?\s*(min|\*|/)", r"MIN_CAP\s*=\s*44"]


def test_no_nba_imports_paths_or_param_files():
    import re
    files = [p for m in ("m5", "m6", "m7", "m8") for p in (MACHINE / m).rglob("*") if p.is_file() and p.suffix in (".py", ".json") and "__pycache__" not in p.parts]
    files += list((Path(__file__).resolve().parents[1] / "ncaab_machine" / "mm").glob("*.py"))
    assert len(files) > 15
    bad = []
    for p in files:
        for i, line in enumerate(p.read_text().splitlines(), 1):
            code = line.split("#")[0]
            for pat in BANNED:
                if re.search(pat, code):
                    bad.append(f"{p.name}:{i}: {pat}")
    # the pattern list itself lives in tests (not scanned); provenance.py documents NBA origins only as prose
    assert not bad, bad


def test_artifacts_name_only_ncaab_inputs():
    import json
    for m in ("m5", "m6", "m7", "m8"):
        txt = json.dumps(json.loads((MACHINE / m / "artifacts" / "spec.json").read_text()))
        assert "stryke-v1" not in txt and "nba" not in txt.lower().replace("nba-", "x")


def test_param_register_is_complete_and_borrowed_have_effect_notes():
    from ncaab_machine.mm import provenance as PV
    assert {v["status"] for v in PV.PARAMS.values()} <= {"FITTED", "BORROWED", "STRUCTURAL"}
    for k, v in PV.PARAMS.items():
        if v["status"] == "BORROWED":
            assert "origin" in v, k
    b = PV.training_block("2026-11-30", 800)
    assert b["league"] == "NCAAB" and b["season"] == "2026-27" and b["nba_data_used"] is False and b["train_through"] == "2026-11-30"
    # constants named in the register still exist in code
    from ncaab_machine.mm import avail, derive
    assert avail.K_MIN == 100.0 and derive.K_PACE == 5.0 and derive.LEAGUE_FALLBACK == 68.0
    m8 = mod("m8"); assert m8.P_FLOOR == 0.005 and m8.MARGIN_COEF["dFG"] == 1.485
