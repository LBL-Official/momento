"""Phase II models on synthetic data: coherence, honest feature construction, uncertainty fields, interface schema."""
from __future__ import annotations

import numpy as np

from stryke.metrics.distributions import credible, predictive
from stryke.models import data as D
from stryke.models.defense import DefenseModel, INDEX_KEYS
from stryke.models.features import PlayerBaselines, game_state_features
from stryke.models.make import MakeModel
from stryke.models.possession import PossessionModel
from stryke.models.selection import SelectionModel
from stryke.models.usage import UsageModel


class _Base(PlayerBaselines):
    def __init__(self, pids):
        super().__init__()
        self.league = {"usg": 0.2, "fga_per_ue": 0.76, "tov_per_ue": 0.12, "ft_per_ue": 0.12, "ast_min": 0.1, "fg3ar": 0.4, "fg3": 0.36, "rim_share": 0.29, "oreb_rate": 0.05}
        for i, p in enumerate(pids):
            self.p[p] = {"ue": 500, "min": 800, "n_shots": 300, "usg": 0.15 + 0.03 * (i % 5), "fga_per_ue": 0.76, "tov_per_ue": 0.12, "ft_per_ue": 0.12, "ast_min": 0.05 + 0.05 * (i % 3), "fg3ar": 0.4, "fg3": 0.36, "rim_share": 0.2 + 0.05 * (i % 3), "oreb_rate": 0.05}


def _dm():
    dm = DefenseModel()
    dm.league = {"rim_share": 0.29, "three_share": 0.41, "rim_fg": 0.66, "paint_fg": 0.44, "mid_fg": 0.45, "three_fg": 0.36, "tov": 0.146, "ft": 0.12, "dreb": 0.63}
    dm.kappa = {k: 300.0 for k in INDEX_KEYS}
    dm.players = {200 + i: {"team": "B", **{k: {"v": (-0.3 if (i == 0 and k in ("rim_prevent", "rim_lower")) else 0.0), "n": 500, "sd": 0.05, "obs": None} for k in INDEX_KEYS}} for i in range(6)}
    dm.teams = {"B": {k: {"v": 0.0, "n": 1000} for k in INDEX_KEYS}}
    return dm


def _data(n=4000, seed=0):
    rng = np.random.default_rng(seed)
    pids = list(range(100, 110))
    base = _Base(pids)
    shots, poss = [], []
    for i in range(n):
        five = pids[:5] if i % 2 == 0 else pids[5:]
        defl = [200, 201, 202, 203, 204] if i % 3 else [201, 202, 203, 204, 205]
        off = "-".join(str(x) for x in five)
        dk = "-".join(str(x) for x in sorted(defl))
        pid = int(rng.choice(five, p=[0.35, 0.25, 0.2, 0.1, 0.1]))
        rim_pen = 0.1 if 200 in defl else 0.0
        zone = str(rng.choice(D.ZONES, p=[0.3 - rim_pen, 0.15, 0.1 + rim_pen, 0.05, 0.1, 0.3]))
        dist = {"ra": 2.0, "paint": 8.0, "mid_short": 13.0, "mid_long": 18.0, "corner3": 22.5, "atb3": 25.0}[zone] + rng.normal(0, 1)
        p_make = 1 / (1 + np.exp(-(1.2 - 0.09 * dist + (0.4 if pid == 100 else 0.0) - (0.3 if (zone == "ra" and 200 in defl) else 0.0))))
        made = bool(rng.random() < p_make)
        outcome = str(rng.choice(["made_fg", "missed_fg", "ft_trip", "turnover"], p=[0.38, 0.33, 0.14, 0.15]))
        gid = f"g{i // 40}"
        date = f"2026-01-{1 + i // 200:02d}"
        shots.append({"gid": gid, "date": date, "pid": pid, "zone": zone, "zone11": zone, "dist": float(dist), "angle": float(rng.uniform(-80, 80)), "is3": zone in ("corner3", "atb3"), "made": made, "pts": 0,
                      "mech_class": "jump", "period": int(rng.integers(1, 5)), "clock_s": float(rng.uniform(0, 720)), "elapsed_s": float(rng.uniform(0, 2800)), "score_diff": int(rng.integers(-20, 20)),
                      "off_lineup": off, "def_lineup": dk})
        poss.append({"gid": gid, "date": date, "poss_idx": i, "off": "A", "def": "B", "off_lineup": off, "def_lineup": dk, "end_pid": pid, "period": 1, "start_s": 10.0, "end_s": 24.0,
                     "score_diff_start": 0, "outcome": outcome, "fga": 1 if outcome.endswith("fg") else 0, "fgm": 1 if outcome == "made_fg" else 0, "fta": 2 if outcome == "ft_trip" else 0, "ftm": 1, "oreb": int(rng.random() < 0.1), "pts": 2 if outcome == "made_fg" else 0})
    return base, _dm(), shots, poss


