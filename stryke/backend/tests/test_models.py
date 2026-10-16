"""Model mechanics on synthetic data: coherence (probabilities sum to one), shrinkage behaviour, calibration metrics."""
from __future__ import annotations

import numpy as np

from stryke.models import data as D
from stryke.models.fitlib import brier, log_loss, logistic_ridge, reliability, sigmoid, softmax
from stryke.models.make import MakeModel
from stryke.models.selection import SelectionModel
from stryke.models.usage import UsageModel


def _synthetic(n=4000, seed=0):
    rng = np.random.default_rng(seed)
    pids = list(range(100, 110))
    shots, poss = [], []
    lineup = "-".join(str(p) for p in pids[:5])
    lineup2 = "-".join(str(p) for p in pids[5:])
    for i in range(n):
        off = lineup if i % 2 == 0 else lineup2
        five = [int(x) for x in off.split("-")]
        pid = int(rng.choice(five, p=[0.35, 0.25, 0.2, 0.1, 0.1]))
        zone = str(rng.choice(D.ZONES, p=[0.3, 0.15, 0.1, 0.05, 0.1, 0.3] if pid % 2 == 0 else [0.1, 0.1, 0.1, 0.1, 0.2, 0.4]))
        dist = {"ra": 2.0, "paint": 8.0, "mid_short": 13.0, "mid_long": 18.0, "corner3": 22.5, "atb3": 25.0}[zone] + rng.normal(0, 1)
        p_make = sigmoid(1.2 - 0.09 * dist + (0.4 if pid == 100 else 0.0))
        shots.append({"gid": f"g{i // 40}", "date": f"2026-01-{1 + i // 200:02d}", "pid": pid, "zone": zone, "zone11": zone, "dist": float(dist), "angle": float(rng.uniform(-80, 80)),
                      "is3": zone in ("corner3", "atb3"), "made": bool(rng.random() < p_make), "pts": 0, "mech_class": "jump", "period": int(rng.integers(1, 5)), "clock_s": float(rng.uniform(0, 720)),
                      "score_diff": int(rng.integers(-20, 20)), "off_lineup": off, "def_lineup": lineup2 if off == lineup else lineup})
        poss.append({"gid": f"g{i // 40}", "date": f"2026-01-{1 + i // 200:02d}", "off": "A", "def": "B", "off_lineup": off, "def_lineup": lineup2 if off == lineup else lineup, "end_pid": pid,
                     "period": 1, "end_s": 100.0, "score_diff_start": 0, "outcome": "made_fg"})
    return shots, poss


def test_usage_model_coherent_and_better_than_uniform():
    shots, poss = _synthetic()
    defidx = {-1: {"n": 0, "rim": 0.0, "three": 0.0}}
    um = UsageModel()
    um.fit(poss[:3000], D.player_usage_baseline(poss[:3000]), defidx, steps=120)
    ev = um.evaluate(poss[3000:], defidx)
    assert ev["model_logloss"] < ev["baseline_logloss"]
    pr = um.context_probs([100, 101, 102, 103, 104], "", defidx)
    assert abs(sum(pr) - 1) < 1e-9 and pr[0] > pr[4]


def test_selection_model_sums_to_one_and_shrinks():
    shots, _ = _synthetic()
    defidx = {-1: {"n": 0, "rim": 0.0, "three": 0.0}}
    sm = SelectionModel()
    sm.fit(shots[:3000], defidx, steps=60)
    p = sm.probs(100)
    assert abs(p.sum() - 1) < 1e-9
    unseen = sm.probs(999)
    assert np.allclose(unseen, sm.league, atol=1e-9)
    ev = sm.evaluate(shots[3000:], defidx)
    assert ev["model_logloss"] <= ev["league_logloss"] + 1e-6


def test_make_model_recovers_distance_effect_and_player_offset():
    shots, _ = _synthetic(6000)
    defidx = {-1: {"n": 0, "rim": 0.0, "three": 0.0}}
    mm = MakeModel()
    mm.fit(shots[:4500], defidx)
    near = mm.predict([dict(shots[0], dist=2.0, zone="ra", is3=False, pid=105)], defidx, "league")[0]
    far = mm.predict([dict(shots[0], dist=25.0, zone="atb3", is3=True, pid=105)], defidx, "league")[0]
    assert near > far
    assert mm.offsets.get((100, "rim"), 0) > 0 or mm.offsets.get((100, "three"), 0) > 0
    ev = mm.evaluate(shots[4500:], defidx)
    assert ev["player_logloss"] <= ev["league_logloss"] + 0.01
    assert all(0 <= r["pred"] <= 1 for r in ev["reliability"])


def test_fitlib_basics():
    rng = np.random.default_rng(2)
    X = np.column_stack([np.ones(2000), rng.normal(size=2000)])
    y = (rng.random(2000) < sigmoid(0.3 + 1.5 * X[:, 1])).astype(float)
    b = logistic_ridge(X, y, lam=0.01)
    assert abs(b[1] - 1.5) < 0.25
    p = sigmoid(X @ b)
    assert log_loss(p, y) < log_loss(np.full(2000, y.mean()), y)
    assert brier(p, y) < 0.25
    assert abs(softmax(np.array([[1.0, 2.0, 3.0]]))[0].sum() - 1) < 1e-12
    assert reliability(p, y)
