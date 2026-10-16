"""Conditional make probability (expected FG%).

    logit P(make) = f(distance, angle, zone, mechanics, is3)      league surface, penalized logistic regression
                  + o_j(family)                                   player offset, empirical Bayes per player x family
                  + delta . c                                     context slopes (fit with the rest as offset)
f uses hinge (truncated linear) bases on distance (knots 2,4,6,9,12,15,18,22,24,27 ft) and |angle| (knots 20,45,70 deg),
one-hot zone and mechanics class, is3 and dist x is3. c = [defensive rim index x (2-pt), defensive three index x (3-pt),
period >= 4, |diff| >= 16, clock < 4 s]. Player offsets: o_jf = logit((k + kappa p̄)/(n + kappa)) - logit(p̄) where p̄ is the
surface's mean prediction over his family attempts and kappa_f is estimated from the between-player spread.
Calibration baselines: league surface only; surface + player offsets (no context); full model.
"""
from __future__ import annotations

import numpy as np

from . import data as D
from .fitlib import brier, log_loss, logistic_ridge, reliability, sigmoid
from ..metrics.shrink import estimate_kappa

DIST_KNOTS = (2, 4, 6, 9, 12, 15, 18, 22, 24, 27)
ANG_KNOTS = (20, 45, 70)
NC = 5


def _basis(dist: np.ndarray, ang: np.ndarray, zone: np.ndarray, mech: np.ndarray, is3: np.ndarray) -> np.ndarray:
    cols = [np.ones_like(dist), dist / 10.0]
    for k in DIST_KNOTS:
        cols.append(np.maximum(0, dist - k) / 10.0)
    cols.append(np.abs(ang) / 90.0)
    for k in ANG_KNOTS:
        cols.append(np.maximum(0, np.abs(ang) - k) / 90.0)
    for z in D.ZONES:
        cols.append((zone == z).astype(float))
    for m in D.MECH:
        cols.append((mech == m).astype(float))
    cols.append(is3.astype(float))
    cols.append(is3 * dist / 10.0)
    return np.column_stack(cols)


def _ctx(s: dict, defidx: dict[int, dict]) -> list[float]:
    per = s["period"] or 1
    diff = abs(s["score_diff"] or 0)
    rim = D.lineup_index(s["def_lineup"] or "", defidx, "rim")
    th = D.lineup_index(s["def_lineup"] or "", defidx, "three")
    return [rim * (0.0 if s["is3"] else 1.0), th * (1.0 if s["is3"] else 0.0), float(per >= 4), float(diff >= 16), float((s["clock_s"] or 0) < 4)]


def _arrays(shots: list[dict]):
    dist = np.array([s["dist"] for s in shots], float)
    ang = np.array([s["angle"] if s["angle"] is not None else 0.0 for s in shots], float)
    zone = np.array([s["zone"] for s in shots])
    mech = np.array([s["mech_class"] for s in shots])
    is3 = np.array([1.0 if s["is3"] else 0.0 for s in shots])
    y = np.array([1.0 if s["made"] else 0.0 for s in shots])
    return dist, ang, zone, mech, is3, y


