"""Conditional shot selection, Phase II: P(primary zone | player, offensive five, defensive five, game state).

Stage 1: player-zone intercepts a_jz = log Dirichlet-multinomial posterior of his zone shares; prior = league zone
         distribution x kappa, plus (optionally) the previous competition's counts x prior_strength as pseudo-counts.
Stage 2: shared context slopes gamma (6 x F) by penalized multinomial logistic regression with the intercepts fixed:
         F = defensive PREVENT indices (rim, three) and team versions, defensive LOWER indices (rim, three),
         teammate spacing / handler / rim share, usage intensity, game state. Interaction: own rim share x rim_prevent.
Within-zone distance: the empirical distance distribution of the player's attempts per zone (quantiles), kept as the
continuous location layer on top of the zone class.
Uncertainty: Dirichlet posterior sd per zone share (epistemic); gamma sd from the Hessian diagonal.
"""
from __future__ import annotations

import numpy as np

from . import data as D
from .defense import DefenseModel
from .features import PlayerBaselines, game_state_features, STATE_FEATURE_NAMES
from .fitlib import adam, multi_log_loss, softmax

KAPPA = 60.0
LAM_G = 2.0
FEATURE_NAMES = ["def_rim_prevent", "def_three_prevent", "team_rim_prevent", "team_three_prevent", "def_rim_lower", "def_three_lower", "mates_spacing",
                 "best_handler", "mates_rim_share", "usage_intensity"] + STATE_FEATURE_NAMES + ["own_rim_x_rim_prevent"]
NF = len(FEATURE_NAMES)


def ctx(pid: int, five: list[int], def_lineup, period: int, clock_rem: float, score_diff: int, base: PlayerBaselines, dm: DefenseModel, gid: str | None = None) -> list[float]:
    L = dm.lineup(def_lineup or "", gid)
    lf = base.lineup_features(pid, five) if five else [0.0] * 7
    me = base.get(pid)
    mates = [base.get(q)["usg"] for q in five if q != pid]
    intensity = me["usg"] / (me["usg"] + sum(mates)) if mates else 0.2
    return [L["rim_prevent"], L["three_prevent"], L["team_rim_prevent"], L["team_three_prevent"], L["rim_lower"], L["three_lower"], lf[4], lf[3], lf[5], intensity] \
        + game_state_features(period, clock_rem, score_diff) + [me["rim_share"] * L["rim_prevent"]]


def _shot_ctx(s, base, dm):
    five = [int(q) for q in (s["off_lineup"] or "").split("-") if q]
    return ctx(s["pid"], five, s["def_lineup"], s["period"] or 1, float(s["clock_s"] or 0), s["score_diff"] or 0, base, dm, s.get("gid"))


