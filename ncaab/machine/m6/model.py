"""M6-NCAAB `ncaab-m6-stack-avail-1.0.0` (transposed from machine/m6: six base learners -> MLP(50,50) meta-learner -> Platt).

Inputs (all PIT, 2026-27 only): 20 paper predictors as home-minus-away differences over the team's last 10 games (min 3, NBA used 5: college teams play
~2/week), rest days of both teams, min_prior_games, and - the owner's 'injuries built in' - the expected LOST PLAYER VALUE of each team
(recency-weighted, from participation-history p_plays; there are no injury reports). Variant `base` drops the two availability columns (ablation).
Scale-downs, declared: OOF min_train 120 / block 80 (NBA 2000 / 600; only ~800 college games qualify by 2026-11-30); KNN k=25 (NBA 50); DT min_samples_leaf 15 (NBA 50): the training set is ~1/10 the NBA size.
Learners: XGBoost (or sklearn HistGradientBoosting if xgboost cannot import - labelled), KNN, AdaBoost, GaussianNB, L2 logistic, decision tree.
Hyper-parameters are fixed provisional values, NO search (same status as NBA D-M6-5). Base-prediction spread is a disagreement diagnostic, not a CI.
Not modelled: margin, total, possessions, players, in-game."""
from __future__ import annotations

import numpy as np

from ncaab_machine.mm import dataset as D, stats as S, walk as W

VERSION = "ncaab-m6-stack-avail-1.0.0"
WINDOW = ("roll", 10, 3)
BASES = ["XGB", "KNN", "ADA", "NB", "LR", "DT"]
FEATURES_BASE = ["d" + s for s in D.STATS20] + ["rest_h", "rest_a", "nmin"]
FEATURES_AVAIL = FEATURES_BASE + ["lost_rec_h", "lost_rec_a"]
HP = {"XGB": {"n_estimators": 200, "max_depth": 3, "learning_rate": 0.05, "subsample": 0.8, "colsample_bytree": 0.8},
      "KNN": {"n_neighbors": 25}, "ADA": {"n_estimators": 100, "learning_rate": 0.5}, "LR": {"C": 1.0}, "DT": {"max_depth": 5, "min_samples_leaf": 15},
      "META_MLP": {"hidden_layer_sizes": (50, 50), "alpha": 1e-2, "max_iter": 500}, "OOF": {"min_train": 120, "block": 80}}
EPS = 1e-6
XGB_BACKEND = "xgboost"


def make_base(name: str, seed: int):
    from sklearn.ensemble import AdaBoostClassifier, HistGradientBoostingClassifier
    from sklearn.impute import SimpleImputer
    from sklearn.linear_model import LogisticRegression
    from sklearn.naive_bayes import GaussianNB
    from sklearn.neighbors import KNeighborsClassifier
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    from sklearn.tree import DecisionTreeClassifier
    global XGB_BACKEND
    imp = SimpleImputer(strategy="median")
    if name == "XGB":
        try:
            from xgboost import XGBClassifier
            h = HP["XGB"]
            return XGBClassifier(n_estimators=h["n_estimators"], max_depth=h["max_depth"], learning_rate=h["learning_rate"], subsample=h["subsample"],
                                 colsample_bytree=h["colsample_bytree"], tree_method="hist", n_jobs=1, random_state=seed, eval_metric="logloss", verbosity=0)
        except Exception:  # noqa: BLE001
            XGB_BACKEND = "sklearn_hist_gradient_boosting (xgboost import failed)"
            return HistGradientBoostingClassifier(max_iter=200, max_depth=3, learning_rate=0.05, random_state=seed)
    if name == "KNN":
        return make_pipeline(imp, StandardScaler(), KNeighborsClassifier(**HP["KNN"]))
    if name == "ADA":
        return make_pipeline(imp, AdaBoostClassifier(estimator=DecisionTreeClassifier(max_depth=1, random_state=seed), random_state=seed, **HP["ADA"]))
    if name == "NB":
        return make_pipeline(imp, GaussianNB())
    if name == "LR":
        return make_pipeline(imp, StandardScaler(), LogisticRegression(max_iter=1000, **HP["LR"]))
    if name == "DT":
        return make_pipeline(imp, DecisionTreeClassifier(random_state=seed, **HP["DT"]))
    raise ValueError(name)


