"""Conditional shot selection: P(primary zone | player, context).

Two stages, both documented:
  1. Player-zone intercepts a_jz = log of the Dirichlet-multinomial posterior mean of his zone shares
     (prior = league zone distribution x kappa, kappa = 60 attempts).
  2. Shared context slopes gamma (6 zones x F) by penalized multinomial logistic regression with the intercepts as
     fixed offsets. Features: defensive rim index, defensive three index, period >= 4, |diff| <= 5, |diff| >= 16,
     last 30 s of a period (game-clock proxy; the shot clock is not in the feed).
"""
from __future__ import annotations

import numpy as np

from . import data as D
from .fitlib import adam, multi_log_loss, softmax

KAPPA = 60.0
LAM_G = 2.0
NF = 6


def _ctx(s: dict, defidx: dict[int, dict]) -> list[float]:
    per = s["period"] or 1
    diff = abs(s["score_diff"] or 0)
    return [D.lineup_index(s["def_lineup"] or "", defidx, "rim"), D.lineup_index(s["def_lineup"] or "", defidx, "three"),
            float(per >= 4), float(diff <= 5), float(diff >= 16), float((s["clock_s"] or 0) < 30)]


class SelectionModel:
    def __init__(self):
        self.league = np.full(6, 1 / 6)
        self.counts: dict[int, np.ndarray] = {}
        self.gamma = np.zeros((6, NF))

    def intercepts(self, pid: int) -> np.ndarray:
        c = self.counts.get(pid, np.zeros(6))
        post = (c + KAPPA * self.league) / (c.sum() + KAPPA)
        return np.log(post)

    def fit(self, shots: list[dict], defidx: dict[int, dict], steps: int = 200) -> dict:
        zs = np.array([D.ZIDX[s["zone"]] for s in shots])
        self.league = np.bincount(zs, minlength=6) / max(1, len(zs))
        self.counts = {}
        for s, z in zip(shots, zs):
            self.counts.setdefault(s["pid"], np.zeros(6))[z] += 1
        A = np.array([self.intercepts(s["pid"]) for s in shots])
        X = np.array([_ctx(s, defidx) for s in shots])
        X = X - X.mean(0)
        self.xmean = np.array([_ctx(s, defidx) for s in shots]).mean(0)
        N = len(zs)
        onehot = np.zeros((N, 6))
        onehot[np.arange(N), zs] = 1.0

        def grad(pr):
            logits = A + X @ pr["gamma"].T
            P = softmax(logits, 1)
            loss = -np.log(np.clip(P[np.arange(N), zs], 1e-9, 1)).sum() + 0.5 * LAM_G * (pr["gamma"] ** 2).sum()
            dl = P - onehot
            g = dl.T @ X + LAM_G * pr["gamma"]
            return loss / N, {"gamma": g / N}
        params = adam(grad, {"gamma": np.zeros((6, NF))}, steps=steps, lr=0.05)
        self.gamma = params["gamma"]
        return {"n_shots": int(N), "n_players": len(self.counts)}

    def probs(self, pid: int, ctx: list[float] | None = None) -> np.ndarray:
        a = self.intercepts(pid)
        if ctx is None:
            return softmax(a[None, :], 1)[0]
        x = np.array(ctx) - self.xmean
        return softmax((a + self.gamma @ x)[None, :], 1)[0]

    def evaluate(self, shots: list[dict], defidx: dict[int, dict]) -> dict:
        if not shots:
            return {"n": 0}
        zs = np.array([D.ZIDX[s["zone"]] for s in shots])
        P = np.array([self.probs(s["pid"], _ctx(s, defidx)) for s in shots])
        Pp = np.array([self.probs(s["pid"]) for s in shots])
        Pl = np.tile(self.league, (len(zs), 1))
        return {"n": int(len(zs)), "model_logloss": multi_log_loss(P, zs), "player_logloss": multi_log_loss(Pp, zs), "league_logloss": multi_log_loss(Pl, zs)}

    def to_dict(self) -> dict:
        return {"league": self.league.tolist(), "counts": {str(k): v.tolist() for k, v in self.counts.items()}, "gamma": self.gamma.tolist(), "xmean": self.xmean.tolist()}

    @classmethod
    def from_dict(cls, d: dict) -> "SelectionModel":
        m = cls()
        m.league = np.array(d["league"])
        m.counts = {int(k): np.array(v) for k, v in d["counts"].items()}
        m.gamma = np.array(d["gamma"])
        m.xmean = np.array(d["xmean"])
        return m
