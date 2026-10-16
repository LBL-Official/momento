"""Adversarial leakage and parity tests for availability snapshots and rotation forecasts (temp store, 60 real games).
Tests A–J of the mandate: Q2-only participants, future minutes, unknown bench eligibility, future injury, period-filtered
box, final live box impersonation, future roster changes, prior-season knowledge, oracle isolation, recorded replay."""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

import pytest

SEASON, STYPE = "2025-26", "regular"
ROOT = Path(__file__).resolve().parents[1] / "stryke"


@pytest.fixture(scope="module")
def rot_store():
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
    return {"gids": gids[:60]}


def _snap(gid):
    from stryke.availability import snapshot as SN
    return SN.build(gid, "q1_end", persist=False)


def test_A_q2_only_participant_is_not_confirmed(rot_store):
    """A player whose first appearance is in Q2 must not be in group A (confirmed Q1 participant) at Q2 12:00."""
    from stryke.rotation import labels as LB
    from stryke.store import db
    found = False
    for gid in rot_store["gids"][:20]:
        snap = _snap(gid)
        if snap.get("unsupported"):
            continue
        facts = LB.q2_facts(gid)
        for team, groups in snap["players"].items():
            A = {m["pid"] for m in groups["A_confirmed_q1_participant"]}
            q1_appeared = set(snap["q1"]["appeared"][team])
            assert A == q1_appeared
            late = [int(p) for p, v in facts[team]["players"].items() if v["q2_entered"] and int(p) not in q1_appeared]
            for p in late:
                assert p not in A
                found = True
    assert found, "expected at least one Q2-only entrant across 20 games"


def test_B_future_minutes_only_in_labels(rot_store):
    """Realized Q2 minutes exist only in rotation_labels / q2_facts; snapshot and feature rows carry none."""
    from stryke.rotation import features as RF
    gid = rot_store["gids"][0]
    snap = _snap(gid)
    txt = json.dumps(snap, default=str)
    for bad in ("q2_minutes", "game_minutes", "q2_opener", "not_playing_reason"):
        assert bad not in txt
    rows = RF.rows_from_snapshot(snap)
    assert rows and all("y_enter" not in r and "y_q2_min" not in r for r in rows)


def test_C_unknown_bench_eligibility_is_probabilistic(rot_store):
    """Bench players without Q1 minutes and without a report are group C with 0 < prior < 1 — never marked unavailable."""
    # second game of the season: no prior games exist, so non-participants must be UNKNOWN (E), never unavailable (D)
    early = _snap(rot_store["gids"][1])
    assert all(not g["D_confirmed_unavailable"] for g in early["players"].values())
    gid = rot_store["gids"][45]
    snap = _snap(gid)
    c = [m for g in snap["players"].values() for m in g["C_plausible_unconfirmed"]]
    assert c, "a roster normally has unconfirmed bench players once prior games exist"
    assert all(0 < m["eligibility_prior"] < 1 for m in c)
    assert all(not g["D_confirmed_unavailable"] or all(m["report_status"] for m in g["D_confirmed_unavailable"]) for g in snap["players"].values())


def test_D_future_injury_does_not_reach_snapshot(rot_store):
    """Insert a (synthetic, labelled) injury-report observation published AFTER the cutoff: it must not appear in the
    snapshot's statuses; one published before the cutoff must."""
    from stryke.availability import injury_reports as IR, store as AS
    gid = rot_store["gids"][2]
    snap = _snap(gid)
    cutoff = dt.datetime.fromisoformat(snap["cutoff"])
    team = snap["home"]
    pid = snap["players"][team]["A_confirmed_q1_participant"][0]["pid"]
    AS.ensure()
    AS.insert_rows("player_availability_history", [
        {"gid": gid, "pid": pid, "team": team, "known_at": cutoff + dt.timedelta(minutes=30), "status": "out", "status_raw": "Out", "reason_raw": "TEST future", "prev_status": None, "source": "test", "obs_id": "t-future", "tier": "B"},
        {"gid": gid, "pid": pid + 1, "team": team, "known_at": cutoff - dt.timedelta(hours=3), "status": "out", "status_raw": "Out", "reason_raw": "TEST past", "prev_status": None, "source": "test", "obs_id": "t-past", "tier": "B"}])
    st = IR.status_as_of(gid, cutoff)
    assert pid not in st and st.get(pid + 1, {}).get("status") == "out"
    snap2 = _snap(gid)
    assert all(m["pid"] != pid for m in snap2["players"][team]["D_confirmed_unavailable"])


def test_E_F_final_box_fields_never_read(rot_store):
    """Static guard: availability snapshot / rotation feature code never reads player_game box status columns or the
    liveData box fields (status, notPlayingReason, played, minutes) — those are label-only (Tier D)."""
    for rel in ("availability/snapshot.py", "rotation/features.py", "rotation/model.py"):
        src = "\n".join(l for l in (ROOT / rel).read_text().splitlines() if not l.startswith("FORBIDDEN_SNAPSHOT_FIELDS"))
        for bad in ("notPlayingReason", "pg.status", "pg.dnp", "min_box", "box_pts", "box_fgm", "box_min", "played ==", "p.get(\"played\")"):
            assert bad not in src, f"{rel} reads a final-box field: {bad}"


