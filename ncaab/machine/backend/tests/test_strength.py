"""Spec 3A / 4.1: opponent-adjusted strength + tempo (partial pooling, venue, carry-over, snapshots) and the joint pregame baseline."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from ncaab_machine import strength as S


def synth(rng, T=30, games=700, home=3.0, true=None, season_start="2026-11-01", noise=12.0):
    names = [f"T{i:02d}" for i in range(T)]
    true = true or {n: (rng.normal(0, 5), rng.normal(0, 5), rng.normal(0, 0.04)) for n in names}      # off, def, log-pace
    rows = []
    for g in range(games):
        a, b = rng.choice(names, 2, replace=False)
        date = (dt.date.fromisoformat(season_start) + dt.timedelta(days=g // 12)).isoformat()
        neutral = bool(rng.random() < 0.15)
        for t, o, hm in ((a, b, True), (b, a, False)):
            hx = 0.0 if neutral else (1.0 if hm else -1.0)
            eff = 106 + hx * home + true[t][0] + true[o][1] + rng.normal(0, noise)
            lp = np.log(70.0) + true[t][2] + true[o][2] + rng.normal(0, 0.03)
            rows.append({"date": date, "game_id": f"g{g}", "team": t, "opp": o, "home": hm, "neutral": neutral, "team_conf": "A", "opp_conf": "A",
                         "eff": eff, "logposs": lp, "points": eff * 0.7, "season": "2026-27"})
    return rows, true


def test_recovers_strength_home_and_shrinks():
    rng = np.random.default_rng(0)
    rows, true = synth(rng, games=1500)
    rt = S.fit_ratings(rows, as_of="2027-03-01", hyper=S.Hyper(tau=5.0))
    est = np.array([rt.teams[t]["off"] for t in true]); tru = np.array([v[0] for v in true.values()])
    assert np.corrcoef(est, tru)[0, 1] > 0.85 and abs(est).mean() < abs(tru).mean() * 1.05
    assert abs(rt.home - 3.0) < 1.0 and abs(rt.mu - 106) < 1.5
    pm = S.predict_means(rt, "T00", "T01", neutral=False)
    nm = S.predict_means(rt, "T00", "T01", neutral=True)
    assert pm["eff_home"] - nm["eff_home"] == pytest.approx(rt.home) and pm["eff_away"] - nm["eff_away"] == pytest.approx(-rt.home)


def test_point_in_time_and_snapshot_is_deterministic_and_hashed():
    rng = np.random.default_rng(1)
    rows, _ = synth(rng, games=300)
    d = sorted({r["date"] for r in rows})[10]
    a = S.fit_ratings(rows, as_of=d); b = S.fit_ratings([dict(r) for r in rows if r["date"] < d], as_of=d)
    assert a.sha256 == b.sha256 and a.n_games == b.n_games                                   # rows on/after as_of are ignored
    changed = [dict(r, eff=r["eff"] + (50 if r["date"] >= d else 0)) for r in rows]          # future outcomes flipped: snapshot unchanged
    assert S.fit_ratings(changed, as_of=d).sha256 == a.sha256
    with pytest.raises(ValueError):
        S.fit_ratings(rows, as_of="2000-01-01")


def test_carry_over_prior_mean_and_returning_minutes_gate():
    rng = np.random.default_rng(2)
    prev_rows, true = synth(rng, games=1500, season_start="2025-11-01")
    prev = S.fit_ratings(prev_rows, as_of="2026-09-01", hyper=S.Hyper(tau=5.0))
    # a tiny new-season sample from the SAME true strengths: carry-over must help, and only for teams with returning minutes
    new_rows, _ = synth(rng, games=40, true=true)
    ret_hi = {t: 1.0 for t in true}; ret_lo = {t: 0.0 for t in true}
    h = S.Hyper(tau=1.5, g0=0.0, g1=1.0)
    def err(rt):
        o = np.array([rt.teams[t]["off"] for t in true if t in rt.teams]); x = np.array([true[t][0] for t in true if t in rt.teams])
        return float(np.mean(((o - o.mean()) - (x - x.mean())) ** 2))
    hi = S.fit_ratings(new_rows, as_of="2027-03-01", hyper=h, prev=prev, ret=ret_hi)
    lo = S.fit_ratings(new_rows, as_of="2027-03-01", hyper=h, prev=prev, ret=ret_lo)
    none = S.fit_ratings(new_rows, as_of="2027-03-01", hyper=h)
    assert err(hi) < err(none) and abs(err(lo) - err(none)) < 1e-9                            # gamma = g1 * returning share: 0 share = no carry
    assert hi.carry["teams_with_prior"] == len(hi.teams) and lo.carry["teams_with_prior"] == 0 and hi.carry["prev_as_of"] == prev.as_of


def test_joint_baseline_has_shared_pace_dependence_and_legal_scores():
    pm = {"poss": 70.0, "eff_home": 108.0, "eff_away": 102.0}
    spec = S.JointSpec(sigma_logposs=0.10, sigma_eff=0.0001, rho_eff=0.0)
    h, a = S.joint_samples(pm, spec, 20000, 1)
    assert np.corrcoef(h, a)[0, 1] > 0.95 and (h >= 0).all() and (a >= 0).all()               # only shared pace -> strong positive dependence
    h2, a2 = S.joint_samples(pm, S.JointSpec(0.0001, 15.0, 0.0), 20000, 1)
    assert abs(np.corrcoef(h2, a2)[0, 1]) < 0.05                                              # no shared pace, independent efficiency noise
    h3, a3 = S.joint_samples(pm, S.JointSpec(0.0001, 15.0, -0.5), 20000, 1)
    assert np.corrcoef(h3, a3)[0, 1] < -0.3
    assert abs(h.mean() - 70 * 1.08) < 0.6 and S.joint_samples(pm, spec, 100, 5)[0].tolist() == S.joint_samples(pm, spec, 100, 5)[0].tolist()


def test_connectivity_diagnostic():
    rows = [{"team": "a", "opp": "b"}, {"team": "b", "opp": "a"}, {"team": "c", "opp": "d"}]
    c = S.connectivity(rows)
    assert c["components"] == 2 and c["teams"] == 4 and c["largest_component_share"] == 0.5
