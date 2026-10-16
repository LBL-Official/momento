"""Conditional make probability (expected FG%), Phase II version.

    logit P(make) = f(distance, angle, zone, mechanics, is3)                       league SURFACE (penalized logistic, hinge bases)
                  + o_j(family)  [prior from the previous competition when given]   PLAYER ability offset (empirical Bayes)
                  + delta . c                                                        CONTEXT: defensive personnel (prevent and
                                                                                     lower indices, split 2-pt / 3-pt), team defence,
                                                                                     offensive spacing & handler availability, usage
                                                                                     intensity, fatigue / workload, game state
Uncertainty: the league coefficients and context slopes get an approximate posterior sd from the inverse Hessian
of the penalized log-likelihood (delta method, diagonal); the player offset has an exact Beta posterior. These are
EPISTEMIC (parameter) uncertainties; the Bernoulli outcome is the ALEATORIC part and is reported separately.
Shot difficulty index = (league-surface expected points of this attempt - league mean expected points) / league sd,
so < 0 is harder than average; it uses the surface only (no player, no defence), so it is a pure shot-quality number.
Decomposition of a player's observed FG% vs the league average over his attempts:
    selection  = mean surface p over his attempts - league FG%         (what he shoots)
    ability    = mean(player-level p) - mean(surface p)                  (his offset)
    context    = mean(full p) - mean(player-level p)                    (defence / lineup / state on those attempts)
    residual   = observed - mean(full p)                                 (luck / unmodelled)
"""
from __future__ import annotations

import math

import numpy as np

from . import data as D
from .defense import DefenseModel, INDEX_KEYS
from .features import PlayerBaselines, Fatigue, game_state_features, STATE_FEATURE_NAMES, LINEUP_FEATURE_NAMES, FATIGUE_FEATURE_NAMES
from .fitlib import brier, log_loss, logistic_ridge, reliability, sigmoid
from ..metrics.shrink import beta_ppf, estimate_kappa

DIST_KNOTS = (2, 4, 6, 9, 12, 15, 18, 22, 24, 27)
ANG_KNOTS = (20, 45, 70)
CTX_NAMES = (["def_rim_prevent_x2", "def_rim_lower_x2", "def_paint_lower_x2", "def_mid_lower_x2", "def_three_prevent_x3", "def_three_lower_x3", "def_tov_force",
              "team_rim_lower_x2", "team_three_lower_x3"] + [f"off_{n}" for n in LINEUP_FEATURE_NAMES] + ["usage_intensity"] + FATIGUE_FEATURE_NAMES + STATE_FEATURE_NAMES)


def _basis(dist, ang, zone, mech, is3):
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


def _arrays(shots):
    dist = np.array([s["dist"] for s in shots], float)
    ang = np.array([s["angle"] if s["angle"] is not None else 0.0 for s in shots], float)
    zone = np.array([s["zone"] for s in shots])
    mech = np.array([s["mech_class"] for s in shots])
    is3 = np.array([1.0 if s["is3"] else 0.0 for s in shots])
    y = np.array([1.0 if s["made"] else 0.0 for s in shots])
    return dist, ang, zone, mech, is3, y


def _clock_rem(period, clock_s):
    return float(clock_s or 0.0)


