"""Conditional usage: P(player j ends the possession | offensive five, defensive five, game state).

Conditional logit over the five offensive players:
    logit_j = u_j + beta . x_j(L, D, state)
    x_j = [sum of teammates' baseline usage, max teammate usage, n teammates with baseline > 0.25,
           defensive rim index, defensive three index, period >= 4, |diff| <= 5, |diff| >= 16, clock < 120 s in Q4/OT]
u_j: per-player intercepts (L2 toward 0 = league mean, lambda_u), beta: shared slopes (lambda_b). Fitted by Adam.
Baselines for calibration: uniform (0.2) and player-only (baseline usage renormalized within the five).
"""
from __future__ import annotations

import numpy as np

from . import data as D
from .fitlib import adam, multi_log_loss, softmax

LAM_U, LAM_B = 5.0, 1.0
NF = 9


def _features(poss: list[dict], base: dict[int, float], defidx: dict[int, dict]) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[int]]:
    """-> (pids (N,5) int, X (N,5,NF), y (N,) index of the ending player)"""
    N = len(poss)
    pids = np.zeros((N, 5), dtype=np.int64)
    X = np.zeros((N, 5, NF), dtype=np.float32)
    y = np.zeros(N, dtype=np.int64)
    keep = []
    for i, p in enumerate(poss):
        five = [int(q) for q in p["off_lineup"].split("-") if q]
        if len(five) != 5 or p["end_pid"] not in five:
            continue
        keep.append(i)
        b = np.array([base.get(q, 0.2) for q in five])
        rim = D.lineup_index(p["def_lineup"] or "", defidx, "rim")
        th = D.lineup_index(p["def_lineup"] or "", defidx, "three")
        per = p["period"] or 1
        diff = abs(p["score_diff_start"] or 0)
        clk_rem = (720 if per <= 4 else 300) - ((p["end_s"] or 0) - (720 * min(per - 1, 4) + 300 * max(0, per - 5)))
        late = 1.0 if (per >= 4 and clk_rem < 120) else 0.0
        for k, q in enumerate(five):
            pids[i, k] = q
            mates = np.delete(b, k)
            X[i, k] = [mates.sum(), mates.max(), float((mates > 0.25).sum()), rim, th, float(per >= 4), float(diff <= 5), float(diff >= 16), late]
        y[i] = five.index(p["end_pid"])
    keep = np.array(keep, dtype=np.int64)
    return pids[keep], X[keep], y[keep], sorted({int(x) for x in pids[keep].ravel()})


class UsageModel:
    def __init__(self):
        self.u: dict[int, float] = {}
        self.beta = np.zeros(NF)
        self.base: dict[int, float] = {}
        self.feature_names = ["mates_usage_sum", "mates_usage_max", "n_high_usage_mates", "def_rim_index", "def_three_index", "period4", "close_le5", "blowout_ge16", "late_q4"]

    def fit(self, poss: list[dict], base: dict[int, float], defidx: dict[int, dict], steps: int = 250) -> dict:
        self.base = base
        pids, X, y, plist = _features(poss, base, defidx)
        pidx = {p: i for i, p in enumerate(plist)}
        P = np.vectorize(pidx.get)(pids)
        N = len(y)
        params = {"u": np.zeros(len(plist)), "beta": np.zeros(NF)}
        Xd = X.astype(np.float64)
        onehot = np.zeros((N, 5))
        onehot[np.arange(N), y] = 1.0

        def grad(pr):
            logits = pr["u"][P] + Xd @ pr["beta"]
            pr_ = softmax(logits, 1)
            loss = -np.log(np.clip(pr_[np.arange(N), y], 1e-9, 1)).sum() + 0.5 * LAM_U * (pr["u"] ** 2).sum() + 0.5 * LAM_B * (pr["beta"] ** 2).sum()
            dl = (pr_ - onehot)
            gu = np.zeros_like(pr["u"])
            np.add.at(gu, P.ravel(), dl.ravel())
            gu += LAM_U * pr["u"]
            gb = np.einsum("nk,nkf->f", dl, Xd) + LAM_B * pr["beta"]
            return loss / N, {"u": gu / N, "beta": gb / N}
        params = adam(grad, params, steps=steps, lr=0.08)
        self.u = {p: float(params["u"][i]) for p, i in pidx.items()}
        self.beta = params["beta"]
        return {"n_poss": int(N), "n_players": len(plist)}

    def predict(self, pids: np.ndarray, X: np.ndarray) -> np.ndarray:
        u = np.array([[self.u.get(int(p), 0.0) for p in row] for row in pids])
        return softmax(u + X.astype(np.float64) @ self.beta, 1)

    def evaluate(self, poss: list[dict], defidx: dict[int, dict]) -> dict:
        pids, X, y, _ = _features(poss, self.base, defidx)
        if len(y) == 0:
            return {"n": 0}
        P = self.predict(pids, X)
        b = np.array([[self.base.get(int(p), 0.2) for p in row] for row in pids])
        Pb = b / b.sum(1, keepdims=True)
        Pu = np.full_like(P, 0.2)
        return {"n": int(len(y)), "model_logloss": multi_log_loss(P, y), "player_logloss": multi_log_loss(Pb, y), "baseline_logloss": multi_log_loss(Pu, y),
                "model_top1": float((P.argmax(1) == y).mean()), "player_top1": float((Pb.argmax(1) == y).mean())}

    def context_probs(self, five: list[int], def_lineup: str, defidx: dict[int, dict], period: int = 1, score_diff: int = 0, clock_rem: float = 720.0) -> list[float]:
        b = np.array([self.base.get(q, 0.2) for q in five])
        rim = D.lineup_index(def_lineup, defidx, "rim")
        th = D.lineup_index(def_lineup, defidx, "three")
        diff = abs(score_diff)
        late = 1.0 if (period >= 4 and clock_rem < 120) else 0.0
        X = np.zeros((1, 5, NF))
        for k in range(5):
            mates = np.delete(b, k)
            X[0, k] = [mates.sum(), mates.max(), float((mates > 0.25).sum()), rim, th, float(period >= 4), float(diff <= 5), float(diff >= 16), late]
        return [float(x) for x in self.predict(np.array([five]), X)[0]]

    def to_dict(self) -> dict:
        return {"u": {str(k): v for k, v in self.u.items()}, "beta": self.beta.tolist(), "base": {str(k): v for k, v in self.base.items()}, "features": self.feature_names}

    @classmethod
    def from_dict(cls, d: dict) -> "UsageModel":
        m = cls()
        m.u = {int(k): v for k, v in d["u"].items()}
        m.beta = np.array(d["beta"])
        m.base = {int(k): v for k, v in d["base"].items()}
        return m
