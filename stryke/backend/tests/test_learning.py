"""Lifecycle integration tests on a temp store with real games from the sibling archive (deterministic fixtures):
first bundle -> champion; new games arrive -> challenger; inferior challenger rejected; rollback; restart persistence;
Machine pinning; no future information in forward scoring."""
from __future__ import annotations

import json

import numpy as np
import pytest

from stryke import config
from stryke.ingest import raw
from stryke.metrics.scope import Scope
from stryke.reconstruct import game as recon
from stryke.store import db

SEASON, STYPE = "2025-26", "regular"


def _ingest(gids):
    res = []
    for gid in gids:
        box, acts, prov = raw.load_game(gid, fetch=False)
        r = recon.build(gid, acts, box)
        r["provenance"] = prov
        res.append(r)
    db.upsert_results(res)


@pytest.fixture(scope="module")
def lifecycle_store():
    all_gids = sorted(g for g in raw.local_gids(SEASON) if g.startswith("00225"))
    if len(all_gids) < 60:
        pytest.skip("sibling raw archive not present")
    first, later = all_gids[:36], all_gids[36:56]
    _ingest(first)
    return {"first": first, "later": later}


def test_first_fit_becomes_champion_and_is_immutable(lifecycle_store):
    from stryke.learning import registry
    from stryke.models import service
    sc = Scope(season=SEASON, stype=STYPE)
    meta = service.fit(sc)
    bid = meta["bundle_id"]
    assert registry.published_for(service.key_of(sc)) == bid
    d = registry.bundle_dir(bid)
    assert d is not None and (d / "possession.json").exists() and json.loads((d / "meta.json").read_text())["immutable"]
    assert meta["train_through"] >= meta["calibration_train_through"]
    b = service.load(sc)
    assert b["meta"]["bundle_id"] == bid


def test_machine_pins_bundle_and_is_deterministic(lifecycle_store):
    from stryke.models import machine, service
    sc = Scope(season=SEASON, stype=STYPE)
    seg = db.q("SELECT home_lineup, away_lineup, gid FROM segments WHERE home_n = 5 AND away_n = 5 AND end_s - start_s > 60 LIMIT 1")[0]
    st = [{"id": "x", "off": [int(x) for x in seg["home_lineup"].split("-")], "def": [int(x) for x in seg["away_lineup"].split("-")], "period": 2, "clock_rem": 300, "score_diff": 3}]
    r1 = machine.infer(sc, st)
    r2 = machine.infer(sc, st, bundle_id=r1["bundle_id"])
    assert r1["bundle_id"] and r2["bundle_id"] == r1["bundle_id"] and r2["validation_status"] in ("validated", "pinned")
    a, b = r1["results"][0], r2["results"][0]
    assert abs(sum(p["p_use"] for p in a["players"]) - 1) < 1e-9
    assert all(abs(sum(z["p_zone"] for z in p["zones"].values()) - 1) < 1e-9 for p in a["players"])
    assert abs(sum(a["outcome"].values()) - 1) < 1e-9
    assert json.dumps({k: v for k, v in a.items() if k != "id"}, sort_keys=True, default=str) == json.dumps({k: v for k, v in b.items() if k != "id"}, sort_keys=True, default=str)


