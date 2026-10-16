"""Automated hyperparameter optimisation with chronological validation (no in-sample objective).

search(scope, budget): random search over the per-model spaces below; each candidate is fitted on the training
dates and scored on the SAME chronological holdout used by calibration.run (log loss), one model at a time so the
budget is spent where it matters. Returns the best hp per model with the score of the default configuration, so the
supervisor can see whether the search actually found anything. Optuna is not required: the spaces are small and
numpy-only; a reproducible seed makes the search deterministic.
"""
from __future__ import annotations

import time

import numpy as np

from ..metrics.scope import Scope
from ..models import data as D
from ..models.defense import DefenseModel
from ..models.features import Fatigue, PlayerBaselines
from ..models.make import MakeModel
from ..models.possession import PossessionModel
from ..models.selection import SelectionModel
from ..models.usage import UsageModel

SPACES = {
    "usage": {"lam_u": [2.0, 5.0, 10.0, 20.0], "lam_b": [0.3, 1.0, 3.0]},
    "selection": {"kappa": [30.0, 60.0, 120.0, 240.0], "lam_g": [0.5, 2.0, 8.0]},
    "make": {"lam_surface": [0.3, 1.0, 3.0], "lam_ctx": [0.5, 2.0, 8.0, 32.0], "kappa_mult": [0.5, 1.0, 2.0]},
    "possession": {"lam": [0.3, 1.0, 3.0, 10.0]},
}


def search(scope: Scope, budget_per_model: int = 6, prior: dict | None = None, prior_strength: dict | None = None, seed: int = 0, progress=None, time_limit_s: float = 1500.0) -> dict:
    say = progress or (lambda *_: None)
    t0 = time.time()
    rng = np.random.default_rng(seed)
    shots, poss = D.shots(scope), D.possessions(scope)
    last_train, first_hold = D.split_dates(shots, 0.8)
    tr_s = [s for s in shots if str(s["date"]) <= last_train]
    ho_s = [s for s in shots if str(s["date"]) > last_train]
    tr_p = [p for p in poss if str(p["date"]) <= last_train]
    ho_p = [p for p in poss if str(p["date"]) > last_train]
    dm = DefenseModel().fit(scope, date_before=first_hold).fit_online(scope, date_before=first_hold)
    base = PlayerBaselines().fit(scope, date_before=first_hold)
    fat = Fatigue(scope)
    mz = D.miss_zone_by_possession(scope)
    mv = D.made_value_by_possession(scope)
    ps = prior_strength or {"usage": 0.0, "selection": 0.0, "make": 0.0}
    lfg = float(np.mean([1.0 if s["made"] else 0.0 for s in tr_s]))

    def score(model: str, hp: dict) -> float:
        if model == "usage":
            m = UsageModel()
            m.fit(tr_p, base, dm, prior=prior, prior_strength=ps["usage"], hp=hp)
            return m.evaluate(ho_p, base, dm)["model_logloss"]
        if model == "selection":
            m = SelectionModel()
            m.fit(tr_s, base, dm, prior=prior, prior_strength=ps["selection"], hp=hp)
            return m.evaluate(ho_s, base, dm)["model_logloss"]
        if model == "make":
            m = MakeModel()
            m.league_fg = lfg
            m.fit(tr_s, dm, base, fat, prior=prior, prior_strength=ps["make"], hp=hp)
            return m.evaluate(ho_s, dm, base, fat)["full_logloss"]
        m = PossessionModel()
        m.fit(tr_p, mz, base, dm, made_value=mv, hp=hp)
        return m.evaluate(ho_p, mz, base, dm)["model_logloss"]

    result = {"scope": {"season": scope.season, "stype": scope.stype}, "split": {"train_through": last_train, "holdout_from": first_hold}, "models": {}}
    for model, space in SPACES.items():
        if time.time() - t0 > time_limit_s:
            result["models"][model] = {"skipped": "time limit"}
            continue
        say(f"search {model}")
        default_hp = {}
        trials = [{"hp": default_hp, "score": score(model, default_hp)}]
        seen = {tuple(sorted(default_hp.items()))}
        for _ in range(budget_per_model):
            hp = {k: float(rng.choice(v)) for k, v in space.items()}
            key = tuple(sorted(hp.items()))
            if key in seen:
                continue
            seen.add(key)
            trials.append({"hp": hp, "score": score(model, hp)})
            if time.time() - t0 > time_limit_s:
                break
        best = min(trials, key=lambda t: t["score"])
        result["models"][model] = {"default_score": trials[0]["score"], "best_hp": best["hp"], "best_score": best["score"], "improvement": trials[0]["score"] - best["score"], "trials": trials}
    result["seconds"] = round(time.time() - t0, 1)
    return result
