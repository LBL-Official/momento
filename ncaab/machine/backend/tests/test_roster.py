"""Roster / minutes layer: allocation invariants, PIT (no same-game leakage), starter-information hygiene."""
from __future__ import annotations

import numpy as np
import pandas as pd

from roster import history as H, model as M, provider as P


def synth(n_games=8, n_players=9, seed=0):
    rng = np.random.default_rng(seed); rows = []
    for g in range(n_games):
        date = f"2026-11-{1 + 2 * g:02d}"
        mins = np.sort(rng.dirichlet(np.ones(n_players) * 2))[::-1] * 200
        mins = np.minimum(mins, 38)
        for p in range(n_players):
            rows.append(dict(season="2026-27", game_id=f"g{g}", team_id="A", athlete_id=f"p{p}", name=f"P{p}", starter=p < 5, dnp=False, minutes=float(mins[p]), pf=2.0, pts=float(mins[p] * .4), date=date, periods=2))
    return pd.DataFrame(rows)


def test_allocate_sums_and_caps():
    w = np.array([10, 9, 8, 7, 6, 5, 4, 3.0, 0.0])
    m = M.allocate(w, 200, 40); assert abs(m.sum() - 200) < 1e-9 and m.max() <= 40 + 1e-9 and m[-1] == 0
    m = M.allocate(np.array([100.0, 1, 1, 1, 1, 1]), 225, 45); assert abs(m.sum() - 225) < 1e-9 and m.max() <= 45 + 1e-9


def test_every_simulated_path_sums_to_200_plus_25_per_ot():
    rng = np.random.default_rng(1); p = np.array([.99, .99, .95, .9, .9, .8, .6, .3, .1]); mu = np.array([34, 32, 30, 26, 24, 15, 10, 8, 5.0])
    sims, nots = M.simulate_team(p, mu, 0.4, 3.0, (0.9, 0.08, 0.02), 300, rng)
    assert np.abs(sims.sum(1) - (200 + 25 * nots)).max() < 1e-9
    assert (sims <= 40 + 5 * nots[:, None] + 1e-9).all() and (nots > 0).any() and (sims >= 0).all()
    sims, _ = M.simulate_team(p, mu, 0.4, 0.0, (1, 0, 0), 50, rng, force_n_ot=2); assert np.abs(sims.sum(1) - 250).max() < 1e-9


def test_features_do_not_use_the_games_own_box_score():
    pg = synth(); ro = pd.DataFrame(columns=["season", "team_id", "athlete_id", "name", "class_year", "experience_years"])
    a, _ = H.build(pg, ro, "2026-27", with_prior=False)
    pg2 = pg.copy(); pg2.loc[pg2.game_id == "g5", ["minutes", "pts", "pf", "starter"]] = [3.0, 99.0, 9.0, False]      # corrupt the target game's own box
    b, _ = H.build(pg2, ro, "2026-27", with_prior=False)
    fa, fb = a[a.game_id == "g5"][H.FEATURES + ["prev_start", "start_rate"]].reset_index(drop=True), b[b.game_id == "g5"][H.FEATURES + ["prev_start", "start_rate"]].reset_index(drop=True)
    pd.testing.assert_frame_equal(fa, fb)
    assert (a[a.game_id == "g0"].n_tg == 0).all()


def test_same_day_games_are_excluded_by_date_rule_and_prev_five_is_previous_game():
    pg = synth(); ro = pd.DataFrame(columns=["season", "team_id", "athlete_id", "name", "class_year", "experience_years"])
    a, _ = H.build(pg, ro, "2026-27", with_prior=False)
    g3 = a[a.game_id == "g3"]; assert set(g3[g3.prev_start > 0].athlete_id) == {f"p{i}" for i in range(5)}
    assert (a[a.game_id == "g0"].prev_start == 0).all()           # first game: no previous five (never a backfill)


def test_non_oracle_designs_never_touch_outcome_labels():
    df = pd.DataFrame({c: [0.0, 1.0] for c in M.BASE + ["prev_start", "start_rate", "mpg_all", "l5", "ps_mpg", "ps_mpg_same", "f"]})
    for m in ("team_only", "prior_five", "start_history"):
        X0 = M.design(df, m); X1 = M.design(df.assign(y_start=[1.0, 0.0], y_min=[40.0, 0.0], y_played=[1.0, 0.0]), m); assert np.array_equal(X0, X1)


def test_provider_refuses_oracle():
    class Stub(P.RosterMinutesProvider):
        def __init__(self): pass
    try: Stub().min_share_distribution("A", "2026-12-01", method="oracle_realised_five"); assert False
    except ValueError: pass


def test_returning_minutes_roles():
    rows = []
    for a, t, m in [("r", "A", 30.0), ("x", "A", 20.0), ("t", "B", 25.0)]:
        for g in range(2): rows.append(dict(season="2025-26", game_id=f"o{g}{t}", team_id=t, athlete_id=a, name=a, starter=True, dnp=False, minutes=m, pf=1.0, pts=5.0, date=f"2026-01-0{g+1}", periods=2))
    pg = pd.DataFrame(rows)
    ro = pd.DataFrame([dict(season="2026-27", team_id="A", athlete_id=a, name=a, class_year=c, experience_years=1) for a, c in [("r", "Junior"), ("t", "Senior"), ("f", "Freshman")]])
    out = P.returning_minutes(pg, ro, "2026-27")["A"]
    assert abs(out["ret_same_team"] - 30 / 200) < 1e-9 and abs(out["ret_incl_transfers"] - 55 / 200) < 1e-9 and out["n_freshmen"] == 1 and out["n_transfers_with_record"] == 1


def test_provider_outputs_p_start_summing_to_five():
    pg = synth(); ro = pd.DataFrame(columns=["season", "team_id", "athlete_id", "name", "class_year", "experience_years", "fetched_at_ns"])
    class Stub(P.RosterMinutesProvider):
        def __init__(self): self.db = None; self.pg, self.ro, self.tg = pg.assign(date=pg.date), ro, pd.DataFrame(columns=["season", "date", "periods"]); self.season = "2026-27"; self._cache = {}
    out = Stub().min_share_distribution("A", "2026-11-30", game_id="u", n_sims=60)
    ps = [p["p_start"] for p in out["players"]]; assert abs(sum(ps) - 5) < 1e-6 and max(ps) <= 1
    assert out["team"]["sum_check_max_abs_err"] < 1e-9