def test_cycle_trains_challenger_and_decides_with_evidence(lifecycle_store):
    """New games arrive -> monitoring rows, drift, challenger trained, forward comparison; promotion needs >= 20 forward games."""
    from stryke.learning import registry, supervisor
    from stryke.models import service
    sc = Scope(season=SEASON, stype=STYPE)
    champ = registry.published_for(service.key_of(sc))
    _ingest(lifecycle_store["later"])          # 20 new final games (simulates data arrival; the supervisor's own ingest finds nothing new)
    rec = supervisor.run_cycle(sc, force_retrain=True, reason="test")
    assert rec["ok"], rec.get("error")
    assert rec["steps"]["challenger"]["bundle_id"]
    fwd = rec["steps"]["forward"]
    assert fwd and fwd["games"] >= 20 and "make" in fwd and "ci95" in fwd["make"]
    # forward games are strictly after the champion's cutoff -> no future information in the champion's score
    champ_meta = json.loads((registry.bundle_dir(champ) / "meta.json").read_text())
    assert fwd["since"] == champ_meta["train_through"]
    decision = rec["steps"]["promotion"]
    assert decision["reason"].startswith(("promoted", "rejected", "inconclusive"))
    evs = [e for e in registry.history(service.key_of(sc)) if e["event"] in ("promoted", "rejected")]
    assert evs and evs[-1]["bundle_id"] == rec["steps"]["challenger"]["bundle_id"]
    st = supervisor.state()
    assert st["runs"] and st["runs"][-1]["key"] == service.key_of(sc)


def test_inferior_challenger_is_rejected(lifecycle_store):
    """A challenger with a destroyed make model must not be promoted."""
    from stryke.learning import registry, supervisor
    from stryke.models import service
    sc = Scope(season=SEASON, stype=STYPE)
    key = service.key_of(sc)
    champ = service.load(sc)
    bad_meta = service.fit(sc, hp={"make": {"lam_surface": 1e6, "lam_ctx": 1e6}}, publish=False)
    bad = service.load(sc, bundle_id=bad_meta["bundle_id"])
    bad["make"].offsets = {k: v + 3.0 for k, v in bad["make"].offsets.items()}   # corrupt: everyone shoots 95%
    fwd = supervisor.forward_compare(sc, champ, bad, champ["meta"]["calibration_train_through"])
    ok, why = supervisor.decide_promotion(fwd, bad_meta, champ["meta"])
    assert not ok and why.startswith(("rejected", "inconclusive"))
    assert fwd["make"]["mean_diff"] > 0
    registry.reject(key, bad_meta["bundle_id"], why)
    assert registry.published_for(key) == champ["meta"]["bundle_id"]


def test_rollback_and_restart_persistence(lifecycle_store):
    from stryke.learning import registry, supervisor
    from stryke.models import service
    sc = Scope(season=SEASON, stype=STYPE)
    key = service.key_of(sc)
    bundles = registry.list_bundles(key)
    assert len(bundles) >= 2
    cur = registry.published_for(key)
    other = next(b["bundle_id"] for b in bundles if b["bundle_id"] != cur)
    registry.publish(key, other, reason="test promote", actor="test")
    assert registry.published_for(key) == other
    ev = registry.rollback(key, reason="test rollback", actor="test")
    assert ev and registry.published_for(key) == cur
    # restart persistence: state and registry are files; a fresh read sees them
    st = json.loads(supervisor.STATE_FILE.read_text())
    assert st["runs"]
    assert json.loads((config.MODELS / "published.json").read_text())[key] == cur
    hist = registry.history(key)
    assert hist[-1]["event"] == "rolled_back"


def test_rotation_constraints_and_evaluation(lifecycle_store):
    from stryke.learning import rotation
    sc = Scope(season=SEASON, stype=STYPE)
    g = db.q("SELECT gid, home FROM games ORDER BY date DESC LIMIT 1")[0]
    jf = rotation.joint_starting_five(sc, g["home"])
    if jf["fives"]:
        top = jf["fives"][0]
        assert len(set(top["pids"])) == 5 and abs(sum(f["p"] for f in jf["fives"]) - 1) < 0.5   # top-8 shown of all fives
        assert all(0 <= v <= 1 for v in jf["marginals"].values())
        md = rotation.minutes_distribution(sc, g["home"], jf["projection"])
        assert abs(md["sum"] - 240) < 1e-6
        assert all(0 <= p["exp_min"] <= 42 for p in md["players"])
    ev = rotation.evaluate_game(sc, g["gid"])
    assert ev and all(t["starters_matched"] <= 5 for t in ev["teams"].values())