class SelectionModel:
    def __init__(self):
        self.league = np.full(6, 1 / 6)
        self.counts: dict[int, np.ndarray] = {}
        self.prior_counts: dict[int, np.ndarray] = {}
        self.gamma = np.zeros((6, NF))
        self.gamma_sd = np.zeros((6, NF))
        self.xmean = np.zeros(NF)
        self.xsd = np.ones(NF)
        self.dist_q: dict[tuple[int, str], list[float]] = {}
        self.prior_strength = 0.0
        self.mask = None

    def intercepts(self, pid: int) -> np.ndarray:
        c = self.counts.get(pid, np.zeros(6)) + self.prior_counts.get(pid, np.zeros(6))
        k = getattr(self, "kappa", KAPPA)
        post = (c + k * self.league) / (c.sum() + k)
        return np.log(post)

    def share_sd(self, pid: int) -> np.ndarray:
        c = self.counts.get(pid, np.zeros(6)) + self.prior_counts.get(pid, np.zeros(6))
        a = c + getattr(self, "kappa", KAPPA) * self.league
        a0 = a.sum()
        return np.sqrt(a * (a0 - a) / (a0 ** 2 * (a0 + 1)))

    def fit(self, shots, base: PlayerBaselines, dm: DefenseModel, prior: dict | None = None, prior_strength: float = 0.0, steps: int = 200, context: bool = True, hp: dict | None = None) -> dict:
        self.context = context
        hp = hp or {}
        self.kappa = float(hp.get("kappa", KAPPA))
        LAM_G_ = float(hp.get("lam_g", LAM_G))
        self.hp = {"kappa": self.kappa, "lam_g": LAM_G_}
        zs = np.array([D.ZIDX[s["zone"]] for s in shots])
        self.league = np.bincount(zs, minlength=6) / max(1, len(zs))
        self.counts, self.prior_counts, self.dist_q = {}, {}, {}
        self.prior_strength = prior_strength
        by_dist: dict[tuple[int, str], list[float]] = {}
        for s, z in zip(shots, zs):
            self.counts.setdefault(s["pid"], np.zeros(6))[z] += 1
            by_dist.setdefault((s["pid"], s["zone"]), []).append(s["dist"])
        if prior and prior_strength > 0:
            for k, v in prior.get("sel_counts", {}).items():
                self.prior_counts[int(k)] = np.array(v) * prior_strength
        for k, v in by_dist.items():
            if len(v) >= 5:
                self.dist_q[k] = [float(np.quantile(v, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)]
        A = np.array([self.intercepts(s["pid"]) for s in shots])
        X = np.array([_shot_ctx(s, base, dm) for s in shots])
        if self.mask is not None:
            X = X * self.mask[None, :]
        self.xmean, self.xsd = X.mean(0), X.std(0) + 1e-9
        Xs = (X - self.xmean) / self.xsd
        N = len(zs)
        onehot = np.zeros((N, 6))
        onehot[np.arange(N), zs] = 1.0

        def grad(pr):
            P = softmax(A + Xs @ pr["gamma"].T, 1)
            loss = -np.log(np.clip(P[np.arange(N), zs], 1e-9, 1)).sum() + 0.5 * LAM_G_ * (pr["gamma"] ** 2).sum()
            return loss / N, {"gamma": ((P - onehot).T @ Xs + LAM_G_ * pr["gamma"]) / N}
        self.gamma = adam(grad, {"gamma": np.zeros((6, NF))}, steps=steps, lr=0.05)["gamma"] if context else np.zeros((6, NF))
        P = softmax(A + Xs @ self.gamma.T, 1)
        W = P * (1 - P)
        self.gamma_sd = 1 / np.sqrt(W.T @ (Xs ** 2) + LAM_G_)
        return {"n_shots": int(N), "n_players": len(self.counts), "prior_strength": prior_strength, "context": context}

    def probs(self, pid: int, x: list[float] | None = None) -> np.ndarray:
        a = self.intercepts(pid)
        if x is None:
            return softmax(a[None, :], 1)[0]
        xv = np.array(x) * (self.mask if self.mask is not None else 1.0)
        xs = (xv - self.xmean) / self.xsd
        return softmax((a + self.gamma @ xs)[None, :], 1)[0]

    def evaluate(self, shots, base, dm) -> dict:
        if not shots:
            return {"n": 0}
        zs = np.array([D.ZIDX[s["zone"]] for s in shots])
        P = np.array([self.probs(s["pid"], _shot_ctx(s, base, dm)) for s in shots])
        Pp = np.array([self.probs(s["pid"]) for s in shots])
        Pl = np.tile(self.league, (len(zs), 1))
        return {"n": int(len(zs)), "model_logloss": multi_log_loss(P, zs), "player_logloss": multi_log_loss(Pp, zs), "league_logloss": multi_log_loss(Pl, zs)}

    def to_dict(self) -> dict:
        return {"league": self.league.tolist(), "counts": {str(k): v.tolist() for k, v in self.counts.items()}, "prior_counts": {str(k): v.tolist() for k, v in self.prior_counts.items()},
                "gamma": self.gamma.tolist(), "gamma_sd": self.gamma_sd.tolist(), "xmean": self.xmean.tolist(), "xsd": self.xsd.tolist(),
                "dist_q": {f"{p}|{z}": v for (p, z), v in self.dist_q.items()}, "features": FEATURE_NAMES, "prior_strength": self.prior_strength, "context": getattr(self, "context", True), "hp": getattr(self, "hp", {}), "kappa": getattr(self, "kappa", KAPPA)}

    @classmethod
    def from_dict(cls, d: dict) -> "SelectionModel":
        m = cls()
        m.league = np.array(d["league"])
        m.counts = {int(k): np.array(v) for k, v in d["counts"].items()}
        m.prior_counts = {int(k): np.array(v) for k, v in d.get("prior_counts", {}).items()}
        m.gamma, m.gamma_sd, m.xmean, m.xsd = (np.array(d[k]) for k in ("gamma", "gamma_sd", "xmean", "xsd"))
        m.dist_q = {(int(k.split("|")[0]), k.split("|")[1]): v for k, v in d.get("dist_q", {}).items()}
        m.prior_strength = d.get("prior_strength", 0.0)
        m.context = d.get("context", True)
        m.kappa = d.get("kappa", KAPPA)
        return m
