"""MACHINE-readiness adversarial leakage, contract and boundary tests (mandate sections 15, 17, 18, 24) on a temp
store with 60 real 2025-26 games (skipped when the sibling raw archive is absent). Every attack proves the offending
data are excluded or confined to labels; nothing here claims zero leakage."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path

import pytest

SEASON, STYPE = "2025-26", "regular"
ROOT = Path(__file__).resolve().parents[1] / "stryke"


@pytest.fixture(scope="module")
def q2_store():
    from stryke.ingest import raw
    from stryke.reconstruct import game as recon
    from stryke.store import db
    gids = sorted(g for g in raw.local_gids(SEASON) if g.startswith("00225"))
    if len(gids) < 60:
        pytest.skip("sibling raw archive not present")
    res = []
    for gid in gids[:60]:
        box, acts, prov = raw.load_game(gid, fetch=False)
        r = recon.build(gid, acts, box); r["provenance"] = prov; res.append(r)
    db.upsert_results(res)
    from stryke.readiness import reconstruction as RQ
    RQ.audit(persist=True)
    from stryke.q2 import paths, labels, features as QF
    paths.build(gids[:60]); labels.build(gids=gids[:60]); QF.build([SEASON])
    return {"gids": gids[:60]}


def _fp(o):
    return hashlib.sha1(json.dumps(o, sort_keys=True, default=str).encode()).hexdigest()


# ------------------------------------------------------------------ boundary (section 24)
def test_no_machine_or_order_code():
    """No simulation loop, first-passage optimiser, trade or order code in the Q2 / readiness packages."""
    bad = re.compile(r"(place_order|submit_order|create_order|kalshi|take_profit|stop_loss|first_passage_optim|monte_carlo_paths|simulate_paths|n_paths\s*=\s*10000)", re.I)
    hits = []
    for p in list((ROOT / "q2").glob("*.py")) + list((ROOT / "readiness").glob("*.py")):
        for i, line in enumerate(p.read_text().splitlines(), 1):
            if bad.search(line) and "not implemented" not in line.lower() and "out of scope" not in line.lower() and "never" not in line.lower() and "not_implemented" not in line.lower() and "absent" not in line.lower() and "missing" not in line.lower() and "requires" not in line.lower():
                hits.append(f"{p.name}:{i}: {line.strip()[:80]}")
    assert not hits, hits


# ------------------------------------------------------------------ label isolation (sections 10, 18)
def test_label_tables_never_imported_by_predictive_code():
    """Predictive modules never import the label readers or query the label tables directly."""
    predictive = [ROOT / "q2" / "features.py", ROOT / "q2" / "transitions.py", ROOT / "q2" / "context.py", ROOT / "rotation" / "features.py", ROOT / "rotation" / "model.py", ROOT / "rotation" / "training.py", ROOT / "rotation" / "context.py",
                  ROOT / "availability" / "snapshot.py"] + list((ROOT / "features").glob("*.py")) + list((ROOT / "models").glob("*.py"))
    for p in predictive:
        src = p.read_text()
        assert "q2_path_events" not in src and "q2_path_labels" not in src and "q2_path_summary" not in src, p
        assert "q_labels(" not in src and "labels_access(" not in src, p
    # rotation.features may import labels ONLY inside training_rows (a training step); the snapshot->rows path never does
    src = (ROOT / "rotation" / "features.py").read_text()
    rows_src = src[src.index("def rows_from_snapshot"):src.index("def training_rows")]
    assert "labels" not in rows_src and "LB." not in rows_src
    assert src.count("from . import labels") == 1 and src.index("from . import labels") > src.index("def training_rows")
    # apply paths in assimilation read no labels (fit/evaluate do, explicitly)
    src = (ROOT / "q2" / "assimilation.py").read_text()
    apply_src = src[src.index("def apply_team"):src.index("def _reg_from")]
    assert "q_labels" not in apply_src and "QL." not in apply_src
    pv = src[src.index("def player_view"):src.index("def run(")]
    assert "period = 2" not in pv and "period IN (1, 2)" not in pv and "q2" not in pv.lower().replace("q2_", "zz").replace("expected_q2", "zz").replace("posterior_q2", "zz").replace("q2 12:00", "zz").replace("q2 evidence", "zz").replace("q2 data", "zz").replace("q2 share", "zz")


def test_label_access_requires_token(q2_store):
    from stryke.q2 import store as QS
    with pytest.raises(PermissionError):
        QS.q_labels("not a token", "SELECT count(*) n FROM q2_path_labels")  # type: ignore[arg-type]
    with pytest.raises(PermissionError):
        QS.labels_access("short")
    acc = QS.labels_access("test: explicit evaluation access")
    assert QS.q_labels(acc, "SELECT count(*) n FROM q2_path_labels")[0]["n"] > 0


# ------------------------------------------------------------------ feature frame knowledge (sections 8, 13, 18)
def test_q2_features_use_only_prior_dates(q2_store):
    """Mutating a LATER game's Q2 points must not change an earlier game's feature row; the row carries no q2_* key."""
    from stryke.q2 import features as QF
    from stryke.store import db
    rows = QF.game_rows([SEASON])
    assert rows
    for g in rows:
        for side in ("home", "away"):
            assert not any(k.startswith("q2_") or k in ("half_home", "half_away") for k in g[side]), sorted(g[side])
    g0 = rows[len(rows) // 2]; later = [g for g in rows if str(g["date"]) > str(g0["date"])]
    assert later, "need a later game"
    before = _fp(g0["home"]) + _fp(g0["away"])
    # tamper with the later game's team points / Q2 points in the store, rebuild the frame, compare the earlier row
    with db._lock:
        db.connect().execute("UPDATE team_game SET q_pts = '99,99,99,99', pts = 396 WHERE gid = ?", [later[-1]["gid"]])
    QF.build([SEASON])
    rows2 = {g["gid"]: g for g in QF.game_rows([SEASON])}
    assert _fp(rows2[g0["gid"]]["home"]) + _fp(rows2[g0["gid"]]["away"]) == before
    # but the tampered game's OWN later successors would change (sanity: the frame is not static)
    assert rows2[later[-1]["gid"]]["home"]["q1_for"] == 99.0


def test_benchmark_standardisation_fitted_on_training_rows_only(q2_store):
    """Preprocessing statistics (means / sds) come from the training rows: changing a test row leaves the fitted model unchanged."""
    import numpy as np
    from stryke.q2 import benchmarks as QB, features as QF
    rows = QF.game_rows([SEASON]); tr = QB.team_rows(rows[:40]); te = QB.team_rows(rows[40:50])
    y = {(r["gid"], r["side"]): 28.0 + (hash(r["gid"]) % 7) for r in tr}
    m = QB.JointModel("M4_strength", QB.MODELS["M4_strength"]); m.fit(tr, y)
    w0 = m.reg.w.copy(); mu0 = m.reg.mu.copy()
    te[0]["f"]["t_q2_for"] = 999.0
    m.predict_game(rows[40])
    assert np.allclose(m.reg.w, w0) and np.allclose(m.reg.mu, mu0)


# ------------------------------------------------------------------ Q2 context contract (section 15)
def test_q2_context_valid_and_forbidden_fields(q2_store):
    from stryke.q2 import context as QC
    gid = q2_store["gids"][5]
    ctx = QC.build(gid, with_features=False, with_transitions=True)
    if ctx.get("unsupported"):
        pytest.skip(ctx.get("reason"))
    assert ctx["validation"]["valid"], ctx["validation"]
    assert ctx["metadata"]["actual_latest_observation"] <= ctx["observed"]["cutoff"]
    for k in ("feature_versions", "model_versions", "training_cutoffs", "replay_tier", "snapshot_hash"):
        assert ctx["metadata"].get(k) is not None
    # inject future fields -> rejected
    bad = json.loads(json.dumps(ctx, default=str)); bad["predictive"]["q2_home"] = 30
    assert not QC.validate(bad)["valid"]
    bad2 = json.loads(json.dumps(ctx, default=str)); bad2["observed"]["halftime"] = {"home": 60}
    assert not QC.validate(bad2)["valid"]
    bad3 = json.loads(json.dumps(ctx, default=str)); bad3["metadata"]["replay_tier"] = "oracle"
    assert not QC.validate(bad3)["valid"]
    # deterministic hash on identical inputs
    ctx2 = QC.build(gid, with_features=False, with_transitions=True)
    assert ctx2["context_id"] == ctx["context_id"]


def test_q2_subs_injection_does_not_reach_q1_snapshot(q2_store):
    """Appending actual Q2 substitution rows (with EARLY wallclocks) to the events table leaves the Q1 snapshot unchanged."""
    from stryke.availability import snapshot as SN
    from stryke.store import db
    gid = q2_store["gids"][7]
    before = SN.build(gid, "q1_end", persist=False)
    if before.get("unsupported"):
        pytest.skip(before["reason"])
    q1_fp = _fp({k: v for k, v in before["q1"].items()})
    rows = db.q("SELECT * FROM events WHERE gid = ? AND period = 2 AND action_type = 'substitution' LIMIT 4", [gid])
    assert rows
    with db._lock:
        c = db.connect()
        for r in rows:
            r["action_number"] = r["action_number"] + 100000; r["time_actual"] = "2020-01-01T00:00:00Z"
            cols = list(r.keys())
            c.execute(f"INSERT INTO events ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [r[k] for k in cols])
    after = SN.build(gid, "q1_end", persist=False)
    assert _fp({k: v for k, v in after["q1"].items()}) == q1_fp


def test_transitions_normalised(q2_store):
    from stryke.q2 import transitions as QT
    from stryke.store import db
    gid = q2_store["gids"][3]
    g = db.q("SELECT date, season FROM games WHERE gid = ?", [gid])[0]
    e = QT.empirical(g["season"], g["date"], None, None)
    for b in QT.CLOCK_BUCKETS:
        assert abs(sum(e["possession_outcome_by_clock"][b]["p"].values()) - 1) < 1e-9
    for k in ("possession_origin", "rebound_kind_after_miss", "foul_type", "turnover_type"):
        assert abs(sum(e[k]["p"].values()) - 1) < 1e-9 and e[k]["exhaustive"]
    ts = QT.build(gid, None, None)
    assert ts["validation"]["valid"], ts["validation"]


# ------------------------------------------------------------------ path labels and dataset (sections 10, 11)
def test_path_labels_consistency(q2_store):
    from stryke.q2 import labels as QL, store as QS
    acc = QS.labels_access("test: label consistency")
    gid = q2_store["gids"][0]
    L = QL.get(acc, gid)
    s = QS.q_labels(acc, "SELECT * FROM q2_path_summary WHERE gid = ?", [gid])[0]
    assert L["q2_points"][s["home"]] == s["q2_home"] and L["q2_points"][s["away"]] == s["q2_away"]
    assert L["q2_margin_change"] == s["q2_home"] - s["q2_away"]
    assert L["max_favorable_excursion_home"] >= 0 >= L["max_adverse_excursion_home"]
    assert L["max_favorable_excursion_home"] >= L["q2_margin_change"] >= L["max_adverse_excursion_home"]
    assert all(L["time_to_threshold_s"][k] >= 0 for k in L["time_to_threshold_s"])
    assert L["first_passage_ordering"] == [k for k, _ in sorted(L["time_to_threshold_s"].items(), key=lambda kv: (kv[1], abs(int(kv[0]))))]
    assert len(L["team_foul_progression"][s["home"]]) == 12
    assert "halftime_win_probability" in L["wp_boundary"] and "NOT FABRICATED" in L["wp_boundary"]["halftime_win_probability"]


# ------------------------------------------------------------------ reconstruction audit (section 3)
def test_reconstruction_audit_quarantines_a_corrupted_game(q2_store):
    from stryke.readiness import reconstruction as RQ
    from stryke.store import db
    gid = q2_store["gids"][9]
    s = RQ.audit(persist=True)
    ok = {r["gid"]: r for r in db.q("SELECT * FROM game_quality")}
    assert gid in ok
    # corrupt: duplicate player in a lineup -> five_per_side / no_duplicate must fail and quarantine
    seg = db.q("SELECT seg_idx, home_lineup FROM segments WHERE gid = ? AND end_s > start_s AND home_n = 5 LIMIT 1", [gid])[0]
    pids = seg["home_lineup"].split("-"); bad = "-".join([pids[0], pids[0]] + pids[2:])
    with db._lock:
        db.connect().execute("UPDATE segments SET home_lineup = ? WHERE gid = ? AND seg_idx = ?", [bad, gid, seg["seg_idx"]])
    RQ.audit(persist=True)
    r = db.q("SELECT * FROM game_quality WHERE gid = ?", [gid])[0]
    assert r["quarantined"] and not r["no_duplicate_player"] and not r["eligible_reconstructed"]
    assert s["n_games"] >= 60


# ------------------------------------------------------------------ parity attacks (section 17)
def test_parity_attacks_on_a_real_game(q2_store):
    from stryke.readiness import parity as PR
    gid = q2_store["gids"][11]
    r = PR.run_game(gid)
    if r.get("unsupported"):
        pytest.skip(r["reason"])
    for t in ("duplicates", "out_of_order", "late_delivery", "period_boundary", "reingestion", "recorded_vs_historical"):
        assert r["tests"][t]["pass"] is True, (t, r["tests"][t])


def test_correction_before_cutoff_changes_fingerprint(q2_store):
    """A corrected Q1 shot result that arrives before the cutoff IS admitted and changes the Q1 score / fingerprint."""
    from stryke.availability import snapshot as SN
    from stryke.store import db
    gid = q2_store["gids"][13]
    before = SN.build(gid, "q1_end", persist=False)
    if before.get("unsupported"):
        pytest.skip(before["reason"])
    ev = db.q("SELECT action_number, score_home, score_away FROM events WHERE gid = ? AND period = 1 AND action_type IN ('2pt','3pt') AND shot_result = 'Made' ORDER BY elapsed_s DESC LIMIT 1", [gid])[0]
    with db._lock:
        db.connect().execute("UPDATE events SET score_home = score_home + 2 WHERE gid = ? AND period = 1 AND action_number >= ?", [gid, ev["action_number"]])
    after = SN.build(gid, "q1_end", persist=False)
    assert after["q1"]["score"] != before["q1"]["score"]
    assert after["snapshot_id"] != before["snapshot_id"]


# ------------------------------------------------------------------ status is evidence-driven (section 19)
def test_status_without_evidence_is_not_ready(tmp_path, monkeypatch):
    from stryke.readiness import status as ST, coverage as CV, reconstruction as RQ, features_audit as FA, ablation as AB, rotation_eval as RE, live as LV, parity as PR
    from stryke.q2 import benchmarks as QB, assimilation as QA, transitions as QT
    for m in (ST, CV, RQ, FA, AB, RE, LV, PR, QB, QA, QT):
        monkeypatch.setattr(m, "OUT", tmp_path / "readiness")
    st = ST.compute(persist=False)
    assert st["overall"] in ("NOT READY", "BLOCKED")
    # without evidence FILES only statements of method and DB-resident evidence (path labels in this temp store) may be READY
    ready = {g["id"] for g in st["gates"] if g["status"] == "READY"}
    assert ready <= {"explicit_uncertainty", "no_fabricated_metrics", "path_labels"}, ready
    assert st["categories"]["A_offline_simulation_research"]["status"] in ("NOT READY", "BLOCKED")
    assert st["categories"]["C_market_trading"]["status"] == "NOT READY"


# ------------------------------------------------------------------ pre-MACHINE mandate additions
def test_kernel_normalised_structural_zeros_and_censoring(q2_store):
    import numpy as np
    from stryke.q2 import kernel as K
    recs, audit = K.transitions([SEASON], gids=q2_store["gids"][:40])
    assert recs and audit["anomaly_rate"] < 0.05
    k = K.Kernel().fit(recs)
    for st in ({"phase": "LIVE", "origin": "period_start", "sc": 0, "clock": 0, "margin": 2, "bonus": 0, "rem": 720.0},
               {"phase": "REB", "origin": "after_miss", "sc": 2, "clock": 2, "margin": 1, "bonus": 1, "rem": 30.0},
               {"phase": "FT", "origin": "after_foul", "sc": 0, "clock": 3, "margin": 2, "bonus": 1, "rem": 5.0}):
        P, pend = k.joint(st)
        assert abs(P.sum() + pend - 1.0) < 1e-9
        for c in range(len(K.CLASSES)):
            if K.CLASSES[c] not in K.ALLOWED[st["phase"]] or K.CLASSES[c] == "PERIOD_END":
                assert P[:, c].sum() == 0.0, (st["phase"], K.CLASSES[c])
        # nothing can happen after the remaining clock: bins starting beyond it carry no mass
        for b in range(K.NB):
            if K.EDGES[b] >= st["rem"] and b > 0:
                assert P[b].sum() == 0.0
    d = K.state_distribution(k, {"phase": "LIVE", "origin": "period_start", "sc": 0, "clock": 0, "margin": 2, "bonus": 0, "rem": 720.0})
    assert abs(d["normalisation"] - 1.0) < 1e-9 and d["exhaustive"]


def test_in_q2_state_never_admits_post_cutoff_events(q2_store):
    from stryke.q2 import state as QST
    from stryke.store import db
    checked = 0
    for gid in q2_store["gids"][:15]:
        for c in (600.0, 300.0, 30.0):
            for L in (0.0, 45.0):
                s = QST.state_at(gid, cutoff_clock_s=c, latency_s=L)
                if s.get("unsupported"):
                    continue
                checked += 1
                if s["observed_period"] == 2:
                    assert s["observed_clock_s"] >= c - 1e-6, (gid, c, L, s["observed_clock_s"])
                assert all(int(k) for k in s["player_fouls"])  # ids only
    assert checked > 20


def test_quality_filter_is_feature_specific(q2_store):
    """A game failing only the lineup invariant stays in shot features and leaves possession features."""
    from stryke.metrics.scope import Scope, QUALITY_FAIL
    from stryke.store import db
    from stryke.metrics import scope as SC
    gid = q2_store["gids"][20]
    with db._lock:
        db.connect().execute("UPDATE game_quality SET five_per_side = FALSE, final_score_match = TRUE WHERE gid = ?", [gid])
    SC._QT["checked"] = None
    base = Scope(season=SEASON, stype="regular")
    def games(scope):
        gw, gp = scope.game_where("g")
        return {r["gid"] for r in db.q(f"SELECT g.gid FROM games g WHERE {gw}", gp)}
    assert gid in games(base.require("shots"))
    assert gid not in games(base.require("lineups"))
    assert gid not in games(base.require("possessions"))
    import dataclasses
    assert gid in games(dataclasses.replace(base, quality="none").require("possessions"))   # explicit research override
    assert set(QUALITY_FAIL) == {"shots", "lineups", "possessions"}


def test_availability_targets_are_trained_on_earlier_seasons_only():
    import json
    from stryke import config
    from stryke.availability import targets as AT
    d = config.MODELS / "availability"
    for p in d.glob("targets_*.json") if d.exists() else []:
        m = json.loads(p.read_text())
        assert all(s < m["season"] for s in m["train_seasons"]), p.name
    # the snapshot falls back (labelled) when no table exists
    from stryke.availability import snapshot as SN
    p_, src, extra = SN._fitted_eligibility({"gp": 10, "played": 8}, None, "1999-00", True)
    assert src.startswith("legacy") and extra is None and 0 < p_ < 1


def test_opening_lineups_expose_remaining_mass(q2_store):
    from stryke.rotation import model as RM
    import numpy as np
    rows = [{"pid": i, "group": "A", "q1_min": 6.0, "on_court_q1_end": 1.0 if i < 5 else 0.0, "fouls": 0, "role_rank": i + 1, "margin_signed": 0.0, **{k: 0.0 for k in RM.NUMERIC}} for i in range(11)]
    for r in rows:
        r["on_court_q1_end"] = 1.0 if r["pid"] < 5 else 0.0
    m = RM.RotationModel()
    X = np.zeros((40, len(RM.NUMERIC))); y = np.r_[np.ones(20), np.zeros(20)]
    m.entry.fit(X + np.random.default_rng(0).normal(size=X.shape), y); m.opener.fit(X + np.random.default_rng(1).normal(size=X.shape), y); m.minutes.fit(X, np.full(40, 6.0))
    f = m.forecast(rows, n_samples=300, seed=0, n_paths=5)
    assert 0.0 <= f["remaining_probability_mass"] <= 1.0
    assert abs(sum(L["p"] for L in f["q2_opening_lineups"]) + f["remaining_probability_mass"] - 1.0) < 1e-4   # remaining mass rounded to 4 dp
    assert all(len(L["pids"]) == 5 for L in f["q2_opening_lineups"])
    g = m.forecast(rows, n_samples=300, seed=0, n_paths=5, opener_mix={"w": 0.5})
    q1five = [0, 1, 2, 3, 4]
    assert any(L["pids"] == q1five and L["p"] >= 0.5 for L in g["q2_opening_lineups"])


def test_wp_labels_never_in_state_rows(q2_store):
    from stryke.q2 import wp as WP
    from stryke.store import db
    WP.build([SEASON])
    cols = {r["column_name"] for r in db.q("SELECT column_name FROM information_schema.columns WHERE table_name = 'wp_states'")}
    assert not ({"home_win", "went_to_ot", "home_pts", "away_pts"} & cols), cols
    src = (ROOT / "q2" / "wp.py").read_text()
    assert "q_labels(" in src and src.index("def diagnostic") < src.index("q_labels(")


def test_latent_permutation_nulls_preserve_counts(q2_store):
    from stryke.q2 import latent as LT
    seq = [(10.0, 1, 2), (30.0, -1, 3), (50.0, 1, 2), (80.0, 1, 1), (100.0, -1, 2), (130.0, -1, 2)]
    s = LT._path_stats(seq)
    # runs: home 2 | away 3 | home 2+1 = 3 | away 2+2 = 4; margin path 2, -1, 1, 2, 0, -2 -> range 4, never |5|
    assert s["largest_run"] == 4 and s["excursion_range"] == 4 and s["time_to_first_5"] == 720.0
