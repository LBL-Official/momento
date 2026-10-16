"""Chronological holdout calibration of the conditional models.

run(scope, shots, poss, holdout_frac): train on the first (1 - holdout_frac) of game dates, score the rest. Returns
log loss / Brier / reliability for the make model against league-surface-only and player-only baselines, multinomial
log loss for zone selection (vs player-only and league), and conditional-logit log loss for usage (vs player-only and
uniform). Holdout games never enter any fitted quantity, including the defensive indices.
"""
from __future__ import annotations

from ..metrics.scope import Scope
from . import data as D
from .make import MakeModel
from .selection import SelectionModel
from .usage import UsageModel


def run(scope: Scope, shots: list[dict], poss: list[dict], holdout_frac: float = 0.2, progress=None) -> dict:
    last_train, first_hold = D.split_dates(shots, 1 - holdout_frac)
    tr_s = [s for s in shots if str(s["date"]) <= last_train]
    ho_s = [s for s in shots if str(s["date"]) > last_train]
    tr_p = [p for p in poss if str(p["date"]) <= last_train]
    ho_p = [p for p in poss if str(p["date"]) > last_train]
    if progress:
        progress("defensive indices (train)")
    defidx = D.defensive_indices(scope, date_before=first_hold)
    cal: dict = {"split": {"last_train_date": last_train, "first_holdout_date": first_hold, "train_shots": len(tr_s), "holdout_shots": len(ho_s),
                           "train_poss": len(tr_p), "holdout_poss": len(ho_p)}}
    if progress:
        progress("usage (train)")
    um = UsageModel()
    um.fit(tr_p, D.player_usage_baseline(tr_p), defidx)
    cal["usage"] = um.evaluate(ho_p, defidx)
    if progress:
        progress("selection (train)")
    sm = SelectionModel()
    sm.fit(tr_s, defidx)
    cal["zone"] = sm.evaluate(ho_s, defidx)
    if progress:
        progress("make (train)")
    mm = MakeModel()
    mm.fit(tr_s, defidx)
    cal["make"] = mm.evaluate(ho_s, defidx)
    return cal
