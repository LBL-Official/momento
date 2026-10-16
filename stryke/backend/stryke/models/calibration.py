"""Chronological holdout calibration (Phase II).

run(): train on the first (1 - holdout_frac) of game dates, score the rest. Every fitted object used for scoring —
defensive indices, player baselines, fatigue history, the three player models and the possession model — is built
from training dates only. For each prior strength in PRIOR_GRID (how much the previous competition's player
parameters count), the usage / selection / make models are refit and scored; the best strength per model is
returned so the serving fit can use it (a validated, not arbitrary, prior strength).
Also reported: unseen-lineup subset (offensive fives never seen in training), and 80% predictive-interval coverage
of per-player-game makes.
"""
from __future__ import annotations

import numpy as np

from ..metrics.scope import Scope
from . import data as D
from .defense import DefenseModel
from .features import Fatigue, PlayerBaselines
from .make import MakeModel
from .possession import PossessionModel
from .selection import SelectionModel
from .usage import UsageModel

PRIOR_GRID = (0.0, 0.5, 1.0, 2.0)


def run(scope: Scope, shots: list[dict], poss: list[dict], holdout_frac: float = 0.2, prior: dict | None = None, progress=None, hp: dict | None = None) -> dict:
    hp = hp or {}
    last_train, first_hold = D.split_dates(shots, 1 - holdout_frac)
    tr_s = [s for s in shots if str(s["date"]) <= last_train]
    ho_s = [s for s in shots if str(s["date"]) > last_train]
    tr_p = [p for p in poss if str(p["date"]) <= last_train]
    ho_p = [p for p in poss if str(p["date"]) > last_train]
    say = progress or (lambda *_: None)
    say("defence + baselines (train)")
    dm = DefenseModel().fit(scope, date_before=first_hold).fit_online(scope, date_before=first_hold)
    base = PlayerBaselines().fit(scope, date_before=first_hold)
    fat = Fatigue(scope)   # stints of every game; features only look at seconds before the event and earlier dates
    mz = D.miss_zone_by_possession(scope)
    cal: dict = {"split": {"last_train_date": last_train, "first_holdout_date": first_hold, "train_shots": len(tr_s), "holdout_shots": len(ho_s),
                           "train_poss": len(tr_p), "holdout_poss": len(ho_p)}, "prior_available": bool(prior), "by_prior_strength": {}}
    grid = PRIOR_GRID if prior else (0.0,)
    best = {"usage": (0.0, np.inf), "selection": (0.0, np.inf), "make": (0.0, np.inf)}
    for w in grid:
        say(f"usage / selection / make (train, prior strength {w})")
        um = UsageModel()
        um.fit(tr_p, base, dm, prior=prior, prior_strength=w, hp=hp.get("usage"))
        eu = um.evaluate(ho_p, base, dm)
        sm = SelectionModel()
        sm.fit(tr_s, base, dm, prior=prior, prior_strength=w, hp=hp.get("selection"))
        es = sm.evaluate(ho_s, base, dm)
        mm = MakeModel()
        mm.league_fg = float(np.mean([1.0 if s["made"] else 0.0 for s in tr_s]))
        mm.fit(tr_s, dm, base, fat, prior=prior, prior_strength=w, hp=hp.get("make"))
        em = mm.evaluate(ho_s, dm, base, fat)
        cal["by_prior_strength"][str(w)] = {"usage": eu, "zone": es, "make": {k: v for k, v in em.items() if k != "reliability"}}
        for name, ev in (("usage", eu), ("selection", es), ("make", em)):
            if ev.get("model_logloss", np.inf) < best[name][1]:
                best[name] = (w, ev["model_logloss"])
                cal[name if name != "selection" else "zone"] = ev
                if name == "make":
                    cal["make_model"] = mm
                if name == "usage":
                    cal["usage_model"] = um
    cal["best_prior_strength"] = {k: v[0] for k, v in best.items()}
    # serve levels: context slopes only if they help out of sample; otherwise player-only (intercepts) or league
    bu = cal["best_prior_strength"]["usage"]
    um0 = UsageModel()
    um0.fit(tr_p, base, dm, prior=prior, prior_strength=bu, context=False, hp=hp.get("usage"))
    cal["usage_nocontext"] = um0.evaluate(ho_p, base, dm)
    sm0 = SelectionModel()
    sm0.fit(tr_s, base, dm, prior=prior, prior_strength=cal["best_prior_strength"]["selection"], context=False, hp=hp.get("selection"))
    cal["zone_nocontext"] = sm0.evaluate(ho_s, base, dm)
    mk = cal["make"]
    make_level = min((("league", mk["league_logloss"]), ("player", mk["player_logloss"]), ("full", mk["full_logloss"])), key=lambda x: x[1])[0]
    cal["serve_levels"] = {"usage": "context" if cal["usage"]["model_logloss"] <= cal["usage_nocontext"]["model_logloss"] else "player",
                           "selection": "context" if cal["zone"]["model_logloss"] <= cal["zone_nocontext"]["model_logloss"] else "player", "make": make_level}
    say("possession outcomes (train)")
    pm = PossessionModel()
    pm.fit(tr_p, mz, base, dm, made_value=D.made_value_by_possession(scope), hp=hp.get("possession"))
    cal["possession"] = pm.evaluate(ho_p, mz, base, dm)
    cal["serve_levels"]["possession"] = "context" if cal["possession"]["model_logloss"] <= cal["possession"]["league_logloss"] else "league"
    # unseen lineups: holdout possessions whose offensive five never appeared in training
    seen = {p["off_lineup"] for p in tr_p}
    unseen = [p for p in ho_p if p["off_lineup"] not in seen]
    um_best = cal.pop("usage_model", None)
    if um_best is not None and unseen:
        cal["usage_unseen_lineups"] = um_best.evaluate(unseen, base, dm)
    # predictive-interval coverage: per player-game with >= 6 attempts, 80% beta-binomial interval from the make model
    mm_best = cal.pop("make_model", None)
    if mm_best is not None and ho_s:
        cov = _coverage(mm_best, ho_s, dm, base, fat)
        cal["make_interval_coverage"] = cov
    return cal


def _coverage(mm: MakeModel, shots: list[dict], dm, base, fat, level: float = 0.8) -> dict:
    by: dict[tuple[str, int], list[dict]] = {}
    for s in shots:
        by.setdefault((s["gid"], s["pid"]), []).append(s)
    hit = n = 0
    rng = np.random.default_rng(3)
    for key, ss in by.items():
        if len(ss) < 6:
            continue
        p, sd = mm.predict(ss, dm, base, fat, "full", with_sd=True)
        # posterior predictive: draw p per shot with its epistemic sd (clipped), then Bernoulli
        draws = []
        for _ in range(300):
            pp = np.clip(p + rng.normal(size=len(p)) * sd, 1e-3, 1 - 1e-3)
            draws.append((rng.random(len(p)) < pp).sum())
        lo, hi = np.quantile(draws, (1 - level) / 2), np.quantile(draws, 1 - (1 - level) / 2)
        made = sum(1 for s in ss if s["made"])
        hit += lo <= made <= hi
        n += 1
    return {"level": level, "n_player_games": n, "coverage": (hit / n) if n else None, "note": "nominal coverage should be close to the level; discrete counts make it slightly conservative"}
