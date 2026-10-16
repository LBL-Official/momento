"""Conditional usage, Phase II: P(player j ends the possession | offensive five, defensive five, game state).

Conditional logit over the five: logit_j = u_j + beta . x_j
  x_j = teammate composition (sum / max of teammates' baseline usage, number of high-usage teammates, best handler
        AST/min, spacing, rim share, oreb rate)  -> learned interactions between a player's involvement and who is
        with him, instead of a fixed subtraction;
        defensive personnel (tov_force, foul_give, rim_prevent, three_prevent) and team defence;
        game state (period 4, close, blowout, late, last 30 s);
        role interactions: j's own baseline usage x best-handler-on-court, j's rim share x defensive rim_prevent.
  u_j: per-player intercepts with L2 toward 0 (hierarchical: the league mean); when a prior from the previous
       competition is given, L2 toward prior_strength-weighted previous u_j instead.
Uncertainty: sd of u_j from the diagonal of the inverse Hessian of the penalized likelihood (epistemic).
Effective sample size per player = possessions on court in training.
"""
from __future__ import annotations

import numpy as np

from .defense import DefenseModel
from .features import PlayerBaselines, game_state_features, LINEUP_FEATURE_NAMES, STATE_FEATURE_NAMES
from .fitlib import adam, multi_log_loss, softmax

LAM_U, LAM_B = 5.0, 1.0
FEATURE_NAMES = LINEUP_FEATURE_NAMES + ["def_tov_force", "def_foul_give", "def_rim_prevent", "def_three_prevent", "team_tov_force"] + STATE_FEATURE_NAMES + ["own_usg_x_handler", "own_rim_x_rim_prevent"]
NF = len(FEATURE_NAMES)


def _clock_rem(period, end_s):
    start = 720 * min(period - 1, 4) + 300 * max(0, period - 5)
    return (720 if period <= 4 else 300) - (end_s - start)


def row_features(five: list[int], def_lineup, period: int, clock_rem: float, score_diff: int, base: PlayerBaselines, dm: DefenseModel, gid: str | None = None) -> np.ndarray:
    L = dm.lineup(def_lineup or "", gid)
    st = game_state_features(period, clock_rem, score_diff)
    X = np.zeros((5, NF))
    for k, q in enumerate(five):
        lf = base.lineup_features(q, five)
        me = base.get(q)
        X[k] = lf + [L["tov_force"], L["foul_give"], L["rim_prevent"], L["three_prevent"], L["team_tov_force"]] + st + [me["usg"] * lf[3], me["rim_share"] * L["rim_prevent"]]
    return X


