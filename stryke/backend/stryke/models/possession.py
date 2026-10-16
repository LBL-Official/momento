"""Possession outcome model (Phase II section 3).

Terminal outcome of a team possession (after any continuations) is one of {fga, ft_trip, turnover}; the field-goal
result itself is the make model's job, so the outcome model stays coherent with it:
    P(outcome | offensive five, defensive five, game state) = softmax(W x + b), x = [offense composition features
    (team TOV / FT / OREB / spacing / handler), defensive lineup + team indices (tov_force, foul_give, ...), state]
Continuation: P(OREB | missed FGA) = sigmoid(c . [off oreb composition, def dreb index, team dreb, zone of the miss])
Duration: empirical seconds per possession by outcome and by the offensive lineup's pace tercile (quantiles kept).
Expected points per possession for a state (xPPP) composes usage -> selection -> make (and FT / and-one / OREB
continuation) in closed form; see service.sim_context.
All fits are penalized (L2) and evaluated on the chronological holdout against: league rates; offense-only features.
"""
from __future__ import annotations

import numpy as np

from .defense import DefenseModel, INDEX_KEYS
from .features import PlayerBaselines, game_state_features, STATE_FEATURE_NAMES, TEAM_OFF_FEATURE_NAMES
from .fitlib import adam, logistic_ridge, log_loss, brier, multi_log_loss, sigmoid, softmax

OUTCOMES = ("fga", "ft_trip", "turnover")
OIDX = {"made_fg": 0, "missed_fg": 0, "ft_trip": 1, "turnover": 2}
LAM = 1.0
ZONES = ("ra", "paint", "mid_short", "mid_long", "corner3", "atb3")


def _clock_rem(period: int, end_s: float) -> float:
    start = 720 * min(period - 1, 4) + 300 * max(0, period - 5)
    return (720 if period <= 4 else 300) - (end_s - start)


def _x(p: dict, base: PlayerBaselines, dm: DefenseModel) -> list[float]:
    five = [int(q) for q in (p["off_lineup"] or "").split("-") if q]
    off = base.team_offense_features(five)
    d = dm.features(p["def_lineup"] or "", p.get("gid"))
    st = game_state_features(p["period"] or 1, _clock_rem(p["period"] or 1, p["end_s"] or 0), p["score_diff_start"] or 0)
    return off + d + st


FEATURE_NAMES = TEAM_OFF_FEATURE_NAMES + [f"def_{k}" for k in INDEX_KEYS] + [f"team_{k}" for k in INDEX_KEYS] + STATE_FEATURE_NAMES


