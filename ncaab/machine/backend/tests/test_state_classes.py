"""V1.2 state classes: class mapping, per-class tables/durations, kernel behaviour, release 1.2.0, fit from possessions."""
from __future__ import annotations

import numpy as np

from ncaab_machine import estimation as EST, model as M, releases as R, statefit as SF
from ncaab_machine.engine import StartState, simulate
from ncaab_machine.rules import provisional_2026_27

RULES = provisional_2026_27()


def test_state_class_mapping():
    c = M.state_class([0, 6, 7, 9, 10, 14, 3], [900, 900, 900, 100, 100, 100, 30], [1, 2, 1, 2, 2, 3, 1])
    assert c.tolist() == [0, 0, 2, 3, 5, 5, 1]            # 2*bucket + late (<240 s or OT)


def _table(delta_ft, dq=None):
    L = M.PROVISIONAL_LEAGUE
    C = len(delta_ft)
    t = np.array([[1 - 0.125 * np.exp(d) - 0.16, 0.125 * np.exp(d), 0.16] for d in delta_ft])
    sides = [M.TeamSideParams(t=t, q3=np.full(C, L["q3"]), pm=np.tile([L["p_make2"], L["p_make3"]], (C, 1)), por=L["p_oreb"], ftp=L["ftp"],
                              and1=L["and1"], p_three_shot=L["p_three_shot"], p_common_foul=L["p_common_foul"]) for _ in range(2)]
    return M.ParamTable(sides, dq or L["duration_q"], RULES.max_possession_s(), {"source": "test"})


def test_single_class_table_is_unchanged_and_multi_class_changes_the_game():
    one = _table([0.0])
    assert one.n_classes == 1 and one.classes(np.array([1]), np.array([100.0]), np.array([9])).tolist() == [0]
    six = _table([-0.3, -0.3, 0.4, 0.4, 0.6, 0.6])
    assert six.n_classes == 6 and six.dur_knots["fga"].shape == (6, 7)
    kw = dict(rules=RULES, start=StartState(), seed=7, blocks=[0, 1, 2, 3], n_sims=4000, block_size=1000)
    a = simulate(one, kw["rules"], kw["start"], kw["seed"], kw["blocks"], kw["n_sims"], kw["block_size"])
    b = simulate(six, kw["rules"], kw["start"], kw["seed"], kw["blocks"], kw["n_sims"], kw["block_size"])
    ta, tb = np.asarray(a.acc["stats"]["ft_trips"]).sum(), np.asarray(b.acc["stats"]["ft_trips"]).sum()
    assert ta != tb and (a.home_final + a.away_final).mean() > 100 and (b.home_final + b.away_final).mean() > 100


def test_per_class_duration_quantiles():
    dq = {o: [[2, 4, 6, 8, 10]] * 3 + [[12, 14, 16, 18, 20]] * 3 for o in ("fga", "ft_trip", "turnover")}
    t = _table([0.0] * 6, dq)
    d = t.duration(np.zeros(4, np.int64), np.full(4, 0.5), np.array([0, 2, 3, 5]))
    assert d.tolist() == [6.0, 6.0, 16.0, 16.0]


def test_fit_state_from_possession_records():
    rng = np.random.default_rng(1)
    ext = []
    for i in range(6000):
        df = int(rng.integers(0, 13)); clk = float(rng.uniform(0, 1200))
        pft = 0.08 + (0.1 if df >= 7 else 0) + (0.1 if df >= 10 else 0)
        o = rng.choice(["fga", "ft_trip", "turnover"], p=[1 - pft - 0.18, pft, 0.18])
        ext.append({"def_fouls": df, "start_clock": clk, "period": 1, "outcome": o, "dur": float(rng.uniform(2, 28))})
    st = SF.fit_state(ext)
    assert len(st["delta_ft"]) == 6 and st["delta_ft"][4] > st["delta_ft"][2] > st["delta_ft"][0]      # ft_trip share rises with the bonus state
    assert all(len(q) == 6 for q in st["duration_q"].values())


def test_release_1_2_0_pins_state_and_fits_with_it():
    s = R.load("ncaab-machine-mcs1/1.2.0")
    assert s["supersedes"] == "ncaab-machine-mcs1/1.1.0" and len(s["settings"]["state_classes"]["delta_ft"]) == 6 and R.check_constants_consistent(s) == []
    assert "state_classes" not in R.load("ncaab-machine-mcs1/1.1.0")["settings"]               # earlier releases untouched
    from tests.test_v1_home_away import synth
    cs = R.fit_for_release(s, synth(np.random.default_rng(5), games=300)[0])
    assert cs.league["state"]["delta_ft"] == s["settings"]["state_classes"]["delta_ft"] and cs.version == "ncaab-estimation-1.2.0"
    t = EST.game_table(cs, "T00", "T01", RULES.max_possession_s(), neutral=False)
    assert t.n_classes == 6 and t.provenance["state_classes"].startswith("6 classes")


