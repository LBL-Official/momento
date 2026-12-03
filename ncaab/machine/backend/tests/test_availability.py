"""Availability layer: point-in-time participation features, p_plays models, empty signal hook."""
from __future__ import annotations

import datetime as dt

import numpy as np

from availability import participation as PA, pplays as PP, signals as SG


def mk(n_games=14, players=8, seed=0):
    rng = np.random.default_rng(seed)
    rows = []
    for g in range(n_games):
        date = (dt.date(2026, 11, 1) + dt.timedelta(days=2 * g)).isoformat()
        for p in range(players):
            out = (p == 0 and 5 <= g <= 8)                      # player 0 misses games 5..8 (a streak)
            rows.append({"game_id": f"g{g}", "date": date, "team_id": "A", "athlete_id": f"p{p}", "minutes": 0.0 if out else float(30 - 3 * p + rng.integers(0, 3)),
                         "starter": p < 5, "did_not_play": out})
    return rows


def test_features_are_point_in_time_and_streak_is_right():
    rows = mk()
    recs = PA.build(rows)
    g7 = [r for r in recs if r["game_id"] == "g7" and r["athlete_id"] == "p0"][0]
    assert g7["missed_streak"] == 2.0 and g7["played"] == 0.0 and g7["played_last"] == 0.0     # missed g5, g6 before g7
    g9 = [r for r in recs if r["game_id"] == "g9" and r["athlete_id"] == "p0"][0]
    assert g9["missed_streak"] == 4.0 and g9["played"] == 1.0
    # flipping the OUTCOME of g10 and later leaves every earlier record unchanged
    rows2 = [dict(r, minutes=0.0, did_not_play=True) if int(r["game_id"][1:]) >= 10 else r for r in rows]
    a = {(r["game_id"], r["athlete_id"]): r for r in recs}
    for r in PA.build(rows2):
        if int(r["game_id"][1:]) <= 10:
            o = a[(r["game_id"], r["athlete_id"])]
            assert all(o[f] == r[f] for f in PA.FEATURES)


def test_pplays_models_learn_streaks_and_are_probabilities():
    recs = PA.build(mk(n_games=40, players=10, seed=1))
    m0, m1 = PP.M0().fit(recs), PP.M1(5.0).fit(recs)
    for m in (m0, m1):
        p = m.predict(recs)
        assert p.shape == (len(recs),) and (p > 0).all() and (p < 1).all()
    hi = [r for r in recs if r["played_last"] == 1.0 and r["reg_flag"] == 1.0][:50]
    assert m1.predict(hi).mean() > 0.8
    ms = PP.team_missing_share(recs[:20], m1.predict(recs[:20]))
    assert all(0 <= v["expected"] <= v["usual"] + 1e-9 for v in ms.values())


def test_signal_hook_is_empty_by_design():
    assert SG.status_to_p_plays("out") is None and SG.STATUS_TABLE == {}
