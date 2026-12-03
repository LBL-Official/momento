"""p_plays for NCAAB: P(a candidate player plays in the upcoming game), point-in-time, trained on 2026-27 only.

M0  status-free base-rate table: rate by (missed-streak bucket x regular/non-regular), pooled isotonic-free (cell rate with a shrink to the pooled rate).
M1  penalised logistic regression on participation.FEATURES (L2, standardised), IRLS in numpy.
Both use ONLY rows of games dated before the prediction date. When a listing signal exists (signals.py) it overrides/conditions the table; today none does.
"""
from __future__ import annotations

import numpy as np

from .participation import FEATURES

STREAK_BUCKETS = (0, 1, 2, 4)      # streak 0, 1, 2-3, 4+


def _bucket(streak: float) -> int:
    return sum(streak >= b for b in STREAK_BUCKETS[1:])


class M0:
    def __init__(self, k: float = 20.0):
        self.k = k

    def fit(self, recs: list[dict]) -> "M0":
        cells: dict[tuple, list] = {}
        for r in recs:
            cells.setdefault((_bucket(r["missed_streak"]), int(r["reg_flag"])), []).append(r["played"])
        self.pooled = float(np.mean([r["played"] for r in recs])) if recs else 0.5
        self.rate = {c: (sum(v) + self.k * self.pooled) / (len(v) + self.k) for c, v in cells.items()}
        return self

    def predict(self, recs: list[dict]) -> np.ndarray:
        return np.array([self.rate.get((_bucket(r["missed_streak"]), int(r["reg_flag"])), self.pooled) for r in recs])


class M1:
    def __init__(self, l2: float = 5.0):
        self.l2 = l2

    def _x(self, recs):
        return np.array([[r[f] for f in FEATURES] for r in recs], float)

    def fit(self, recs: list[dict]) -> "M1":
        X = self._x(recs)
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.c_[np.ones(len(X)), (X - self.mu) / self.sd]
        y = np.array([r["played"] for r in recs], float)
        th = np.zeros(Z.shape[1]); th[0] = np.log(y.mean() / (1 - y.mean() + 1e-9) + 1e-9)
        pen = np.full(Z.shape[1], self.l2); pen[0] = 1e-6
        for _ in range(30):
            p = 1 / (1 + np.exp(-(Z @ th)))
            W = p * (1 - p) + 1e-9
            step = np.linalg.solve((Z * W[:, None]).T @ Z + np.diag(pen), Z.T @ (y - p) - pen * th)
            th += step
            if np.abs(step).max() < 1e-7:
                break
        self.th = th
        return self

    def predict(self, recs: list[dict]) -> np.ndarray:
        Z = np.c_[np.ones(len(recs)), (self._x(recs) - self.mu) / self.sd]
        return np.clip(1 / (1 + np.exp(-(Z @ self.th))), 0.001, 0.999)


def team_missing_share(recs: list[dict], p_plays: np.ndarray) -> dict:
    """Per (team, game): expected and realised share of the team's usual minutes absent. usual share = avg_min_l10 / 200.
    expected = sum share*(1-p); realised = sum share*(1-played). Realised is an ORACLE (uses the outcome): evaluation only."""
    out: dict[tuple, dict] = {}
    for r, p in zip(recs, p_plays):
        share = r["avg_min_l10"] / 200.0
        o = out.setdefault((r["team_id"], r["game_id"]), {"expected": 0.0, "realised": 0.0, "usual": 0.0, "n_regulars_expected_out": 0.0})
        o["expected"] += share * (1 - float(p)); o["realised"] += share * (1 - r["played"]); o["usual"] += share
        if r["reg_flag"]:
            o["n_regulars_expected_out"] += 1 - float(p)
    return out
