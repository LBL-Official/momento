"""Release 1.1.0: schedule context (PIT), team-specific home strength, covariates, run output contract, no neutral-court default."""
from __future__ import annotations

import datetime as dt

import numpy as np
import pytest

from ncaab_machine import context as CX, estimation as EST, releases as R
from ncaab_machine.rules import provisional_2026_27

RULES = provisional_2026_27()
SPEC = "ncaab-machine-mcs1/1.1.0"


def H(team, date, state, home, neutral=False):
    return {"team": team, "date": date, "venue_state": state, "home": home, "neutral": neutral}


def test_context_is_point_in_time_and_computes_rest_travel_tz():
    hist = CX.History([H("A", "2026-11-10", "TX", True), H("B", "2026-11-10", "TX", False), H("B", "2026-11-12", "CA", True),
                       H("A", "2026-11-14", "TX", True)])
    c = CX.game_context(hist, "B", "A", "2026-11-15", "CA", False)      # B hosts in CA, A (base TX) travels
    assert c["home_rest_days"] == 3 and c["away_rest_days"] == 1 and c["away_back_to_back"] and not c["home_back_to_back"]
    assert c["travel_known"] and 1500 < c["away_travel_km"] < 2500 and c["away_tz_shift"] == 2.0
    assert c["home_games_last_7d"] == 2 and c["away_games_last_7d"] == 2
    # a game ON the date is not seen (no look-ahead)
    h2 = CX.History([H("A", "2026-11-15", "TX", True)])
    assert CX.game_context(h2, "B", "A", "2026-11-15", "CA", False)["away_prior_games"] == 0
    n = CX.game_context(hist, "B", "A", "2026-11-15", "CA", True)       # neutral: no travel assigned
    assert n["away_travel_km"] == 0.0 and n["neutral"] is True


def test_add_context_never_uses_the_same_day_or_later():
    rows = [{**H("A", "2026-11-10", "TX", True), "opp": "B"}, {**H("B", "2026-11-10", "TX", False), "opp": "A"},
            {**H("A", "2026-11-11", "TX", True), "opp": "B"}, {**H("B", "2026-11-11", "TX", False), "opp": "A"}]
    CX.add_context(rows)
    assert rows[0]["ctx"]["home_prior_games"] == 0 and rows[2]["ctx"]["home_prior_games"] == 1 and rows[2]["ctx"]["home_back_to_back"]


def synth(rng, teams=24, games=900, host_dev=None, b2b_effect=-0.25):
    names = [f"T{i:02d}" for i in range(teams)]
    host_dev = host_dev or {n: rng.normal(0, 0.12) for n in names}
    rows, last = [], {}
    for gi in range(games):
        day = gi // 12
        date = (dt.date(2026, 11, 1) + dt.timedelta(days=day)).isoformat()
        a, b = rng.choice(names, 2, replace=False)
        ctx = {"neutral": False, "venue_state": "TX", "home_rest_days": min(day - last.get(a, -9), 7), "away_rest_days": min(day - last.get(b, -9), 7),
               "home_back_to_back": day - last.get(a, -9) <= 1, "away_back_to_back": day - last.get(b, -9) <= 1,
               "home_games_last_7d": 2, "away_games_last_7d": 2, "away_travel_km": 0.0, "away_tz_shift": 0.0}
        for t, o, home in ((a, b, True), (b, a, False)):
            hx = 1.0 if home else -1.0
            b2b = ctx["home_back_to_back"] if home else ctx["away_back_to_back"]
            p2 = 1 / (1 + np.exp(-(0.05 * hx + hx * host_dev[a] + b2b_effect * b2b)))
            fg2a = 38
            rows.append({"date": date, "season": "2026-27", "team": t, "opp": o, "home": home, "neutral": False, "poss": 70, "fg2a": fg2a,
                         "fg2m": int(rng.binomial(fg2a, p2)), "fg3a": 22, "fg3m": 7, "fta": 20, "ftm": 14, "ft_trips": 9, "tov": 11,
                         "oreb_cont": 10, "periods": 2, "game_id": f"g{gi}", "ctx": ctx})
        last[a] = last[b] = day
    return rows, host_dev


HYPER = {**EST.DEFAULT_HYPER, "tau_hteam": {r: 0.15 for r in EST.RATES}, "tau_cov": {r: 0.3 for r in EST.RATES}}