def test_G_future_roster_changes_do_not_leak(rot_store):
    """prior_roster at a cutoff reads only games with final_at < cutoff: adding a future appearance for a new pid must
    not change the earlier roster."""
    from stryke.availability import snapshot as SN
    from stryke.store import db
    gid = rot_store["gids"][3]
    snap = _snap(gid)
    cutoff = dt.datetime.fromisoformat(snap["cutoff"])
    team = snap["home"]
    before = SN.prior_roster(team, SEASON, cutoff)
    later = db.q("SELECT gid FROM games WHERE (home = ? OR away = ?) AND date > ? ORDER BY date DESC LIMIT 1", [team, team, dt.date.fromisoformat(snap["date"])])
    if not later:
        pytest.skip("no later game for the team in the temp store")
    db.connect().execute("UPDATE player_game SET pid = 999000111, name = 'Future Trade' WHERE gid = ? AND team = ? AND pid = (SELECT min(pid) FROM player_game WHERE gid = ? AND team = ?)", [later[0]["gid"], team, later[0]["gid"], team])
    after = SN.prior_roster(team, SEASON, cutoff)
    assert set(before) == set(after) and 999000111 not in after


def test_H_prior_q2_history_excludes_own_game(rot_store):
    """The prior-game Q2 history read at a game's cutoff never includes that game (final_at >= cutoff), so mutating the
    game's own Q2 segments cannot change the feature; the set of prior games is asserted explicitly."""
    import json
    from stryke.rotation import features as RF
    from stryke.store import db
    gid = sorted(rot_store["gids"], key=lambda g: db.q("SELECT date FROM games WHERE gid = ?", [g])[0]["date"])[30]
    snap = _snap(gid)
    cutoff = dt.datetime.fromisoformat(snap["cutoff"]); tip = dt.datetime.fromisoformat(snap["tip"]); team = snap["home"]
    before = min(cutoff, tip)
    prior = {r["gid"] for r in db.q("SELECT gid FROM games WHERE (home = ? OR away = ?) AND season = ? AND final AND coalesce(final_at, tip) < ?", [team, team, SEASON, before])}
    assert gid not in prior and prior, "the game itself must never be a prior game; the team needs prior games for this test"
    h1 = json.dumps(RF.prior_q2_history(team, SEASON, before), sort_keys=True)
    db.connect().execute("UPDATE segments SET end_s = end_s + 100 WHERE gid = ? AND period = 2", [gid])
    h2 = json.dumps(RF.prior_q2_history(team, SEASON, before), sort_keys=True)
    assert h1 == h2


def test_I_oracle_isolation(rot_store):
    from stryke.availability import snapshot as SN
    from stryke.rotation import context as CX
    gid = rot_store["gids"][4]
    snap = SN.build(gid, "q1_end", oracle=True, persist=False)
    assert snap["tier"] == "oracle" and not SN.validate(snap)["valid"]
    ctx = {"schema": CX.CONTEXT_VERSION, "provenance": {"tier": "oracle"}, "predictive": {"rotation": {}}}
    assert not CX.validate(ctx)["valid"]


def test_J_recorded_replay_parity(rot_store):
    """A recorded stream with constant 45 s latency admits exactly the events the historical rule admits, and the
    feature rows are byte-identical."""
    from stryke.rotation import parity as RP
    gid = rot_store["gids"][5]
    res = RP.shadow_compare(gid, latency_s=45.0)
    if res.get("unsupported"):
        pytest.skip(res.get("reason"))
    assert res["features_agree"] and res["admitted"]["symmetric_difference"] == []


def test_forecast_is_valid_and_reconciled(rot_store):
    from stryke.rotation import training as RT, context as CX
    from stryke.store import db
    dates = [str(r["date"]) for r in db.q("SELECT DISTINCT date FROM games ORDER BY date")]
    split = dates[int(len(dates) * 0.7)]
    meta = RT.train(SEASON, STYPE, before_date=split)
    if meta.get("unsupported"):
        pytest.skip(meta["reason"])
    gid = db.q("SELECT gid FROM games WHERE date >= ? ORDER BY date LIMIT 1", [dt.date.fromisoformat(split)])[0]["gid"]
    fc = RT.forecast_game(gid, persist=False)
    assert not fc.get("unsupported"), fc.get("reason")
    for team, v in fc["teams"].items():
        f = v["forecast"]
        assert abs(f["sum_expected_minutes"] - 60.0) < 0.5
        assert all(len(L["pids"]) == 5 for L in f["q2_opening_lineups"]) and sum(L["p"] for L in f["q2_opening_lineups"]) <= 1.0001
        unavailable = {m["pid"] for m in fc["snapshot"]["players"][team]["D_confirmed_unavailable"]}
        assert all(p["pid"] not in unavailable for p in f["players"])
        assert all(0 <= p["p_enter_q2"] <= 1 and 0 <= p["expected_q2_minutes"] <= 12 for p in f["players"])
    ctx = CX.build(gid, with_features=False)
    assert ctx["validation"]["valid"], ctx["validation"]
    assert ctx["observed"]["q2_opening_lineup_known"] is False
    # a model trained after the cutoff is not eligible
    mid, m = RT.eligible(SEASON, STYPE, dt.datetime.fromisoformat(split + "T00:00:00+00:00") - dt.timedelta(days=30))
    assert m is None or RT.load(mid).meta["train_before"] <= (dt.date.fromisoformat(split) - dt.timedelta(days=30)).isoformat()