class MakeModel:
    def __init__(self):
        self.beta = None
        self.delta = np.zeros(NC)
        self.offsets: dict[tuple[int, str], float] = {}
        self.kappa: dict[str, float] = {}
        self.nk: dict[tuple[int, str], tuple[int, int]] = {}

    def surface(self, shots: list[dict]) -> np.ndarray:
        dist, ang, zone, mech, is3, _ = _arrays(shots)
        return _basis(dist, ang, zone, mech, is3) @ self.beta

    def fit(self, shots: list[dict], defidx: dict[int, dict]) -> dict:
        dist, ang, zone, mech, is3, y = _arrays(shots)
        B = _basis(dist, ang, zone, mech, is3)
        self.beta = logistic_ridge(B, y, lam=1.0)
        eta = B @ self.beta
        p = sigmoid(eta)
        fam = np.array([D.FAMILY[z] for z in zone])
        pids = np.array([s["pid"] for s in shots])
        self.offsets, self.kappa, self.nk = {}, {}, {}
        for f in D.FAMILIES:
            m = fam == f
            if m.sum() == 0:
                continue
            ks, ns, ids, pbars = [], [], [], []
            for pid in np.unique(pids[m]):
                mm = m & (pids == pid)
                ks.append(y[mm].sum())
                ns.append(mm.sum())
                ids.append(int(pid))
                pbars.append(p[mm].mean())
            ks, ns = np.array(ks), np.array(ns)
            # residual-rate spread -> kappa (method of moments on observed vs surface expectation)
            kappa = estimate_kappa(ks, ns, min_n=10)
            self.kappa[f] = kappa
            for pid, k, n, pb in zip(ids, ks, ns, pbars):
                post = (k + kappa * pb) / (n + kappa)
                self.offsets[(pid, f)] = float(np.log(post / (1 - post)) - np.log(pb / (1 - pb)))
                self.nk[(pid, f)] = (int(n), int(k))
        off = eta + np.array([self.offsets.get((int(pid), f), 0.0) for pid, f in zip(pids, fam)])
        C = np.array([_ctx(s, defidx) for s in shots])
        self.cmean = C.mean(0)
        Cc = np.column_stack([np.ones(len(y)), C - self.cmean])
        d = logistic_ridge(Cc, y, lam=2.0, offset=off)
        self.delta = d[1:]
        self.delta0 = d[0]
        return {"n_shots": int(len(y)), "n_players": len({int(x) for x in pids}), "kappa": self.kappa}

    def predict(self, shots: list[dict], defidx: dict[int, dict], level: str = "full") -> np.ndarray:
        eta = self.surface(shots)
        if level == "league":
            return sigmoid(eta)
        fam = [D.FAMILY[s["zone"]] for s in shots]
        eta = eta + np.array([self.offsets.get((int(s["pid"]), f), 0.0) for s, f in zip(shots, fam)])
        if level == "player":
            return sigmoid(eta)
        C = np.array([_ctx(s, defidx) for s in shots]) - self.cmean
        return sigmoid(eta + self.delta0 + C @ self.delta)

    def evaluate(self, shots: list[dict], defidx: dict[int, dict]) -> dict:
        if not shots:
            return {"n": 0}
        y = np.array([1.0 if s["made"] else 0.0 for s in shots])
        out = {"n": int(len(y))}
        for lvl in ("league", "player", "full"):
            p = self.predict(shots, defidx, lvl)
            out[f"{lvl}_logloss"] = log_loss(p, y)
            out[f"{lvl}_brier"] = brier(p, y)
        out["model_logloss"], out["model_brier"] = out["full_logloss"], out["full_brier"]
        out["reliability"] = reliability(self.predict(shots, defidx, "full"), y)
        out["base_rate"] = float(y.mean())
        return out

    def to_dict(self) -> dict:
        return {"beta": self.beta.tolist(), "delta": self.delta.tolist(), "delta0": float(self.delta0), "cmean": self.cmean.tolist(),
                "offsets": {f"{p}|{f}": v for (p, f), v in self.offsets.items()}, "kappa": self.kappa, "nk": {f"{p}|{f}": list(v) for (p, f), v in self.nk.items()}}

    @classmethod
    def from_dict(cls, d: dict) -> "MakeModel":
        m = cls()
        m.beta = np.array(d["beta"])
        m.delta = np.array(d["delta"])
        m.delta0 = d["delta0"]
        m.cmean = np.array(d["cmean"])
        m.offsets = {(int(k.split("|")[0]), k.split("|")[1]): v for k, v in d["offsets"].items()}
        m.kappa = d["kappa"]
        m.nk = {(int(k.split("|")[0]), k.split("|")[1]): tuple(v) for k, v in d["nk"].items()}
        return m
