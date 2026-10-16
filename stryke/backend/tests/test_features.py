"""Feature engine: synthetic statistical checks, registry integrity, frames on real games, leakage of as-of features,
MACHINE v2 contract normalization. Real-game tests use the sibling raw archive and are skipped without it."""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pytest

from stryke.features import registry as R
from stryke.features import stats as S

SEASON, STYPE = "2025-26", "regular"


# ------------------------------------------------------------------ registry
def test_registry_has_24_mandatory_features_and_impls_exist():
    import importlib
    ids = [f["id"] for f in R.FEATURES if f["family"] in "ABCD"]
    assert len(ids) == 24 and len(set(ids)) == 24
    for f in R.FEATURES:
        mod, fn = f["impl"].rsplit(".", 1)
        assert hasattr(importlib.import_module(mod), fn), f["impl"]
        for k in ("definition", "equation", "numerator", "denominator", "unit", "provenance", "limitations"):
            assert f.get(k), (f["id"], k)
        assert f["provenance"] in ("observed", "reconstructed", "inferred", "unavailable")


# ------------------------------------------------------------------ synthetic statistics
def test_entropy_bounds():
    assert abs(S.entropy_norm([1, 1, 1, 1, 1]) - 1.0) < 1e-9
    assert abs(S.entropy_norm([10, 0, 0, 0, 0])) < 1e-9
    assert S.entropy_norm([]) is None


def test_zero_exposure_rate_is_not_infinite():
    r = S.gamma_poisson(0, 0.0, 0.5, 10)
    assert r["raw"] is None and r["posterior"] == 0.5 and r["weight"] == 0.0
    assert S.decayed_exposure([], 100.0, 60.0) == 0.0


def test_decay_exposure_closed_form():
    # constant eligibility over [0, T]: ∫ 2^{-(T-u)/h} du = h/ln2 (1 - 2^{-T/h})
    T, h = 480.0, 240.0
    expected = h / S.LN2 * (1 - 2 ** (-T / h))
    assert abs(S.decayed_exposure([(0, T)], T, h) - expected) < 1e-6
    assert abs(S.decayed_exposure([(0, T)], T, 0) - T) < 1e-9
    # a gap (stoppage) adds no exposure
    assert S.decayed_exposure([(0, 100), (200, 300)], 300, 0) == 200


def test_dirichlet_sums_to_one_and_jsd_bounds():
    d = S.dirichlet({"a": 3, "b": 1}, 0.5, ["a", "b", "c"])
    assert abs(sum(d.values()) - 1) < 1e-12 and d["c"] > 0
    assert S.jsd(d, d) < 1e-12
    assert abs(S.jsd({"a": 1}, {"b": 1}) - S.LN2) < 1e-9


def test_small_samples_get_wide_intervals_and_shrink():
    small = S.gamma_poisson(2, 2.0, 0.5, 20); big = S.gamma_poisson(200, 200.0, 0.5, 20)
    assert (small["hi"] - small["lo"]) > (big["hi"] - big["lo"])
    assert abs(small["posterior"] - 0.5) < abs(small["raw"] - 0.5)      # shrunk toward the prior
    assert big["weight"] > 0.9


def test_bocpd_detects_a_break_and_stays_quiet_when_stable():
    cnt = np.array([1, 0, 1, 1, 0, 1, 0, 4, 5, 3, 4, 5, 4]); ex = np.ones(13)
    r = S.bocpd_poisson(cnt, ex, hazard=1 / 10)
    assert max(r["p_recent_change"][8:11]) > 0.6 and r["map_run_length"][8] < r["map_run_length"][7]
    stable = S.bocpd_poisson(np.array([1, 0, 1, 1, 0, 1, 0, 1, 1, 0, 1, 1, 0]), ex, hazard=1 / 10)
    assert max(stable["p_recent_change"][4:]) < 0.35


def test_binary_segmentation_finds_a_share_shift():
    cps = S.binary_segmentation_binomial(np.array([3, 4, 3, 4, 3, 8, 9, 8, 9, 8], float), np.array([20.0] * 10))
    assert len(cps) == 1 and cps[0]["index"] == 5
    assert S.binary_segmentation_binomial(np.array([4, 4, 4, 4, 4, 4, 4, 4], float), np.array([20.0] * 8)) == []


def test_pspline_recovers_slope_sign():
    x = np.linspace(0.1, 0.4, 60); y = 1.2 - 0.6 * x
    c, k = S.pspline_fit(x, y, n_knots=6, lam=1.0)
    d = S.pspline_eval(c, k, np.array([0.2, 0.3]), deriv=True)
    assert np.all(d < -0.3) and np.all(d > -0.9)


def test_benjamini_hochberg():
    assert S.benjamini_hochberg([0.001, 0.02, 0.4, 0.9], q=0.1) == [True, True, False, False]
    assert S.benjamini_hochberg([], q=0.1) == []


