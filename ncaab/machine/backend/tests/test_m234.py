"""Tests for the NCAAB M2 / M3 / M4 transpositions: contract, PIT leakage (file-level), cold start, eligibility, determinism, simulator invariants."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools" / "m234"))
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
    with pytest.raises((R.Unavailable, R.NotEligible)):                                # day 1: no history / no pool: never a number
        _model(reg, mid, dbs[0]).predict(_inputs("3", "7", d=dt.date(2026, 11, 2)))
    f = _model(reg, mid, dbs[0]).predict(_inputs("3", "zzz-unknown-team"))             # unseen side: served only through the LABELLED partial rule
    ph = f.provenance["labels"]["partial_history"]
    assert "prior" in ph["modes"] or "padded" in ph["modes"] and ph["margin_inflation"] >= 1.0 and f.extras["partial_history"] is True
    lp = f.extras["live_prior"]
    assert lp["contract"] == "ncaab-live-prior/1.0" and lp["sd_margin"] == f.margin["sd"] and lp["pace_poss_per_team"] > 0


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


def test_partial_history_fallback_is_labelled_shrunk_and_never_for_zero_history(dbs):
    h = _hist(dbs[0])
    early = dt.date(2026, 11, 3)                       # teams have 0-2 earlier games
    teams = [(g.home, g.away) for g in h.games if g.date == dt.date(2026, 11, 2)][:1][0]
    nh, na = len(h.rows_before(teams[0], early)), len(h.rows_before(teams[1], early))
    assert min(nh, na) < C.MIN_GAMES
    assert C.pregame_features(h, teams[0], teams[1], early, False) is None                       # served rule: refused
    if min(nh, na) >= 1:
        x = C.pregame_features(h, teams[0], teams[1], early, False, partial_k=3.0)
        assert x is not None and x["partial_history"] == 1.0
    assert C.pregame_features(h, "no-such-team", teams[1], early, False) is None                  # served rule: a zero-history side is still refused
    z = C.pregame_features(h, "no-such-team", teams[1], TARGET, False, partial_k=3.0)              # labelled rule: admitted ONLY as the cold-group prior, flagged
    assert z is not None and z["partial_history"] == 1.0 and z["partial_modes"][0] == "prior" and z["min_games"] == 0.0
    full = C.pregame_features(h, "3", "7", TARGET, False, partial_k=3.0)
    assert full["partial_history"] == 0.0 and full == C.pregame_features(h, "3", "7", TARGET, False)   # full history: identical to the served rule


def test_adjusted_form_excludes_the_game_and_later_games(dbs):
    a, b = _hist(dbs[0]), _hist(dbs[1])
    rows = a.rows_before("3", TARGET)
    fa, fb = C.adjusted_form(a, "3", rows, TARGET), C.adjusted_form(b, "3", b.rows_before("3", TARGET), TARGET)
    assert fa == fb                                    # DB b differs only on/after TARGET


def test_m4_pace_calibration_pins_scale_and_scales_totals(dbs):
    import ncaab_ext_m4.model as M
    b = M.fit_bundle(_hist(dbs[0]), TARGET)
    assert b["dur_scale"] > 0 and len(b["pace_calibration"]["trace"]) == 3
    v = np.array([0.5, 0.17, 0.3, 0.3, 0.38, 0.5, 0.17])
    t1 = M.forecast_from_sims(M.simulate(b, v, v, 2000, 1, neutral=True))["total"]["mean"]
    b2 = dict(b, dur_scale=b["dur_scale"] * 1.3)
    t2 = M.forecast_from_sims(M.simulate(b2, v, v, 2000, 1, neutral=True))["total"]["mean"]
    assert t2 < t1                                     # slower events -> fewer points


def test_calibration_report_shape():
    import calibration as CAL
    rng = np.random.default_rng(0)
    rows = []
    for i in range(200):
        p = float(rng.uniform(0.2, 0.9)); y = float(rng.random() < p); m = float(rng.normal(0, 10)); yt = float(rng.normal(148, 14))
        q = lambda mu, sd: {"mean": mu, "sd": sd, "q05": mu - 1.64 * sd, "q25": mu - 0.67 * sd, "q75": mu + 0.67 * sd, "q95": mu + 1.64 * sd}
        rows.append({"date": f"2026-11-{1 + i % 28:02d}", "p": p, "y_win": y, "margin": m, "total": 148.0, "margin_q": q(m, 10), "total_q": q(148.0, 14), "y_margin": m + float(rng.normal(0, 10)), "y_total": yt,
                     "flat": {"p": 0.6, "margin": 5.0, "total": 148.0}})
    r = CAL.report(rows, {"model": "T"})
    assert r["status"] == "ok" and 0.7 < r["win"]["slope"] < 1.4 and set(r["verdict"]) >= {"win_calibrated", "margin_unbiased", "total_unbiased", "intervals_ok"}
    assert CAL.report(rows[:10], {})["status"].startswith("INSUFFICIENT")


# ----------------------------------------------------------------------------------------------- NCAAB-only guard (owner directive 2026-12-03)
import re   # noqa: E402

_MODEL_DIRS = [Path(__file__).resolve().parents[2] / d for d in ("m2", "m3", "m4")]
_SRC = [p for d in _MODEL_DIRS for p in d.glob("*.py")] + [Path(C.__file__)]


def test_no_nba_imports_or_literals_in_sources():
    bad_import = re.compile(r"^\s*(from|import)\s+(machine\b|machine_m[234]|machine_shadow|m234\b|master\b|stryke\b(?!\.))", re.M)
    for p in _SRC:
        t = p.read_text()
        assert not bad_import.search(t), f"{p} imports an NBA package"
        code = "\n".join(l for l in t.splitlines() if not l.lstrip().startswith("#"))
        code = re.sub(r'""".*?"""', "", code, flags=re.S)                 # docstrings may NAME the NBA model they transpose
        assert not re.search(r"Momento-machine-v1|nba\.sqlite|nba_news|rotations/data|cdn\.nba|liveData", code), f"{p} references NBA data"
        assert not re.search(r"\b2880\b|\b48\.0\b|\bquarter", code, re.I), f"{p} carries an NBA game-structure literal"


def test_only_ncaab_parameter_files():
    for d in _MODEL_DIRS:
        for f in d.iterdir():
            if f.suffix in (".json", ".pkl", ".npz", ".sqlite", ".parquet", ".csv"):
                assert f.name == "partial_rule.json", f"unexpected parameter file {f}"
                meta = __import__("json").loads(f.read_text())["measured_on"]
                assert "2026-27" in meta["protocol"] and meta["window"][0].startswith("2026-")


def test_game_structure_comes_from_rules_interface():
    st = C.structure()
    assert (st["n_reg"], st["reg_len"], st["ot_len"], st["game_s"]) == (2, 1200.0, 300.0, 2400.0)
    assert st["bonus"][6] == "shooting" and st["bonus"][7] == "one_and_one" and st["bonus"][9] == "one_and_one" and st["bonus"][10] == "two"
    assert st["reset"][2] is True and st["reset"][3] is False          # fouls reset at the half, carry into OT


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_every_forecast_carries_ncaab_training_provenance(reg, dbs, mid):
    f = _model(reg, mid, dbs[0]).predict(_inputs("3", "7"))
    td = f.provenance["training_data"]
    assert td["league"] == "ncaab" and td["season"] == "2026-27" and td["train_before_et_exclusive"] == TARGET.isoformat()
    assert td["nba_data_used"] is False and td["nba_fitted_parameters_used"] is False and "play-by-play" in td["source"]
    assert f.provenance["rules"]["n_regulation_periods"] == 2 and f.provenance["rules"]["period_s"] == 1200.0
    assert {"fitted_on_ncaab_2026_27", "borrowed_or_assumed"} <= set(f.provenance["parameters"])
    import sys
    assert not any(m.split(".")[0] in ("machine_m2", "machine_m3", "machine_m4", "machine_shadow", "m234") for m in sys.modules)


def test_m4_bonus_state_follows_rules_and_events_count_team_fouls():
    from ncaab_ext_m4 import events as E
    assert E.bonus_flags(6) == (0.0, 0.0) and E.bonus_flags(7) == (1.0, 0.0) and E.bonus_flags(10) == (0.0, 1.0)
    ev = {"kind": np.array([10] * 8 + [2], np.int8), "team": np.array([0] * 8 + [1], np.int8), "period": np.array([1] * 9, np.int8),
          "clock": np.linspace(1190, 1100, 9), "hs": np.zeros(9, np.int16), "as_": np.zeros(9, np.int16)}
    tr = E.transitions(ev)
    assert tr["nf_prev"][-1] == 8 and tr["nf_other"][-1] == 0            # after the 8th home foul, the home team is in the 1-and-1
    ev2 = {k: np.concatenate([v, v]) for k, v in ev.items()}; ev2["period"] = np.array([1] * 9 + [2] * 9, np.int8); ev2["clock"] = np.concatenate([ev["clock"], ev["clock"]])
    assert E.transitions(ev2)["nf_prev"][9] == 0                          # fouls reset at the half


# ----------------------------------------------------------------------------------------------- 3 B matchup features
def test_matchup_snapshot_is_pit_and_preserves_denominators(dbs):
    from ncaab_machine import matchup as MU
    a, b = _hist(dbs[0]), _hist(dbs[1])
    sa, sb = MU.snapshot(a, "3", "7", TARGET), MU.snapshot(b, "3", "7", TARGET)
    assert sa == sb                                                   # stores differ on/after TARGET only
    rows = [g for g in a.games if g.date < TARGET and "3" in (g.home, g.away)]
    fga = sum((g.bh if g.home == "3" else g.ba)["fga"] for g in rows); fg3a = sum((g.bh if g.home == "3" else g.ba)["fg3a"] for g in rows)
    f = sa["home"]["off"]["fg3_rate"]
    assert (f["num"], f["den"]) == (fg3a, fga) and sa["home"]["n_games"] == len(rows)       # numerator / denominator are the raw prior-game counts
    assert sa["contract"] == "ncaab-matchup/1.0" and sa["denominators_preserved"] is True


def test_matchup_shrinkage_pulls_small_samples_to_league_and_conversion_more_than_generation(dbs):
    from ncaab_machine import matchup as MU
    h = _hist(dbs[0]); d = dt.date(2026, 11, 20)
    lg = MU.league(h, d)
    thin = min((t for t in h.log if len(h.rows_before(t, d)) >= 1), key=lambda t: len(h.rows_before(t, d)))
    side = MU.team_side(h, thin, d)["off"]["fg3_pct"]
    assert abs(side["shrunk"] - lg["lg"]["fg3_pct"]) <= abs(side["raw"] - lg["lg"]["fg3_pct"]) + 1e-12 and side["weight_data"] < 0.5
    assert lg["k"]["fg3_pct"] >= lg["k"]["fta_rate"] or lg["k_basis"]["fg3_pct"] != "method_of_moments"     # noisy conversion is shrunk at least as hard as attempt generation


def test_matchup_features_flat_and_ablation(dbs):
    from ncaab_machine import matchup as MU
    h = _hist(dbs[0])
    x, r = MU.features(h, "3", "7", TARGET), MU.features(h, "3", "7", TARGET, shrunk=False)
    assert set(x) == set(r) and "mu_d_tov" in x and "mu_s_orb" in x and "mu_d_luck" in x and x != r


@pytest.mark.parametrize("mid", ["M2", "M3", "M4"])
def test_forecast_saves_matchup_snapshot(reg, dbs, mid):
    f = _model(reg, mid, dbs[0]).predict(_inputs("3", "7"))
    assert f.extras["matchup"]["contract"] == "ncaab-matchup/1.0" and f.extras["matchup"]["as_of_et_exclusive"] == TARGET.isoformat()