def test_usage_coherent_with_uncertainty_and_unseen_lineups():
    base, dm, shots, poss = _data()
    um = UsageModel()
    um.fit(poss[:3000], base, dm, steps=120)
    ev = um.evaluate(poss[3000:], base, dm)
    assert ev["model_logloss"] < ev["baseline_logloss"]
    pr, sd, ci = um.context_probs([100, 101, 102, 103, 104], "200-201-202-203-204", base, dm, with_sd=True)
    assert abs(sum(pr) - 1) < 1e-9 and all(s > 0 for s in sd) and all(lo <= p <= hi for p, (lo, hi) in zip(pr, ci))
    assert um.u_sd[100] > 0 and um.n_on[100] > 0
    # an unseen five still gets a coherent distribution
    pr2 = um.context_probs([100, 105, 106, 107, 108], "", base, dm)
    assert abs(sum(pr2) - 1) < 1e-9


def test_selection_responds_to_rim_protection_direction():
    base, dm, shots, poss = _data(6000)
    sm = SelectionModel()
    sm.fit(shots[:4500], base, dm, steps=80)
    from stryke.models.selection import ctx
    with_rp = sm.probs(101, ctx(101, [100, 101, 102, 103, 104], "200-201-202-203-204", 1, 600, 0, base, dm))
    without = sm.probs(101, ctx(101, [100, 101, 102, 103, 104], "201-202-203-204-205", 1, 600, 0, base, dm))
    assert abs(with_rp.sum() - 1) < 1e-9
    assert with_rp[D.ZIDX["ra"]] < without[D.ZIDX["ra"]]   # fewer rim attempts vs the rim protector
    assert (sm.share_sd(101) > 0).all()


def test_make_model_context_offsets_difficulty_and_predictive():
    base, dm, shots, poss = _data(6000)
    mm = MakeModel()
    mm.league_fg = float(np.mean([s["made"] for s in shots[:4500]]))
    mm.fit(shots[:4500], dm, base, None)
    ev = mm.evaluate(shots[4500:], dm, base, None)
    assert ev["player_logloss"] <= ev["league_logloss"] + 0.01
    p, sd = mm.predict(shots[:50], dm, base, None, "full", with_sd=True)
    assert (sd > 0).all() and (p > 0).all() and (p < 1).all()
    d = mm.difficulty(shots[:200])
    assert abs(d.mean()) < 1.5
    dec = mm.decompose([s for s in shots if s["pid"] == 100][:300], dm, base, None)
    assert abs((dec["selection"] + dec["ability"] + dec["context"] + dec["residual"]) - (dec["observed"] - dec["league_fg"])) < 1e-9
    pred = mm.predictive(100, "rim", 20, p_ctx=0.6)
    assert 0 <= pred["makes_lo"] <= pred["makes_hi"] <= 20 and 0 <= pred["p_rate_ge"]["0.5"] <= 1
    assert mm.beta_sd.shape == mm.beta.shape and mm.delta_sd.shape == mm.delta.shape


def test_possession_model_coherent_and_better_than_league():
    base, dm, shots, poss = _data(6000)
    mz = {(p["gid"], p["poss_idx"]): "ra" for p in poss}
    pm = PossessionModel()
    pm.fit(poss[:4500], mz, base, dm, steps=80)
    ev = pm.evaluate(poss[4500:], mz, base, dm)
    assert ev["model_logloss"] <= ev["league_logloss"] + 0.01
    o = pm.outcome_probs([100, 101, 102, 103, 104], "200-201-202-203-204", 1, 600, 0, base, dm)
    assert abs(sum(o.values()) - 1) < 1e-9
    assert 0 < pm.p_oreb([100, 101, 102, 103, 104], "200-201-202-203-204", "ra", base, dm) < 1
    assert pm.duration["fga"]["n"] > 0


def test_defense_online_snapshot_never_sees_own_game():
    dm = _dm()
    dm.by_game = {"g1": {"p": {200: [-0.5] + [0.0] * 8}, "t": {"B": [0.0] * 9}}}
    L_before = dm.lineup("200-201-202-203-204", "g1")
    L_final = dm.lineup("200-201-202-203-204")
    assert L_before["rim_prevent"] != L_final["rim_prevent"]
    assert abs(L_before["rim_prevent"] - (-0.5 / 5)) < 1e-9


def test_distributions_are_three_different_quantities():
    cr = credible(20, 12, 0.5, 100.0)
    pr = predictive(20, 12, 0.5, 100.0, 25)
    assert cr["lo"] < cr["mean"] < cr["hi"]
    assert pr["rate_lo"] <= cr["lo"] + 0.3 and pr["rate_hi"] >= cr["hi"] - 0.3  # predictive is wider than credible
    assert (pr["rate_hi"] - pr["rate_lo"]) > (cr["hi"] - cr["lo"])


def test_game_state_features_shape():
    assert len(game_state_features(4, 60, -3)) == 5
    assert game_state_features(4, 60, -3)[3] == 1.0
