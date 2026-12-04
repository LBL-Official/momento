"""M7-NCAAB `ncaab-m7-rf-avail-1.0.0` (transposed from machine/m7).

The source paper (Wang 2023) reports RF accuracy 0.84 with COMPLETED target-game statistics (retrospective classification, not a forecast); the NBA V1 kept
that as an unreproduced paper claim. Here only forecast-time features exist: rolling (or season-to-date) pooled FG%, FT%, 3P%, assists/game, rebounds/game
of each team over 2026-27 games dated before the game, plus - built in - the recency-weighted expected lost player value of each team.
Variants (as NBA): roll10_ha, roll10_diff, roll20_ha, std_ha; RF grid depth x min_samples_leaf selected on DEV by rolling-origin log loss (NBA flagged that
selection on validation is optimistic; same caveat). min games: roll 3 (NBA 5), std 5 (NBA 10), declared. Calibration: Platt on cross-fitted OOF
(expanding window) 2026-27 predictions, identity when fewer than 80 OOF rows; raw and calibrated both kept. p = mean of per-tree leaf probabilities.
Not modelled: margin, total, players, in-game."""
from __future__ import annotations

import numpy as np

from ncaab_machine.mm import dataset as D, stats as S, walk as W

VERSION = "ncaab-m7-rf-avail-1.0.0"
CONCEPTS = ("fg_pct", "ft_pct", "fg3_pct", "ast_pg", "reb_pg")
VARIANTS = {"roll10_ha": ("roll", 10, 3, "ha"), "roll10_diff": ("roll", 10, 3, "diff"), "roll20_ha": ("roll", 20, 3, "ha"), "std_ha": ("std", None, 5, "ha")}
GRID = [{"max_depth": d, "min_samples_leaf": l} for d in (3, 6, None) for l in (5, 10, 25)]
N_TREES = 300
OOF = {"min_train": 200, "block": 120}


def _c(b: dict) -> dict:
    return {"fg_pct": b["FG%"], "ft_pct": b["FT%"], "fg3_pct": b["3P%"], "ast_pg": b["AST"], "reb_pg": b["TRB"]}


def features(store: D.Store, g: dict, variant: str, avail: bool = True, min_games: int | None = None):
    kind, L, mg, rep = VARIANTS[variant]
    mg = mg if min_games is None else min_games
    b, info = store.game_blocks(g, (kind, L, mg))
    if b is None:
        return None, info
    h, a = _c(b["h"]), _c(b["a"])
    x = [h[c] - a[c] for c in CONCEPTS] if rep == "diff" else [h[c] for c in CONCEPTS] + [a[c] for c in CONCEPTS]
    if avail:
        av = store.avail(g)
        x += [av["lost_rec_h"], av["lost_rec_a"]]
        info["availability"] = {k: av[k] for k in ("lost_rec_h", "lost_rec_a", "n_low_p_h", "n_low_p_a")}
    return np.array(x, float), info


def build_rows(store: D.Store, games: list[dict], variant: str, avail: bool = True) -> list[dict]:
    out = []
    for g in games:
        x, _ = features(store, g, variant, avail)
        if x is not None:
            out.append({"gid": g["gid"], "date": g["date"], "x": x, "y": int(g["hs"] > g["as"])})
    return out


def rf(params: dict, seed: int):
    from sklearn.ensemble import RandomForestClassifier
    return RandomForestClassifier(n_estimators=N_TREES, max_depth=params["max_depth"], min_samples_leaf=params["min_samples_leaf"], max_features="sqrt",
                                  bootstrap=True, random_state=seed, n_jobs=1)


class Forest:
    def __init__(self, params: dict, seed: int = 0):
        self.params, self.seed = params, seed

    def fit(self, rows: list[dict], calibrate: bool = True):
        rs = sorted(rows, key=lambda r: (r["date"], r["gid"]))
        X = np.array([r["x"] for r in rs]); y = np.array([r["y"] for r in rs], int)
        self.rf = rf(self.params, self.seed).fit(X, y)
        self.train_through = rs[-1]["date"]; self.n_train = len(rs)
        self.range = (X.min(0), X.max(0))
        if not calibrate:
            self.a, self.b, self.n_oof, self.cal_status = 1.0, 0.0, 0, "NOT_CALIBRATED_SELECTION_RUN"
            return self
        fit_p = lambda tr: (lambda Xq, m=rf(self.params, self.seed).fit(np.array([r["x"] for r in tr]), np.array([r["y"] for r in tr], int)): m.predict_proba(Xq)[:, 1])
        self.a, self.b, self.n_oof, self.cal_status = W.crossfit_platt(rs, fit_p, OOF["min_train"], OOF["block"])
        return self

    def tree_probs(self, X):
        ci = list(self.rf.classes_).index(1)
        return np.vstack([t.predict_proba(X)[:, ci] for t in self.rf.estimators_])

    def predict(self, X):
        tp = self.tree_probs(X)
        raw = np.clip(tp.mean(0), S.EPS, 1 - S.EPS)
        cal = S.sigmoid(self.a * S.logit(raw) + self.b)
        out_of_range = ((X < self.range[0]) | (X > self.range[1])).sum(1)
        return {"p_raw": raw, "p": cal, "tree_sd": tp.std(0), "n_out_of_train_range": out_of_range.astype(float)}
