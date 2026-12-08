"""Fork A tests: NCAAB usage + shots features on the derived store (skipped when the store is not built)."""
import datetime as dt

import pytest

from ncaab.stryke.features import derive

pytestmark = pytest.mark.skipif(not derive.derived_path().exists(), reason="derived store not built")


@pytest.fixture(scope="module")
def env():
    from ncaab.stryke.features import db, frames as F, shots as SH, usage as U
    from ncaab.stryke.features.scope import Scope
    top = db.q("SELECT pid, count(DISTINCT gid) g, sum(fga) f FROM player_game GROUP BY 1 HAVING sum(fga) > 40 ORDER BY g DESC, f DESC LIMIT 1")[0]
    sc = Scope(season="2026-27")
    pid = int(top["pid"])
    return {"db": db, "F": F, "SH": SH, "U": U, "sc": sc, "pid": pid, "poss": F.possession_frame(sc, pid, "off"), "shots": F.shot_frame(sc, pid)}


def test_css_shrinkage_bounds_and_determinism(env):
    U, sc, pid, poss = env["U"], env["sc"], env["pid"], env["poss"]
    a = U.css(sc, pid, None, poss); b = U.css(sc, pid, None, poss)
    assert a == b
    assert 0 <= a["weight"] <= 1
    lo, hi = sorted([a["raw"], a["prior"]])
    assert lo - 1e-9 <= a["shrunk"] <= hi + 1e-9           # posterior mean sits between data and prior
    assert a["shrink_lo"] <= a["shrunk"] <= a["shrink_hi"]


def test_oei_distribution_sums_to_one_and_priors_from_scope(env):
    U, sc, pid, poss = env["U"], env["sc"], env["pid"], env["poss"]
    o = U.oei(sc, pid, poss)
    assert o["distribution_sums_to_one"]
    pri = U.league_oei_priors(sc)
    assert set(pri) == set(U.EVENT_CLASSES) and all(p[0] > 0 and p[1] > 0 for p in pri.values())


def test_ure_adjusted_is_marked_unsupported(env):
    r = env["U"].ure(env["sc"], env["pid"], env["poss"])
    assert r["adjusted_unsupported"] and all(t["adjusted_delta_pp"] is None for t in r["teammates"])


def test_xsv_deterministic_and_unlocated_reported(env):
    SH, sc, pid, shots = env["SH"], env["sc"], env["pid"], env["shots"]
    b = SH.bundle_for(sc)
    x1 = SH.xsv(sc, pid, shots, b); x2 = SH.xsv(sc, pid, shots, b)
    assert x1["xpts_per_fga_quality"] == x2["xpts_per_fga_quality"]
    assert x1["n"] + x1["n_unlocated"] == len(shots)
    assert 0.3 < x1["xpts_per_fga_quality"] < 1.6
    c1 = SH.csmr(sc, pid, shots, b, x1); c2 = SH.csmr(sc, pid, shots, b, x2)
    assert (c1["boot_lo"], c1["boot_hi"]) == (c2["boot_lo"], c2["boot_hi"])    # seeded game-clustered bootstrap


def test_pit_asof_excludes_later_games(env):
    SH, F, sc, pid, db = env["SH"], env["F"], env["sc"], env["pid"], env["db"]
    from ncaab.stryke.features.scope import Scope
    full = SH.bundle_for(sc)
    games = db.q("SELECT date, count(*) n FROM games GROUP BY 1 ORDER BY 1")
    cut_day = games[len(games) // 2]["date"]
    cut = dt.datetime.combine(cut_day, dt.time(0, 0), tzinfo=dt.timezone.utc)
    sc2 = Scope(season="2026-27", as_of=cut)
    early = SH.bundle_for(sc2)
    assert early["meta"]["n_eligible"] < full["meta"]["n_eligible"]
    assert early["meta"]["train_through"] < str(cut_day) or early["meta"]["train_through"] <= str(cut_day)
    pf = F.possession_frame(sc2, pid, "off")
    assert all(r["date"] < str(cut_day) for r in pf)
    assert all(s["date"] < str(cut_day) for s in F.shot_frame(sc2, pid))


def test_unsupported_paths(env):
    U, SH, sc = env["U"], env["SH"], env["sc"]
    assert U.rsi(sc, 1, [], [])["unsupported"]
    assert SH.sdd_drift(sc, 1, [])["unsupported"]
    assert SH.xsv(sc, 1, [], SH.bundle_for(sc))["unsupported"]
    assert SH.sgp(sc, 1, [])["unsupported"]


def test_filter_context(env):
    U, poss = env["U"], env["poss"]
    h = U._filter(poss, {"is_home": "true"})
    assert all(r["is_home"] for r in h) and len(h) < len(poss)
    assert len(U._filter(poss, {"period": "1"})) == sum(1 for r in poss if r["period"] == 1)