def test_team_specific_home_strength_and_back_to_back_recovered():
    rng = np.random.default_rng(21)
    rows, dev = synth(rng, games=1500)
    cs = EST.fit(rows, hyper=HYPER)
    assert cs.version == "ncaab-estimation-1.1.0" and cs.home_team and cs.cov
    est = np.array([cs.home_team[t]["make2"][0] for t in dev]); tru = np.array(list(dev.values()))
    assert np.corrcoef(est, tru)[0, 1] > 0.6                                     # team-specific home strength recovered
    assert abs(est).mean() < abs(tru).mean() * 1.1                                # and shrunk toward the league term
    assert cs.cov["make2"]["own_b2b"][0] < -0.1                                   # back-to-back penalty found
    # 1.0.0-style hyper -> identical model to 1.0.0 (no home_team / cov)
    assert EST.fit(rows).version == "ncaab-estimation-1.0.0" and not EST.fit(rows).home_team


def test_game_table_applies_host_deviation_and_covariates_only_when_given():
    rng = np.random.default_rng(22)
    rows, _ = synth(rng, games=900)
    cs = EST.fit(rows, hyper=HYPER)
    ctx = {**rows[0]["ctx"], "home_back_to_back": True, "away_back_to_back": False}
    mp = RULES.max_possession_s()
    t_none = EST.game_table(cs, "T00", "T01", mp, neutral=False)
    t_ctx = EST.game_table(cs, "T00", "T01", mp, neutral=False, ctx=ctx)
    assert t_ctx.pm[0, 0, 0] < t_none.pm[0, 0, 0]                                 # home back-to-back lowers the home make2
    # host deviation: a different host changes the home advantage, neutral removes it
    cs.home_team["T00"]["make2"] = (0.3, 0.01)
    big = EST.game_table(cs, "T00", "T01", mp, neutral=False)
    neu = EST.game_table(cs, "T00", "T01", mp, neutral=True)
    assert big.pm[0, 0, 0] > t_none.pm[0, 0, 0] and abs(neu.pm[0, 0, 0] - EST.game_table(cs, "T00", "T01", mp).pm[0, 0, 0]) < 1e-12


def test_release_1_1_0_requires_context_and_publishes_the_contract():
    s = R.load(SPEC)
    assert s["settings"]["requires_context"] and s["supersedes"] == "ncaab-machine-mcs1/1.0.0" and R.check_constants_consistent(s) == []
    assert R.load("ncaab-machine-mcs1/1.0.0")["spec_sha256"] != s["spec_sha256"]      # 1.0.0 stays as locked
    rng = np.random.default_rng(23)
    rows, _ = synth(rng, games=300)
    cs = R.fit_for_release(s, rows)
    kw = dict(cutoff="2027-01-05T00:00:00+00:00", game_date_et="2027-01-05", gid="h1", n_sims=400, seed=3,
              now=dt.datetime(2027, 1, 5, tzinfo=dt.timezone.utc))
    with pytest.raises(R.ReleaseError, match="schedule context"):
        R.run_game(s, cs, RULES, "T00", "T01", neutral=False, **kw)                  # no neutral-court default for an ordinary game
    ctx = CX.game_context(CX.History(), "T00", "T01", "2027-01-05", "TX", False)
    with pytest.raises(R.ReleaseError, match="disagrees"):
        R.run_game(s, cs, RULES, "T00", "T01", neutral=True, context=ctx, **kw)
    out = R.run_game(s, cs, RULES, "T00", "T01", neutral=False, context=ctx, **kw)
    g = out["game"]
    assert g["neutral_court_assumed"] is False and g["context"]["neutral"] is False
    for k in ("home_rest_days", "away_rest_days", "home_back_to_back", "away_back_to_back", "away_travel_km", "away_tz_shift", "home_team_effect"):
        assert k in g["context"]
    hc = out["provenance"]["effective_config"]["home_court"]
    assert "league_h" in hc and "host_team_deviation" in hc and "schedule_covariates" in hc
    nctx = CX.game_context(CX.History(), "T00", "T01", "2027-01-05", "TX", True)
    out_n = R.run_game(s, cs, RULES, "T00", "T01", neutral=True, context=nctx, **kw)       # neutral site: allowed, marked
    assert out_n["game"]["neutral_court_assumed"] is True and out_n["game"]["context"]["neutral"] is True
    assert out["provenance"]["run_identity"] != out_n["provenance"]["run_identity"]