# ----------------------------------------------------------------- V1.3: late-by-lead classes, class FT%, canonical rules
def test_state_class_v2_mapping():
    c = M.state_class_v2([0, 0, 0, 0, 7, 10, 3], [900, 120, 40, 40, 40, 40, 40], [1, 2, 2, 2, 2, 2, 1], [0, 0, 5, -3, -20, 0, 4])
    assert c.tolist() == [0, 1, 2, 3, 5 + 4, 10 + 3, 1]     # normal; last 4:00; endgame lead; endgame trail; far (bucket 1); tied endgame (bucket 2); H1 under 60 s = late, not endgame


def test_v2_table_uses_class_specific_ftp_and_runs():
    L = M.PROVISIONAL_LEAGUE
    C = M.STATE_CLASSES_V2
    adj = np.zeros(C); adj[[2, 7, 12]] = 1.5                    # endgame-lead classes shoot much better
    sides = [M.TeamSideParams(t=np.tile([0.70, 0.14, 0.16], (C, 1)), q3=np.full(C, L["q3"]), pm=np.tile([L["p_make2"], L["p_make3"]], (C, 1)), por=L["p_oreb"],
                              ftp=L["ftp"], and1=L["and1"], p_three_shot=L["p_three_shot"], p_common_foul=L["p_common_foul"], ftp_adj=adj) for _ in range(2)]
    t = M.ParamTable(sides, L["duration_q"], RULES.max_possession_s(), {"source": "test"})
    assert t.n_classes == 15 and t.ftp_c.shape == (2, 15) and t.ftp_c[0, 2] > t.ftp_c[0, 0] + 0.1
    cls = t.classes(np.array([2]), np.array([30.0]), np.array([8]), np.array([4]))
    assert cls.tolist() == [7]
    r = simulate(t, RULES, StartState(), 3, [0, 1], 1000, 500)
    assert (r.home_final + r.away_final).mean() > 100


def test_fit_state_v2_and_release_1_3_0():
    rng = np.random.default_rng(4)
    ext = []
    for i in range(8000):
        df = int(rng.integers(0, 13)); clk = float(rng.uniform(0, 1200)); per = int(rng.integers(1, 3)); mg = int(rng.integers(-20, 21))
        eg = clk < 60 and per == 2
        pft = 0.1 + (0.2 if (eg and 0 < mg <= 8) else 0.0)
        o = rng.choice(["fga", "ft_trip", "turnover"], p=[1 - pft - 0.18, pft, 0.18])
        fa = 2 if o == "ft_trip" else 0
        ext.append({"def_fouls": df, "start_clock": clk, "period": per, "margin_off": mg, "outcome": o, "dur": float(rng.uniform(2, 28)), "fta": fa, "ftm": int(rng.binomial(fa, 0.7))})
    st = SF.fit_state(ext, scheme="v2")
    assert st["scheme"] == "v2" and len(st["delta_ft"]) == 15 and len(st["ftp_adj"]) == 15
    assert st["delta_ft"][2] > st["delta_ft"][3]                               # endgame leading-offence class has the higher trip share
    s = R.load("ncaab-machine-mcs1/1.3.0")
    assert s["settings"]["state_classes"]["scheme"] == "v2" and s["supersedes"] == "ncaab-machine-mcs1/1.1.0" and R.check_constants_consistent(s) == []
    from tests.test_v1_home_away import synth
    cs = R.fit_for_release(s, synth(np.random.default_rng(6), games=300)[0])
    assert cs.version == "ncaab-estimation-1.3.0"
    t = EST.game_table(cs, "T00", "T01", RULES.max_possession_s(), neutral=False)
    assert t.n_classes == 15


def test_active_rules_is_canonical_or_fails_loudly(monkeypatch):
    from ncaab_machine import rules as RU
    r = RU.active_rules()
    assert type(r).__name__ == "CanonicalRulesAdapter" and r.status == RU.CANONICAL
    import builtins
    real = builtins.__import__
    def broken(name, *a, **k):
        if name == "ncaab.rules":
            raise ModuleNotFoundError("no yaml")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", broken)
    monkeypatch.delenv("NCAAB_ALLOW_PROVISIONAL_RULES", raising=False)
    import pytest
    with pytest.raises(RuntimeError, match="canonical ncaab/rules adapter unavailable"):
        RU.active_rules()
    monkeypatch.setenv("NCAAB_ALLOW_PROVISIONAL_RULES", "1")
    assert RU.active_rules().status == RU.PROVISIONAL
