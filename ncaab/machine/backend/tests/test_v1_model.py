"""NCAAB SM V1: hierarchical fit (team effects, home term, drift), possession parser, release lock."""
from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from ncaab_machine import estimation as EST, pace as PACE, releases as R
from ncaab_machine.possessions import parse_game
from ncaab_machine.rules import provisional_2026_27

RULES = provisional_2026_27()


def synth(rng, n_teams=30, games=900, home_adv=0.10, drift_per_day=0.0):
    """Games with a TRUE home shift on make2 (+/-home_adv), team make2 effects, and an optional level drift."""
    teams = [f"T{i:02d}" for i in range(n_teams)]
    eff = {t: rng.normal(0, 0.15) for t in teams}
    rows = []
    for gi in range(games):
        a, b = rng.choice(teams, 2, replace=False)
        day = gi // 20
        date = (dt.date(2026, 11, 1) + dt.timedelta(days=day)).isoformat()
        neutral = bool(rng.random() < 0.2)
        for t, o, home in ((a, b, True), (b, a, False)):
            hx = 0.0 if neutral else (1.0 if home else -1.0)
            p2 = 1 / (1 + np.exp(-(0.0 + eff[t] + hx * home_adv + drift_per_day * day)))
            fg2a = 38
            fg2m = int(rng.binomial(fg2a, p2))
            rows.append({"date": date, "season": "2026-27", "team": t, "opp": o, "home": home, "neutral": neutral, "poss": 70,
                         "fg2a": fg2a, "fg2m": fg2m, "fg3a": 22, "fg3m": 7, "fta": 20, "ftm": 14, "ft_trips": 9, "tov": 11,
                         "oreb_cont": 10, "periods": 2, "game_id": f"g{gi}"})
    return rows, eff


def test_fit_recovers_home_term_and_team_effects():
    rng = np.random.default_rng(7)
    rows, eff = synth(rng, home_adv=0.12)
    cs = EST.fit(rows)
    assert cs.method == "hierarchical-logit-ridge" and cs.status == "FITTED"
    h, sd = cs.home["make2"]
    assert abs(h - 0.12) < 3 * sd + 0.03 and sd > 0                    # true home shift recovered within its posterior sd
    est = np.array([cs.teams[t]["off"]["make2"][0] for t in eff]); tru = np.array(list(eff.values()))
    assert np.corrcoef(est, tru)[0, 1] > 0.8


def test_home_term_applies_only_when_not_neutral():
    rng = np.random.default_rng(8)
    rows, _ = synth(rng, home_adv=0.2)
    cs = EST.fit(rows)
    nt = EST.game_table(cs, "T00", "T01", RULES.max_possession_s(), neutral=True)
    hm = EST.game_table(cs, "T00", "T01", RULES.max_possession_s(), neutral=False)
    assert nt.provenance["home_court"].startswith("neutral")
    assert hm.pm[0, 0, 0] > nt.pm[0, 0, 0] > hm.pm[1, 0, 0]            # home make2 up, away make2 down, neutral between
    assert np.isclose(nt.pm[0, 0, 0] + 0, EST.game_table(cs, "T00", "T01", RULES.max_possession_s()).pm[0, 0, 0])   # default = neutral


