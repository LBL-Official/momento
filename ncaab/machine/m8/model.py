"""M8-NCAAB `ncaab-m8-refit-1.0.0` (transposed from machine/m8).

Source: Jones & Magel (2016) NBA regression of game margin / win on seven home-minus-away differences (FG%, 3P%, FT%, ORB, AST, TOV, FTA), no intercept,
percentage points for the three percentages. THESE COEFFICIENTS WERE FIT ON NBA GAMES. Applied to college they are a cross-league reference at best:
  * `published_nba_as_is` is computed and stored in `extras` but is NEVER the headline and never calibrated or averaged into it;
  * the registered forecast is a REFIT of the same equation form on 2026-27 games (OLS margin, logit win), inputs estimated pregame by one of the NBA policies
    (three_game_mean | three_game_median | three_game_weighted | season_to_date, season_to_date min 5 games, three-game min 3), policy and intercept chosen on DEV;
  * calibration caveat carried from the NBA diagnosis (m8/diagnose.py): the unconstrained logit gives extreme probabilities on noisy 3-game inputs and the
    loss is dominated by a few clipped rows. Therefore: Platt on cross-fitted OOF 2026-27 predictions (identity if < 80 OOF rows), probabilities are floored at
    [0.005, 0.995] for the headline, the raw unclipped logit is kept, and clip sensitivity (eps 1e-12..1e-3) is reported for the published-as-is branch.
Both branches (margin OLS, logit) are preserved with their disagreement flag; the primary probability is the logit branch (NBA D-M8-2). No simulation, no totals."""
from __future__ import annotations

import math
from statistics import median

import numpy as np

from ncaab_machine.mm import dataset as D, stats as S, walk as W

VERSION = "ncaab-m8-refit-1.0.0"
FEATURES = ("dFG", "d3P", "dFT", "dORB", "dAST", "dTOV", "dFTA")
MARGIN_COEF = {"dFG": 1.485, "d3P": 0.169, "dFT": 0.196, "dORB": 0.879, "dAST": 0.239, "dTOV": -0.837, "dFTA": 0.337}
LOGIT_COEF = {"dFG": 0.985, "d3P": 0.168, "dFT": 0.146, "dORB": 0.517, "dAST": 0.276, "dTOV": -0.661, "dFTA": 0.410}
POLICIES = {"three_game_mean": (3, "mean", 3), "three_game_median": (3, "median", 3), "three_game_weighted": (3, "weighted", 3), "season_to_date": (None, "mean", 5)}
OOF = {"min_train": 200, "block": 120}
P_FLOOR = 0.005


def _agg(v, how):
    if how == "mean":
        return sum(v) / len(v)
    if how == "median":
        return float(median(v))
    return (min(v) + 2 * median(v) + max(v)) / 4.0           # NBA 'weighted' = (min + 2 median + max)/4, not recency-weighted


def _gstat(r: dict) -> dict | None:
    if r["fga"] <= 0 or r["fg3a"] <= 0 or r["fta"] <= 0:
        return None
    return {"FG": 100.0 * r["fgm"] / r["fga"], "3P": 100.0 * r["fg3m"] / r["fg3a"], "FT": 100.0 * r["ftm"] / r["fta"], "ORB": r["oreb"], "AST": r["ast"],
            "TOV": r["tov"], "FTA": r["fta"]}


def team_estimate(store: D.Store, team: str, date: str, policy: str, gid: str, min_games: int | None = None):
    L, how, need = POLICIES[policy]
    need = need if min_games is None else min_games
    prior = [g for g in store.h.team_prior(team, date) if g["gid"] != gid]
    w = prior[-L:] if L else prior
    info = {"policy": policy, "n_games": len(w), "required": need}
    if len(w) < need:
        info["cold_start"] = f"{len(w)} prior 2026-27 games < {need}"
        return None, info
    gs = [_gstat(g["box"][team]) for g in w]
    if any(x is None for x in gs):
        info["cold_start"] = "undefined shooting rate in window"
        return None, info
    return {k: _agg([x[k] for x in gs], how) for k in ("FG", "3P", "FT", "ORB", "AST", "TOV", "FTA")}, info


def features(store: D.Store, g: dict, policy: str, min_games: int | None = None):
    h, hi = team_estimate(store, g["home"], g["date"], policy, g["gid"], min_games)
    a, ai = team_estimate(store, g["away"], g["date"], policy, g["gid"], min_games)
    info = {"home": hi, "away": ai, "availability_basis": "ET_date_strictly_before"}
    if h is None or a is None:
        info["cold_start"] = True
        return None, info
    return np.array([h[k] - a[k] for k in ("FG", "3P", "FT", "ORB", "AST", "TOV", "FTA")], float), info


def build_rows(store: D.Store, games: list[dict], policy: str) -> list[dict]:
    out = []
    for g in games:
        x, _ = features(store, g, policy)
        if x is not None:
            out.append({"gid": g["gid"], "date": g["date"], "x": x, "y": int(g["hs"] > g["as"]), "margin": float(g["hs"] - g["as"])})
    return out


def published_margin(x):
    return np.asarray(x) @ np.array([MARGIN_COEF[k] for k in FEATURES])


def published_logit(x):
    return np.asarray(x) @ np.array([LOGIT_COEF[k] for k in FEATURES])


def _fit_logit(X, y, icpt):
    from sklearn.linear_model import LogisticRegression
    lr = LogisticRegression(penalty=None, fit_intercept=icpt, max_iter=3000).fit(X, y)
    return lr.coef_[0], (float(lr.intercept_[0]) if icpt else 0.0)


def _fit_ols(X, m, icpt):
    A = np.c_[X, np.ones(len(X))] if icpt else X
    b = np.linalg.lstsq(A, m, rcond=None)[0]
    return (b[:-1], float(b[-1])) if icpt else (b, 0.0)


class Refit:
    def __init__(self, intercept: bool = True):
        self.icpt = intercept

    def fit(self, rows: list[dict]):
        rs = sorted(rows, key=lambda r: (r["date"], r["gid"]))
        X = np.array([r["x"] for r in rs]); y = np.array([r["y"] for r in rs], int); m = np.array([r["margin"] for r in rs])
        self.bl, self.il = _fit_logit(X, y, self.icpt); self.bm, self.im = _fit_ols(X, m, self.icpt)
        self.resid_sd = float(np.std(m - (X @ self.bm + self.im), ddof=X.shape[1] + int(self.icpt)))
        fit_p = lambda tr: (lambda Xq, c=_fit_logit(np.array([r["x"] for r in tr]), np.array([r["y"] for r in tr], int), self.icpt): S.sigmoid(Xq @ c[0] + c[1]))
        self.a, self.b, self.n_oof, self.cal_status = W.crossfit_platt(rs, fit_p, OOF["min_train"], OOF["block"])
        self.train_through = rs[-1]["date"]; self.n_train = len(rs)
        return self

    def predict(self, X):
        z = X @ self.bl + self.il
        raw = S.sigmoid(z)
        cal = np.clip(S.sigmoid(self.a * S.logit(raw) + self.b), P_FLOOR, 1 - P_FLOOR)
        mg = X @ self.bm + self.im
        pm = S.ndtr(mg / self.resid_sd)
        pz = S.sigmoid(published_logit(X)); pmg = published_margin(X)
        return {"p_raw": raw, "p": cal, "margin": mg, "p_from_margin": pm, "pub_p": pz, "pub_margin": pmg,
                "sign_disagree": ((mg > 0) != (raw > 0.5)).astype(float), "resid_sd": np.full(len(X), self.resid_sd)}