class UsageModel:
    def __init__(self):
        self.u: dict[int, float] = {}
        self.u_sd: dict[int, float] = {}
        self.n_on: dict[int, int] = {}
        self.beta = np.zeros(NF)
        self.beta_sd = np.zeros(NF)
        self.xmean = np.zeros(NF)
        self.xsd = np.ones(NF)
        self.feature_names = FEATURE_NAMES
        self.prior_strength = 0.0
        self.mask = None

    def _build(self, poss, base, dm):
        rows, pids, ys = [], [], []
        mask = self.mask
        for p in poss:
            five = [int(q) for q in (p["off_lineup"] or "").split("-") if q]
            if len(five) != 5 or p["end_pid"] not in five:
                continue
            per = p["period"] or 1
            rf = row_features(five, p["def_lineup"], per, _clock_rem(per, p["end_s"] or 0), p["score_diff_start"] or 0, base, dm, p.get("gid"))
            rows.append(rf * mask[None, :] if mask is not None else rf)
            pids.append(five)
            ys.append(five.index(p["end_pid"]))
        return np.array(rows), np.array(pids, dtype=np.int64), np.array(ys, dtype=np.int64)

    def fit(self, poss, base: PlayerBaselines, dm: DefenseModel, prior: dict | None = None, prior_strength: float = 0.0, steps: int = 250, context: bool = True, hp: dict | None = None) -> dict:
        self.context = context
        hp = hp or {}
        LAM_U_, LAM_B_ = float(hp.get("lam_u", LAM_U)), float(hp.get("lam_b", LAM_B))
        self.hp = {"lam_u": LAM_U_, "lam_b": LAM_B_}
        X, pids, y = self._build(poss, base, dm)
        N = len(y)
        self.xmean, self.xsd = X.reshape(-1, NF).mean(0), X.reshape(-1, NF).std(0) + 1e-9
        Xs = (X - self.xmean) / self.xsd
        plist = sorted({int(x) for x in pids.ravel()})
        pidx = {p: i for i, p in enumerate(plist)}
        P = np.vectorize(pidx.get)(pids)
        prior_u = np.zeros(len(plist))
        self.prior_strength = prior_strength
        if prior and prior_strength > 0:
            for p, i in pidx.items():
                prior_u[i] = prior.get("usage_u", {}).get(str(p), 0.0)
        lam_u = LAM_U_ * (1 + prior_strength)
        onehot = np.zeros((N, 5))
        onehot[np.arange(N), y] = 1.0

        def grad(pr):
            logits = pr["u"][P] + Xs @ pr["beta"]
            Pr = softmax(logits, 1)
            loss = -np.log(np.clip(Pr[np.arange(N), y], 1e-9, 1)).sum() + 0.5 * lam_u * ((pr["u"] - prior_u * prior_strength / (1 + prior_strength)) ** 2).sum() + 0.5 * LAM_B_ * (pr["beta"] ** 2).sum()
            dl = Pr - onehot
            gu = np.zeros_like(pr["u"])
            np.add.at(gu, P.ravel(), dl.ravel())
            gu += lam_u * (pr["u"] - prior_u * prior_strength / (1 + prior_strength))
            gb = (np.einsum("nk,nkf->f", dl, Xs) + LAM_B_ * pr["beta"]) if self.context else np.zeros(NF)
            return loss / N, {"u": gu / N, "beta": gb / N}
        pr = adam(grad, {"u": prior_u * prior_strength / (1 + prior_strength), "beta": np.zeros(NF)}, steps=steps, lr=0.08)
        self.u = {p: float(pr["u"][i]) for p, i in pidx.items()}
        self.beta = pr["beta"]
        # Hessian diagonals for sd (u: sum of p(1-p) over appearances + lam; beta: sum over rows)
        logits = pr["u"][P] + Xs @ pr["beta"]
        Pr = softmax(logits, 1)
        W = Pr * (1 - Pr)
        hu = np.zeros(len(plist))
        np.add.at(hu, P.ravel(), W.ravel())
        self.u_sd = {p: float(1 / np.sqrt(hu[i] + lam_u)) for p, i in pidx.items()}
        self.n_on = {}
        cnt = np.zeros(len(plist))
        np.add.at(cnt, P.ravel(), 1)
        self.n_on = {p: int(cnt[i]) for p, i in pidx.items()}
        hb = np.einsum("nk,nkf->f", W, Xs ** 2) + LAM_B_
        self.beta_sd = 1 / np.sqrt(hb)
        return {"n_poss": int(N), "n_players": len(plist), "prior_strength": prior_strength, "context": context}

    def predict_rows(self, pids: np.ndarray, X: np.ndarray) -> np.ndarray:
        u = np.array([[self.u.get(int(p), 0.0) for p in row] for row in pids])
        return softmax(u + ((X - self.xmean) / self.xsd) @ self.beta, 1)

    def evaluate(self, poss, base, dm) -> dict:
        X, pids, y = self._build(poss, base, dm)
        if len(y) == 0:
            return {"n": 0}
        P = self.predict_rows(pids, X)
        b = np.array([[base.get(int(p))["usg"] for p in row] for row in pids])
        Pb = b / b.sum(1, keepdims=True)
        return {"n": int(len(y)), "model_logloss": multi_log_loss(P, y), "player_logloss": multi_log_loss(Pb, y), "baseline_logloss": multi_log_loss(np.full_like(P, 0.2), y),
                "model_top1": float((P.argmax(1) == y).mean()), "player_top1": float((Pb.argmax(1) == y).mean())}

    def context_probs(self, five: list[int], def_lineup, base, dm, period=1, score_diff=0, clock_rem=720.0, with_sd=False):
        X = row_features(five, def_lineup, period, clock_rem, score_diff, base, dm)
        P = self.predict_rows(np.array([five]), X[None, :, :])[0]
        if not with_sd:
            return [float(x) for x in P]
        # sd via sampling the intercepts (epistemic)
        rng = np.random.default_rng(11)
        us = np.array([self.u.get(q, 0.0) for q in five])
        sds = np.array([self.u_sd.get(q, 1 / np.sqrt(LAM_U)) for q in five])
        Xs = (X - self.xmean) / self.xsd
        samples = softmax(us[None, :] + rng.normal(size=(400, 5)) * sds[None, :] + (Xs @ self.beta)[None, :], 1)
        return [float(x) for x in P], [float(x) for x in samples.std(0)], [[float(a), float(b)] for a, b in zip(np.quantile(samples, 0.025, 0), np.quantile(samples, 0.975, 0))]

    def to_dict(self) -> dict:
        return {"u": {str(k): v for k, v in self.u.items()}, "u_sd": {str(k): v for k, v in self.u_sd.items()}, "n_on": {str(k): v for k, v in self.n_on.items()},
                "beta": self.beta.tolist(), "beta_sd": self.beta_sd.tolist(), "xmean": self.xmean.tolist(), "xsd": self.xsd.tolist(), "features": self.feature_names,
                "prior_strength": self.prior_strength, "context": getattr(self, "context", True), "hp": getattr(self, "hp", {})}

    @classmethod
    def from_dict(cls, d: dict) -> "UsageModel":
        m = cls()
        m.u = {int(k): v for k, v in d["u"].items()}
        m.u_sd = {int(k): v for k, v in d.get("u_sd", {}).items()}
        m.n_on = {int(k): v for k, v in d.get("n_on", {}).items()}
        m.beta, m.beta_sd, m.xmean, m.xsd = (np.array(d[k]) for k in ("beta", "beta_sd", "xmean", "xsd"))
        m.prior_strength = d.get("prior_strength", 0.0)
        m.context = d.get("context", True)
        return m