class PossessionModel:
    def __init__(self):
        self.W = None
        self.b = None
        self.xmean = None
        self.xsd = None
        self.oreb_beta = None
        self.oreb_names = ["intercept", "off_oreb_rate", "def_dreb", "team_dreb"] + [f"miss_{z}" for z in ZONES]
        self.duration: dict = {}
        self.league = None
        self.mask = None

    def _design(self, poss, base, dm):
        X = np.array([_x(p, base, dm) for p in poss], float)
        if self.mask is not None:
            X = X * self.mask[None, :]
        return X

    def fit(self, poss: list[dict], shots_by_poss: dict[tuple[str, int], str], base: PlayerBaselines, dm: DefenseModel, steps: int = 200, made_value: dict | None = None, hp: dict | None = None) -> dict:
        hp = hp or {}
        LAM_ = float(hp.get("lam", LAM))
        self.hp = {"lam": LAM_}
        ps = [p for p in poss if p["outcome"] in OIDX and p["off_lineup"] and p["def_lineup"]]
        # empirical points per possession by terminal outcome (and-one free throws, 3-shot trips, technicals included)
        acc: dict[str, list] = {"made_2": [], "made_3": [], "missed": [], "ft_trip": [], "turnover": []}
        for p in ps:
            o = p["outcome"]
            if o == "made_fg":
                v = (made_value or {}).get((p["gid"], p["poss_idx"]), 2)
                acc["made_3" if v == 3 else "made_2"].append(p["pts"] or 0)
            elif o == "missed_fg":
                acc["missed"].append(p["pts"] or 0)
            elif o in acc:
                acc[o].append(p["pts"] or 0)
        self.pts_by_outcome = {k: {"mean": float(np.mean(v)), "n": len(v)} for k, v in acc.items() if v}
        self.made_share_3 = (len(acc["made_3"]) / max(1, len(acc["made_2"]) + len(acc["made_3"])))
        y = np.array([OIDX[p["outcome"]] for p in ps])
        X = self._design(ps, base, dm)
        self.xmean, self.xsd = X.mean(0), X.std(0) + 1e-9
        Xs = (X - self.xmean) / self.xsd
        N, F = Xs.shape
        self.league = np.bincount(y, minlength=3) / N
        onehot = np.zeros((N, 3))
        onehot[np.arange(N), y] = 1

        def grad(pr):
            logits = Xs @ pr["W"].T + pr["b"]
            P = softmax(logits, 1)
            loss = -np.log(np.clip(P[np.arange(N), y], 1e-9, 1)).sum() + 0.5 * LAM_ * (pr["W"] ** 2).sum()
            dl = P - onehot
            return loss / N, {"W": (dl.T @ Xs + LAM_ * pr["W"]) / N, "b": dl.sum(0) / N}
        pr = adam(grad, {"W": np.zeros((3, F)), "b": np.log(self.league)}, steps=steps, lr=0.05)
        self.W, self.b = pr["W"], pr["b"]
        # continuation: P(OREB | missed FGA) on possessions with at least one missed FGA; zone of the first miss
        rows = [p for p in ps if (p["fga"] or 0) > (p["fgm"] or 0) + 0]  # had a miss (fga - fgm >= 1 ... the last may be made)
        Z, yo = [], []
        for p in rows:
            misses = (p["fga"] or 0) - (p["fgm"] or 0)
            if misses <= 0:
                continue
            five = [int(q) for q in p["off_lineup"].split("-") if q]
            off = base.team_offense_features(five)
            L = dm.lineup(p["def_lineup"], p.get("gid"))
            z = shots_by_poss.get((p["gid"], p["poss_idx"]), "ra")
            Z.append([1.0, off[2], L["dreb"], L["team_dreb"]] + [1.0 if z == zz else 0.0 for zz in ZONES])
            yo.append(1.0 if (p["oreb"] or 0) > 0 else 0.0)
        Z, yo = np.array(Z), np.array(yo)
        self.oreb_beta = logistic_ridge(Z, yo, lam=1.0)
        self.oreb_rate = float(yo.mean())
        # duration by outcome
        self.duration = {}
        for k, name in enumerate(OUTCOMES):
            d = np.array([(p["end_s"] or 0) - (p["start_s"] or 0) for p, yy in zip(ps, y) if yy == k])
            d = d[(d > 0) & (d < 40)]
            self.duration[name] = {"mean": float(d.mean()), "sd": float(d.std()), "q": [float(np.quantile(d, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)], "n": int(len(d))} if len(d) else None
        return {"n_poss": int(N), "n_oreb_rows": int(len(yo)), "league": self.league.tolist()}

    def probs(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, float)
        if self.mask is not None:
            x = x * self.mask
        xs = (x - self.xmean) / self.xsd
        return softmax((xs @ self.W.T + self.b)[None, :] if xs.ndim == 1 else xs @ self.W.T + self.b, -1)

    def league_outcome_probs(self) -> dict:
        return {k: float(v) for k, v in zip(OUTCOMES, self.league)}

    def outcome_probs(self, five: list[int], def_lineup, period: int, clock_rem: float, score_diff: int, base: PlayerBaselines, dm: DefenseModel) -> dict:
        x = base.team_offense_features(five) + dm.features(def_lineup) + game_state_features(period, clock_rem, score_diff)
        p = self.probs(np.array(x))[0]
        return {k: float(v) for k, v in zip(OUTCOMES, p)}

    def p_oreb(self, five: list[int], def_lineup, zone: str, base: PlayerBaselines, dm: DefenseModel) -> float:
        off = base.team_offense_features(five)
        L = dm.lineup(def_lineup)
        z = np.array([1.0, off[2], L["dreb"], L["team_dreb"]] + [1.0 if zone == zz else 0.0 for zz in ZONES])
        return float(sigmoid(z @ self.oreb_beta))

    def evaluate(self, poss: list[dict], shots_by_poss: dict, base: PlayerBaselines, dm: DefenseModel) -> dict:
        ps = [p for p in poss if p["outcome"] in OIDX and p["off_lineup"] and p["def_lineup"]]
        if not ps:
            return {"n": 0}
        y = np.array([OIDX[p["outcome"]] for p in ps])
        P = self.probs(self._design(ps, base, dm))
        Pl = np.tile(self.league, (len(y), 1))
        out = {"n": int(len(y)), "model_logloss": multi_log_loss(P, y), "league_logloss": multi_log_loss(Pl, y),
               "tov_brier_model": brier(P[:, 2], (y == 2).astype(float)), "tov_brier_league": brier(Pl[:, 2], (y == 2).astype(float))}
        Z, yo = [], []
        for p in ps:
            if ((p["fga"] or 0) - (p["fgm"] or 0)) <= 0:
                continue
            five = [int(q) for q in p["off_lineup"].split("-") if q]
            off = base.team_offense_features(five)
            L = dm.lineup(p["def_lineup"])
            z = shots_by_poss.get((p["gid"], p["poss_idx"]), "ra")
            Z.append([1.0, off[2], L["dreb"], L["team_dreb"]] + [1.0 if z == zz else 0.0 for zz in ZONES])
            yo.append(1.0 if (p["oreb"] or 0) > 0 else 0.0)
        if yo:
            Z, yo = np.array(Z), np.array(yo)
            po = sigmoid(Z @ self.oreb_beta)
            out.update(oreb_n=int(len(yo)), oreb_logloss_model=log_loss(po, yo), oreb_logloss_league=log_loss(np.full(len(yo), self.oreb_rate), yo), oreb_base_rate=float(yo.mean()))
        return out

    def to_dict(self) -> dict:
        return {"W": self.W.tolist(), "b": self.b.tolist(), "xmean": self.xmean.tolist(), "xsd": self.xsd.tolist(), "oreb_beta": self.oreb_beta.tolist(),
                "oreb_rate": self.oreb_rate, "duration": self.duration, "league": self.league.tolist(), "features": FEATURE_NAMES, "oreb_features": self.oreb_names,
                "pts_by_outcome": self.pts_by_outcome, "made_share_3": self.made_share_3, "hp": getattr(self, "hp", {})}

    @classmethod
    def from_dict(cls, d: dict) -> "PossessionModel":
        m = cls()
        m.W, m.b, m.xmean, m.xsd = (np.array(d[k]) for k in ("W", "b", "xmean", "xsd"))
        m.oreb_beta, m.oreb_rate, m.duration, m.league = np.array(d["oreb_beta"]), d["oreb_rate"], d["duration"], np.array(d["league"])
        m.pts_by_outcome, m.made_share_3 = d.get("pts_by_outcome", {}), d.get("made_share_3", 0.33)
        return m