def test_level_drift_is_carried_forward_not_extrapolated():
    rng = np.random.default_rng(9)
    rows, _ = synth(rng, games=1200, drift_per_day=-0.01)
    flat = EST.fit(rows, hyper={**EST.DEFAULT_HYPER, "tau_drift": {**EST.DEFAULT_HYPER["tau_drift"], "make2": 0.005}})
    drift = EST.fit(rows, hyper={**EST.DEFAULT_HYPER, "tau_drift": {**EST.DEFAULT_HYPER["tau_drift"], "make2": 0.2}})
    last_p = 1 / (1 + np.exp(-(-0.01 * (1200 // 20))))
    assert abs(drift.league["make2"] - last_p) < abs(flat.league["make2"] - last_p)    # tracks the latest level
    assert abs(drift.league["make2"] - last_p) < 0.04


def test_fit_pit_and_season_guards_still_hold():
    rng = np.random.default_rng(10)
    rows, _ = synth(rng, games=100)
    with pytest.raises(EST.EstimationError, match="point-in-time"):
        EST.fit(rows, train_through="2026-11-02")
    bad = [{**r, "season": "2025-26"} for r in rows]
    with pytest.raises(EST.EstimationError, match="standing rule"):
        EST.fit(bad)
    cs = EST.fit(rows)
    ok, _ = EST.check_eligible(cs, game_date_et=cs.train_through, cutoff_date_et="2027-01-01")
    assert not ok


def test_unseen_team_gets_prior_sd_not_zero():
    rng = np.random.default_rng(11)
    rows, _ = synth(rng, games=100)
    cs = EST.fit(rows)
    p = EST._side_params(cs, "UNSEEN", "T00", draw={("UNSEEN", "T00", "make2"): (1.0, 0.0, 0.0)})
    q = EST._side_params(cs, "UNSEEN", "T00")
    assert p.pm[0, 0] != q.pm[0, 0]                                    # an epistemic draw moves an unseen team (prior sd > 0)


def test_possession_parser_terminals():
    P = lambda per, clk, tt, tm, sc=False, v=0, sh=False, tx="": dict(period=per, clock_seconds=clk, type_text=tt, team_id=tm, scoring=sc,
                                                                      score_value=v, shooting=sh, text=tx)
    plays = [P(1, 1200, "Jumpball", None),
             P(1, 1180, "JumpShot", "A", True, 3, True),                    # A makes a three: terminal fga, 20 s
             P(1, 1160, "LayUpShot", "B", False, 2, True),                  # B misses
             P(1, 1158, "Offensive Rebound", "B"),                          # continuation, not terminal
             P(1, 1150, "LayUpShot", "B", True, 2, True),                   # B makes: ONE possession (18-... from 1180)
             P(1, 1150, "MadeFreeThrow", "B", True, 1, True, "makes free throw 1 of 1"),   # and-one at the same clock
             P(1, 1140, "Lost Ball Turnover", "A"),                         # A turnover
             P(1, 1130, "MadeFreeThrow", "B", True, 1, True, "makes free throw 1 of 2"),   # B trip
             P(1, 1130, "MadeFreeThrow", "B", True, 1, True, "makes free throw 2 of 2"),
             P(1, 1110, "JumpShot", "A", False, 2, True),                   # A misses, defensive rebound
             P(1, 1108, "Defensive Rebound", "B")]
    r = parse_game(plays, "A", "B")
    a, b = r["teams"]["A"], r["teams"]["B"]
    assert (a["fg3a"], a["fg3m"], a["tov"], a["term_fga"]) == (1, 1, 1, 2)
    assert (b["fg2a"], b["fg2m"], b["oreb_cont"], b["and1"], b["ft_trips"], b["fta"]) == (2, 1, 1, 1, 1, 3)
    assert b["ft_trips"] == 1 and b["term_fga"] == 1                      # the and-one is not a trip; the oreb is not terminal
    out = [(t, o, d) for (t, o, d, _) in r["poss"]]
    assert out[0] == ("A", "fga", 20.0) and out[1] == ("B", "fga", 30.0)   # B's possession started at 1180, ended 1150 despite the oreb
    assert [o for _, o, _ in out] == ["fga", "fga", "turnover", "ft_trip", "fga"]


# ----------------------------------------------------------------- release lock
SPEC = "ncaab-machine-mcs1/1.0.0"


def test_release_loads_and_matches_module_constants():
    s = R.load(SPEC)
    assert s["spec_sha256"] == R.registry()["releases"]["1.0.0"]["spec_sha256"]
    assert R.check_constants_consistent(s) == []
    assert s["settings"]["train_season"] == "2026-27" and s["settings"]["epistemic"] is True
    assert "home_court" in s["settings"] and set(s["settings"]["duration_q"]) == {"fga", "ft_trip", "turnover"}


def test_release_lock_refuses_a_modified_spec(tmp_path, monkeypatch):
    shutil.copytree(R.ROOT, tmp_path / "releases")
    monkeypatch.setattr(R, "ROOT", tmp_path / "releases")
    R.load(SPEC)                                                          # intact copy loads
    p = tmp_path / "releases" / "ncaab-machine-mcs1" / "1.0.0.json"
    d = json.loads(p.read_text()); d["settings"]["hyper"]["tau_pace"] = 0.09
    p.write_text(json.dumps(d, indent=1, sort_keys=True) + "\n")
    with pytest.raises(R.ReleaseError, match="immutable"):
        R.load(SPEC)


def test_release_rejects_unknown_ids_and_conflicting_overrides():
    with pytest.raises(R.ReleaseError):
        R.load("ncaab-machine-mcs1/9.9.9")
    with pytest.raises(R.ReleaseError):
        R.parse("ncaab-machine-mcs1")
    s = R.load(SPEC)
    assert R.conflicts(s, {"epistemic": False}) and not R.conflicts(s, {"epistemic": True, "n_sims": 10})


def test_release_run_records_identity_and_is_deterministic():
    s = R.load(SPEC)
    rng = np.random.default_rng(12)
    rows, _ = synth(rng, games=300)
    cs = R.fit_for_release(s, rows)
    kw = dict(neutral=False, cutoff="2027-01-05T00:00:00+00:00", game_date_et="2027-01-05", gid="t1", n_sims=500, seed=5,
              now=dt.datetime(2027, 1, 5, tzinfo=dt.timezone.utc))
    a = R.run_game(s, cs, RULES, "T00", "T01", **kw)
    b = R.run_game(s, cs, RULES, "T00", "T01", **kw)
    assert a["provenance"]["release"]["spec_sha256"] == s["spec_sha256"]
    assert a["provenance"]["run_identity"] == b["provenance"]["run_identity"]
    assert a["win"]["p_home"] == b["win"]["p_home"] and a["points"]["total"]["mean"] == b["points"]["total"]["mean"]
    assert a["provenance"]["clock_calibration"]["pace_sigma"] > 0           # the measured pace residual is applied (shock on)
    assert a["provenance"]["coefficients"]["fingerprint"] == cs.fingerprint
    with pytest.raises(EST.EstimationError):                                 # PIT: a set trained through the game date is refused
        R.run_game(s, cs, RULES, "T00", "T01", **{**kw, "game_date_et": cs.train_through, "cutoff": f"{cs.train_through}T20:00:00+00:00"})


def test_conference_level_absorbs_group_strength_and_unseen_team_falls_back_to_none():
    rng = np.random.default_rng(13)
    rows, _ = synth(rng, n_teams=40, games=700, home_adv=0.0)
    teams = sorted({r["team"] for r in rows})
    weak = set(teams[:8])                                                  # a "non-D1" group: much lower make2
    for r in rows:
        r["team_conf"] = "NONE" if r["team"] in weak else "A"
        r["opp_conf"] = "NONE" if r["opp"] in weak else "A"
        if r["team"] in weak:
            r["fg2m"] = int(r["fg2m"] * 0.8)
    cs = EST.fit(rows)
    assert cs.conf_of[teams[0]] == "NONE" and cs.conf["off"]["NONE"]["make2"][0] < cs.conf["off"]["A"]["make2"][0] - 0.1
    p_unseen = EST._side_params(cs, "NEVER-SEEN", "T39")                    # unseen team -> "NONE" conference effect
    p_mid = EST._side_params(cs, teams[20], "T39")
    assert p_unseen.pm[0, 0] < p_mid.pm[0, 0]