class MakeModel:
    def __init__(self):
        self.beta = None
        self.beta_sd = None
        self.delta = None
        self.delta_sd = None
        self.delta0 = 0.0
        self.cmean = None
        self.csd = None
        self.offsets: dict[tuple[int, str], float] = {}
        self.offset_sd: dict[tuple[int, str], float] = {}
        self.kappa: dict[str, float] = {}
        self.nk: dict[tuple[int, str], tuple[int, int]] = {}
        self.diff_mean = 0.0
        self.diff_sd = 1.0
        self.prior_strength = 0.0
        self.serve_level = "full"      # which level validated best on the holdout: league | player | full
        self.mask = None               # audit ablations: multiply context features by this 0/1 vector
        self.no_location = False       # audit ablation: drop distance / angle from the surface (zone + mechanics only)

    # ------------------------------------------------------------------ context features
    def ctx(self, s: dict, dm: DefenseModel, base: PlayerBaselines, fat: Fatigue | None) -> list[float]:
        L = dm.lineup(s["def_lineup"] or "", s.get("gid"))
        is3 = 1.0 if s["is3"] else 0.0
        x2, x3 = 1.0 - is3, is3
        five = [int(q) for q in (s["off_lineup"] or "").split("-") if q]
        lf = base.lineup_features(s["pid"], five) if five else [0.0] * 7
        me = base.get(s["pid"])
        mates = [base.get(q)["usg"] for q in five if q != s["pid"]]
        intensity = me["usg"] / (me["usg"] + sum(mates)) if mates else 0.2
        f = fat.features(s["gid"], s["pid"], s["date"], s.get("elapsed_s") or 0.0) if fat else [0.0, 0.0, 0.0]
        st = game_state_features(s["period"] or 1, _clock_rem(s["period"], s["clock_s"]), s["score_diff"] or 0)
        v = ([L["rim_prevent"] * x2, L["rim_lower"] * x2, L["paint_lower"] * x2, L["mid_lower"] * x2, L["three_prevent"] * x3, L["three_lower"] * x3, L["tov_force"],
              L["team_rim_lower"] * x2, L["team_three_lower"] * x3] + lf + [intensity] + f + st)
        if self.mask is not None:
            v = [a * b for a, b in zip(v, self.mask)]
        return v

    def _B(self, shots):
        dist, ang, zone, mech, is3, _ = _arrays(shots)
        if self.no_location:
            dist, ang = np.zeros_like(dist), np.zeros_like(ang)
        return _basis(dist, ang, zone, mech, is3)

    def surface(self, shots):
        return self._B(shots) @ self.beta

    # ------------------------------------------------------------------ fit
    def fit(self, shots: list[dict], dm: DefenseModel, base: PlayerBaselines, fat: Fatigue | None = None, prior: dict | None = None, prior_strength: float = 0.0, hp: dict | None = None) -> dict:
        hp = hp or {}
        lam_s, lam_c, kappa_mult = float(hp.get("lam_surface", 1.0)), float(hp.get("lam_ctx", 2.0)), float(hp.get("kappa_mult", 1.0))
        self.hp = {"lam_surface": lam_s, "lam_ctx": lam_c, "kappa_mult": kappa_mult}
        dist, ang, zone, mech, is3, y = _arrays(shots)
        B = self._B(shots)
        self.beta = logistic_ridge(B, y, lam=lam_s)
        eta = B @ self.beta
        p = sigmoid(eta)
        W = p * (1 - p)
        H = (B * W[:, None]).T @ B + np.eye(B.shape[1]) * lam_s
        self.beta_sd = np.sqrt(np.diag(np.linalg.inv(H)))
        # difficulty scale: league expected points of each attempt
        val = np.where(is3 > 0, 3.0, 2.0)
        xp = p * val
        self.diff_mean, self.diff_sd = float(xp.mean()), float(xp.std() + 1e-9)
        fam = np.array([D.FAMILY[z] for z in zone])
        pids = np.array([s["pid"] for s in shots])
        self.offsets, self.offset_sd, self.kappa, self.nk = {}, {}, {}, {}
        self.prior_strength = prior_strength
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
            kappa = estimate_kappa(ks, ns, min_n=10) * kappa_mult
            self.kappa[f] = kappa
            for pid, k, n, pb in zip(ids, ks, ns, pbars):
                # prior mean: the surface expectation shifted by the previous competition's offset (if any), weighted
                prior_off = (prior or {}).get("make_offsets", {}).get(f"{pid}|{f}")
                if prior_off is not None and prior_strength > 0:
                    pm = sigmoid(np.log(pb / (1 - pb)) + prior_off)
                    kap = kappa + prior_strength * (prior or {}).get("make_nk", {}).get(f"{pid}|{f}", [0, 0])[0]
                    # blend prior mean between the league (kappa) and the previous-season estimate (extra strength)
                    pm = (kappa * pb + (kap - kappa) * pm) / kap
                else:
                    pm, kap = pb, kappa
                a, b = k + kap * pm, (n - k) + kap * (1 - pm)
                post = a / (a + b)
                self.offsets[(pid, f)] = float(np.log(post / (1 - post)) - np.log(pb / (1 - pb)))
                self.offset_sd[(pid, f)] = float(math.sqrt(a * b / ((a + b) ** 2 * (a + b + 1))) / max(post * (1 - post), 1e-4))
                self.nk[(pid, f)] = (int(n), int(k))
        off = eta + np.array([self.offsets.get((int(pid), f), 0.0) for pid, f in zip(pids, fam)])
        C = np.array([self.ctx(s, dm, base, fat) for s in shots])
        self.cmean, self.csd = C.mean(0), C.std(0) + 1e-9
        Cc = np.column_stack([np.ones(len(y)), (C - self.cmean) / self.csd])
        d = logistic_ridge(Cc, y, lam=lam_c, offset=off)
        pf = sigmoid(Cc @ d + off)
        Wc = pf * (1 - pf)
        Hc = (Cc * Wc[:, None]).T @ Cc + np.diag([0.0] + [lam_c] * (Cc.shape[1] - 1))
        sd = np.sqrt(np.diag(np.linalg.inv(Hc)))
        self.delta, self.delta0, self.delta_sd = d[1:], d[0], sd[1:]
        return {"n_shots": int(len(y)), "n_players": len({int(x) for x in pids}), "kappa": self.kappa, "prior_strength": prior_strength}

    # ------------------------------------------------------------------ predict
    def predict(self, shots, dm: DefenseModel, base: PlayerBaselines, fat: Fatigue | None = None, level: str = "full", with_sd: bool = False):
        if level == "serve":
            level = self.serve_level
        eta = self.surface(shots)
        fam = [D.FAMILY[s["zone"]] for s in shots]
        if level == "league":
            p = sigmoid(eta)
            if not with_sd:
                return p
            sdl = np.array([1 / math.sqrt(self.kappa.get(f, 300)) for f in fam])
            return p, p * (1 - p) * sdl
        eta = eta + np.array([self.offsets.get((int(s["pid"]), f), 0.0) for s, f in zip(shots, fam)])
        if level == "player":
            p = sigmoid(eta)
            if not with_sd:
                return p
            sdp = np.sqrt(np.array([self.offset_sd.get((int(s["pid"]), f), 1 / math.sqrt(self.kappa.get(f, 300))) ** 2 for s, f in zip(shots, fam)]))
            return p, p * (1 - p) * sdp
        C = (np.array([self.ctx(s, dm, base, fat) for s in shots]) - self.cmean) / self.csd
        z = eta + self.delta0 + C @ self.delta
        p = sigmoid(z)
        if not with_sd:
            return p
        var = np.array([self.offset_sd.get((int(s["pid"]), f), 1 / math.sqrt(self.kappa.get(f, 300))) ** 2 for s, f in zip(shots, fam)]) + (C ** 2) @ (self.delta_sd ** 2)
        return p, p * (1 - p) * np.sqrt(var)

    def difficulty(self, shots) -> np.ndarray:
        p = sigmoid(self.surface(shots))
        val = np.array([3.0 if s["is3"] else 2.0 for s in shots])
        return (p * val - self.diff_mean) / self.diff_sd

    def decompose(self, shots, dm, base, fat=None) -> dict:
        if not shots:
            return {}
        y = np.array([1.0 if s["made"] else 0.0 for s in shots])
        pl, pp, pf = self.predict(shots, dm, base, fat, "league"), self.predict(shots, dm, base, fat, "player"), self.predict(shots, dm, base, fat, "full")
        return {"n": int(len(y)), "observed": float(y.mean()), "league_fg": float(self.league_fg), "selection": float(pl.mean() - self.league_fg),
                "ability": float(pp.mean() - pl.mean()), "context": float(pf.mean() - pp.mean()), "residual": float(y.mean() - pf.mean()),
                "xfg_full": float(pf.mean()), "difficulty": float(self.difficulty(shots).mean())}

    def predictive(self, pid: int, family: str, n_future: int, p_ctx: float | None = None, level: float = 0.8) -> dict:
        """Posterior-predictive distribution of makes over n_future attempts (Beta-Binomial on the player's family
        offset posterior around p_ctx, the modelled make rate for the intended context)."""
        n, k = self.nk.get((pid, family), (0, 0))
        kappa = self.kappa.get(family, 300.0)
        pm = p_ctx if p_ctx is not None else self.league_fg
        a, b = k + kappa * pm, (n - k) + kappa * (1 - pm)
        # beta-binomial quantiles by simulation (deterministic seed)
        rng = np.random.default_rng(7)
        ps = rng.beta(a, b, size=4000)
        ks = rng.binomial(n_future, ps)
        lo, hi = (1 - level) / 2, 1 - (1 - level) / 2
        return {"n_future": n_future, "mean_rate": float(a / (a + b)), "rate_lo": beta_ppf(lo, a, b), "rate_hi": beta_ppf(hi, a, b),
                "makes_lo": int(np.quantile(ks, lo)), "makes_hi": int(np.quantile(ks, hi)), "level": level, "eff_n": int(n), "kappa": kappa,
                "p_rate_ge": {str(t): float((ks / n_future >= t).mean()) for t in (0.3, 0.4, 0.5, 0.6)}}

    def evaluate(self, shots, dm, base, fat=None) -> dict:
        if not shots:
            return {"n": 0}
        y = np.array([1.0 if s["made"] else 0.0 for s in shots])
        out = {"n": int(len(y)), "base_rate": float(y.mean())}
        for lvl in ("league", "player", "full"):
            p = self.predict(shots, dm, base, fat, lvl)
            out[f"{lvl}_logloss"], out[f"{lvl}_brier"] = log_loss(p, y), brier(p, y)
        out["model_logloss"], out["model_brier"] = out["full_logloss"], out["full_brier"]
        out["reliability"] = reliability(self.predict(shots, dm, base, fat, "full"), y)
        return out

    @property
    def league_fg(self) -> float:
        return getattr(self, "_league_fg", 0.47)

    @league_fg.setter
    def league_fg(self, v: float):
        self._league_fg = v

    def to_dict(self) -> dict:
        return {"beta": self.beta.tolist(), "beta_sd": self.beta_sd.tolist(), "delta": self.delta.tolist(), "delta_sd": self.delta_sd.tolist(), "delta0": float(self.delta0),
                "cmean": self.cmean.tolist(), "csd": self.csd.tolist(), "offsets": {f"{p}|{f}": v for (p, f), v in self.offsets.items()},
                "offset_sd": {f"{p}|{f}": v for (p, f), v in self.offset_sd.items()}, "kappa": self.kappa, "nk": {f"{p}|{f}": list(v) for (p, f), v in self.nk.items()},
                "diff_mean": self.diff_mean, "diff_sd": self.diff_sd, "league_fg": self.league_fg, "ctx_names": CTX_NAMES, "prior_strength": self.prior_strength, "serve_level": self.serve_level, "hp": getattr(self, "hp", {})}

    @classmethod
    def from_dict(cls, d: dict) -> "MakeModel":
        m = cls()
        m.beta, m.beta_sd, m.delta, m.delta_sd = (np.array(d[k]) for k in ("beta", "beta_sd", "delta", "delta_sd"))
        m.delta0, m.cmean, m.csd = d["delta0"], np.array(d["cmean"]), np.array(d["csd"])
        m.offsets = {(int(k.split("|")[0]), k.split("|")[1]): v for k, v in d["offsets"].items()}
        m.offset_sd = {(int(k.split("|")[0]), k.split("|")[1]): v for k, v in d["offset_sd"].items()}
        m.kappa = d["kappa"]
        m.nk = {(int(k.split("|")[0]), k.split("|")[1]): tuple(v) for k, v in d["nk"].items()}
        m.diff_mean, m.diff_sd, m.league_fg, m.prior_strength = d["diff_mean"], d["diff_sd"], d["league_fg"], d.get("prior_strength", 0.0)
        m.serve_level = d.get("serve_level", "full")
        return m
