"""Team-level derivations that let EVERY model expose margin / total / pace to the live adapters (owner directive: all M x L cells runnable).

Labelled, never silent: each derived field is named in `extras.derived_fields` with its basis.
  pace   : expected team possessions per regulation (units of M1's `target_team_possessions_per_regulation`). Standard box estimate
           poss = FGA - OREB + TOV + 0.475 FTA, regulation-normalised by minutes (OT games shrunk to 40), per-team rate shrunk to the league mean with K_PACE
           pseudo-games, log-additive (league * team_h/league * team_a/league). PIT: games dated before the ET date only.
  total  : the M5 ridge total component (same PIT fit, same DEV spec) - the team-level total for models with no total of their own (M6, M7, M8).
  margin : for M6/M7 (probability-only models): the Gaussian margin consistent with p_home, mu = s * Phi^-1(p), s from the M5 DEV variance law; basis
           `probit_of_p_home`. It carries no information beyond p_home. M8 keeps its own OLS margin branch.
"""
from __future__ import annotations

import math

import numpy as np

from . import stats as S

K_PACE = 5.0
LEAGUE_FALLBACK = 68.0        # only when no 2026-27 game exists at all; flagged PACE_LEAGUE_FALLBACK


def game_poss(g: dict) -> float:
    est = []
    for t in (g["home"], g["away"]):
        b = g["box"][t]
        est.append(b["fga"] - b["oreb"] + b["tov"] + 0.475 * b["fta"])
    mins = 40.0 + 5.0 * max(int(g.get("periods", 2)) - 2, 0)
    return float(np.mean(est)) * 40.0 / mins


def expected_pace(hist, home: str, away: str, date: str) -> tuple[float, dict]:
    prior = hist.before(date)
    flags = []
    if not prior:
        return LEAGUE_FALLBACK, {"flags": ["PACE_LEAGUE_FALLBACK"], "n_home": 0, "n_away": 0, "league": LEAGUE_FALLBACK}
    lg = float(np.mean([game_poss(g) for g in prior]))
    out = {}
    for side, t in (("home", home), ("away", away)):
        gs = hist.team_prior(t, date)
        n = len(gs)
        r = (sum(game_poss(g) for g in gs) + K_PACE * lg) / (n + K_PACE)
        out[side] = (r, n)
        if n < 3:
            flags.append(f"PACE_PARTIAL_HISTORY_{side}_n{n}")
    pace = lg * (out["home"][0] / lg) * (out["away"][0] / lg)
    return float(pace), {"flags": flags, "n_home": out["home"][1], "n_away": out["away"][1], "league": lg, "basis": "box_possessions_shrunk_log_additive"}


def margin_from_p(p: float, spec) -> tuple[float, float]:
    """(mean, sd) of the Gaussian margin whose P(>0) = p under the M5 DEV variance law sd^2 = a + k*mu^2."""
    p = min(max(p, 0.005), 0.995)
    z = float(S.ndtri(p)) if hasattr(S, "ndtri") else float(__import__("scipy.special", fromlist=["ndtri"]).ndtri(p))
    mu = 0.0
    for _ in range(8):
        s = math.sqrt(max(spec.sigma_a + spec.sigma_k * mu * mu, 25.0)) if spec.sigma_k is not None else spec.sigma_g
        mu = z * s
    s = math.sqrt(max(spec.sigma_a + spec.sigma_k * mu * mu, 25.0)) if spec.sigma_k is not None else spec.sigma_g
    return float(mu), float(s)