def test_K_label_table_never_joined_in_feature_code():
    """Schema-level guard: rotation_labels is referenced only by labels.py, backtest.py and the API's reveal route."""
    hits = []
    for p in ROOT.rglob("*.py"):
        if "rotation_labels" in p.read_text() and p.name not in ("labels.py", "backtest.py", "store.py", "rotation.py"):
            hits.append(str(p.relative_to(ROOT)))
    assert not hits, hits


def test_L_pregame_calibration_admits_only_pre_tip_slots(rot_store):
    """The availability calibration reads report rows only from slots published strictly before the tip; its label is
    Q1 segment participation (never the box score); fit / score run on synthetic rows and the fitted table shrinks
    toward the status-only rate."""
    from stryke.availability import store as AS
    from stryke.rotation import backtest as RB, labels as LB
    from stryke.store import db
    gid = rot_store["gids"][6]
    g = db.q("SELECT tip, home, season, stype FROM games WHERE gid = ?", [gid])[0]
    played = LB.q1_participants(g["season"], g["stype"])
    pid_in = next(p for (gg, p) in played if gg == gid)
    AS.ensure()
    base = {"url": "test", "slot_et": None, "report_date": g["tip"].date(), "game_date": g["tip"].date(), "team": g["home"], "gid": gid, "player_name": "T", "status_raw": "Questionable", "status": "questionable",
            "official": True, "first_observed": g["tip"], "ingested_at": g["tip"], "match_confidence": 1.0}
    AS.insert_rows("injury_source_observations", [
        {**base, "obs_id": "cal-after", "pid": pid_in, "slot_et": g["tip"] + dt.timedelta(hours=1)},
        {**base, "obs_id": "cal-at", "pid": pid_in, "slot_et": g["tip"]},
        {**base, "obs_id": "cal-before", "pid": pid_in, "slot_et": g["tip"] - dt.timedelta(hours=2)},
        {**base, "obs_id": "cal-before-absent", "pid": 999000222, "slot_et": g["tip"] - dt.timedelta(hours=30), "status": "out"}])
    obs, meta = RB.pregame_observations(g["season"], g["stype"])
    mine = [o for o in obs if o["gid"] == gid and o["pid"] in (pid_in, 999000222)]
    assert len(mine) == 2, mine                       # the slot at the tip and the one after it are excluded
    by = {o["pid"]: o for o in mine}
    assert by[pid_in]["y"] == 1.0 and by[pid_in]["bucket"] == "1-3h" and 1.9 < by[pid_in]["hours_to_tip"] < 2.1
    assert by[999000222]["y"] == 0.0 and by[999000222]["bucket"] == "24-48h"
    # fit / score on synthetic rows: questionable players play 50% overall but 80% in the last hour; the table shrinks
    rows = [{"gid": f"g{i % 40}", "pid": i, "status": "questionable", "bucket": "0-1h" if i % 2 else "12-24h", "y": 1.0 if (i % 2 and i % 10 < 8) or (not i % 2 and i % 10 < 2) else 0.0} for i in range(400)]
    fit = RB.fit_availability_table(rows)
    p_late, p_early = fit["status_x_hours"]["questionable"]["0-1h"]["p"], fit["status_x_hours"]["questionable"]["12-24h"]["p"]
    assert 0.5 < p_late < 0.8 and 0.2 < p_early < 0.5 and abs(fit["status_only"]["questionable"] - 0.5) < 0.05
    sc = RB.score_availability(fit, rows)
    assert sc["models"]["status_x_hours"]["avail_q1_brier"]["mean"] < sc["models"]["status_only"]["avail_q1_brier"]["mean"]
    assert sc["reliability"]["by_status_hours"]["questionable"]["0-1h"]["n"] == 200
    # walk-forward guard: a training season at or after a test season is refused
    assert RB.calibrate_pregame(["2025-26"], ["2025-26"], persist=False).get("unsupported")
    src = (ROOT / "rotation/backtest.py").read_text()
    for bad in ("pg.status", "pg.dnp", "notPlayingReason", "played ="):
        assert bad not in src