def _p1(m, X):
    est = m[-1] if hasattr(m, "steps") else m
    assert list(est.classes_) == [0, 1]
    return np.clip(m.predict_proba(X)[:, 1], EPS, 1 - EPS)


class Stack:
    def __init__(self, seed: int = 0):
        self.seed = seed

    def _fit_bases(self, X, y):
        return [make_base(b, self.seed).fit(X, y) for b in BASES]

    def _z(self, bases, X):
        return np.column_stack([_p1(m, X) for m in bases])

    def _fit_meta(self, Z, y):
        from sklearn.neural_network import MLPClassifier
        h = HP["META_MLP"]
        return MLPClassifier(hidden_layer_sizes=h["hidden_layer_sizes"], alpha=h["alpha"], max_iter=h["max_iter"], random_state=self.seed).fit(Z, y)

    def fit(self, rows: list[dict]):
        rs = sorted(rows, key=lambda r: (r["date"], r["gid"]))
        X = np.array([r["x"] for r in rs]); y = np.array([r["y"] for r in rs], int)
        n = len(rs); mt, blk = HP["OOF"]["min_train"], HP["OOF"]["block"]
        self.n_train = n
        if n < mt + blk:
            raise ValueError(f"{n} training rows < stack minimum {mt + blk}")
        folds = W.oof_blocks(n, mt, blk)
        Zo, yo = [], []
        for tr, te in folds:
            Zo.append(self._z(self._fit_bases(X[tr], y[tr]), X[te])); yo.append(y[te])
        Zo = np.vstack(Zo); yo = np.concatenate(yo)
        self.n_meta = len(yo)
        # calibrator: meta fitted on the first 65% of the OOF block, Platt on the remaining 35% (chronological cross-fit), then meta refit on all OOF rows
        c = int(len(yo) * 0.65)
        self.cal_status = "IDENTITY_TOO_FEW_OOF"; self.cal = (1.0, 0.0)
        if len(yo) - c >= 80 and len(set(yo[c:])) == 2 and len(set(yo[:c])) == 2:
            m1 = self._fit_meta(Zo[:c], yo[:c])
            p1 = np.clip(m1.predict_proba(Zo[c:])[:, 1], EPS, 1 - EPS)
            self.cal = S.platt_fit(p1, yo[c:]); self.cal_status = "FITTED_ON_CROSSFIT_OOF_2026_27"; self.n_cal = len(yo) - c
        self.meta = self._fit_meta(Zo, yo)
        self.bases = self._fit_bases(X, y)
        self.train_through = rs[-1]["date"]
        return self

    def predict(self, X):
        Z = self._z(self.bases, X)
        raw = np.clip(self.meta.predict_proba(Z)[:, 1], EPS, 1 - EPS)
        cal = S.sigmoid(self.cal[0] * S.logit(raw) + self.cal[1])
        return {"p_raw": raw, "p": cal, "base_sd": Z.std(1), **{f"base_{b}": Z[:, i] for i, b in enumerate(BASES)}}


def features(store: D.Store, g: dict, avail: bool = True, min_games: int | None = None):
    b, info = store.game_blocks(g, WINDOW if min_games is None else (WINDOW[0], WINDOW[1], min_games))
    if b is None:
        return None, info
    x = list(D.diff20(b)) + [b["rest_h"], b["rest_a"], float(b["nmin"])]
    if avail:
        a = store.avail(g)
        x += [a["lost_rec_h"], a["lost_rec_a"]]
        info["availability"] = {k: a[k] for k in ("lost_rec_h", "lost_rec_a", "n_low_p_h", "n_low_p_a")}
    return np.array(x, float), info


def build_rows(store: D.Store, games: list[dict], avail: bool = True) -> list[dict]:
    rows = []
    for g in games:
        x, info = features(store, g, avail)
        if x is None:
            continue
        rows.append({"gid": g["gid"], "date": g["date"], "x": x, "y": int(g["hs"] > g["as"])})
    return rows