# ------------------------------------------------------------------ real games (temp store)
@pytest.fixture(scope="module")
def feat_store():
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
    pid = db.q('SELECT pid FROM player_game GROUP BY 1 ORDER BY sum("min") DESC LIMIT 1')[0]["pid"]
    return {"pid": int(pid), "gids": gids[:60]}


def test_frames_and_core_features_on_real_games(feat_store):
    from stryke.metrics.scope import Scope
    from stryke.features import frames as F, usage as U, possession as PO, lineups as LU
    sc = Scope(season=SEASON, stype=STYPE); pid = feat_store["pid"]
    poss = F.possession_frame(sc, pid, "off"); shots = F.shot_frame(sc, pid)
    assert poss and shots
    assert all(r["origin"] in F.ORIGINS for r in poss)
    assert sum(1 for r in poss if r["stint_age_s"] is None) / len(poss) < 0.05
    css = U.css(sc, pid, None, poss)
    assert 0 < css["raw"] < 1 and css["shrink_lo"] <= css["shrunk"] <= css["shrink_hi"]
    oei = U.oei(sc, pid, poss)
    assert oei["distribution_sums_to_one"]
    # OREB continuations are not possessions: team_poss equals the number of possession rows, not rows + continuations
    assert oei["exposure"]["team_poss"] == len(poss) and oei["counts"]["oreb_continuations"] >= 0
    orr = PO.orrp(sc, pid=pid)
    assert orr["dead_ball_or_unrecorded"] >= 0 and orr["oreb_live"] <= orr["live_rebounds"] and orr["reboundable_misses"] > 0
    ore = LU.ore(sc, pid)
    for L in ore["lineups"]:
        if L["entropy_fga"] is not None:
            assert 0 <= L["entropy_fga"] <= 1 + 1e-9
    fg = PO.fgi(sc, pid, poss)
    assert fg["trips"] <= fg["team_trips_while_on"]


def test_as_of_features_ignore_future_games(feat_store):
    """Future-game mutation: altering a later game's shots must not change features at an earlier cutoff."""
    from stryke.metrics.scope import Scope
    from stryke.store import db
    from stryke.features import frames as F, usage as U, shots as SH
    pid = feat_store["pid"]
    dates = db.q("SELECT DISTINCT date FROM games ORDER BY date")
    cut = dt.datetime.combine(dates[len(dates) // 2]["date"], dt.time(0, 0), tzinfo=dt.timezone.utc)
    sc = Scope(season=SEASON, stype=STYPE, as_of=cut)
    before = json.dumps([U.css(sc, pid, None, F.possession_frame(sc, pid, "off")), SH.sdd(sc, pid, F.shot_frame(sc, pid))], sort_keys=True, default=str)
    later = db.q("SELECT gid FROM games WHERE date >= ? ORDER BY date DESC LIMIT 1", [dates[-1]["date"]])[0]["gid"]
    db.connect().execute("UPDATE shots SET made = NOT made, pts = CASE WHEN NOT made THEN 3 ELSE 0 END, zone = 'ra' WHERE gid = ?", [later])
    db.connect().execute("UPDATE possessions SET pts = pts + 5 WHERE gid = ?", [later])
    after = json.dumps([U.css(sc, pid, None, F.possession_frame(sc, pid, "off")), SH.sdd(sc, pid, F.shot_frame(sc, pid))], sort_keys=True, default=str)
    assert before == after


def test_machine_contract_distributions_normalized(feat_store):
    from stryke.metrics.scope import Scope
    from stryke.features import contract as C
    sc = Scope(season=SEASON, stype=STYPE); pid = feat_store["pid"]
    u = C.player_usage_distribution(pid, sc)
    assert abs(sum(u["terminal_event_distribution"].values()) - 1) < 1e-9
    assert u["schema"] == C.CONTRACT_VERSION and u["actual_availability_cutoff"] and u["replay_integrity"]["certified_zero_leakage"] is False
    s = C.player_shot_distribution(pid, sc)
    assert abs(sum(s["zone_distribution"].values()) - 1) < 1e-9
    # unknown player -> documented fallback, never fabricated values
    z = C.player_features_asof(999999999, sc)
    assert z["quality"] == "insufficient" and z["fallbacks"]


def test_feature_store_round_trip(feat_store):
    from stryke.metrics.scope import Scope
    from stryke.features import store as ST
    sc = Scope(season=SEASON, stype=STYPE)
    ST.record("css", "player", 1, sc, {"period": 1}, {"numerator": 3, "denominator": 10, "estimate": 0.3, "raw": 0.3, "eff_n": 10, "quality": "low"})
    ST.record("css", "player", 1, sc, {"period": 1}, {"numerator": 4, "denominator": 10, "estimate": 0.4, "raw": 0.4, "eff_n": 10, "quality": "low"})
    rows = ST.query("css", 1)
    assert len(rows) == 1 and rows[0]["estimate"] == 0.4 and rows[0]["fingerprint"]
