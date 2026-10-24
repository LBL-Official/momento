"""Family 5 / Hypothesis F: adaptive follow / fade / ignore classifier on shock triggers.

Regularized logistic regressions trained leave-one-game-out (every prediction is for a game the model never saw):
P(follow round trip > 0) and P(fade round trip > 0). Trade the better side when its probability > tau, else ignore.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATS = ["p0_2", "spread", "d0.5", "d1", "d2", "imb0", "imb3", "flow2", "ofi2", "ask_depl3", "bid_build3",
         "rv1", "late60", "late300", "fav", "lad3", "lbd3", "margin_abs"]


def prep(ev: pd.DataFrame) -> pd.DataFrame:
    x = ev.copy()
    x["late60"] = (x.late_clock <= 60).astype(float)
    x["late300"] = (x.late_clock <= 300).astype(float)
    x["fav"] = (x.p0_2 >= 50).astype(float)
    x["lad3"] = np.log1p(x.ad3)
    x["lbd3"] = np.log1p(x.bd3)
    x["margin_abs"] = x.margin.abs()
    x["flow2"] = np.sign(x.flow2) * np.log1p(x.flow2.abs())
    x["ofi2"] = np.sign(x.ofi2) * np.log1p(x.ofi2.abs())
    return x


def logo_predict(x: pd.DataFrame, y: np.ndarray, C: float = 0.3) -> np.ndarray:
    X = x[FEATS].replace([np.inf, -np.inf], np.nan).fillna(0).to_numpy()
    p = np.full(len(x), np.nan)
    for g in x.game_key.unique():
        tr, te = (x.game_key != g).to_numpy(), (x.game_key == g).to_numpy()
        if len(np.unique(y[tr])) < 2:
            continue
        m = make_pipeline(StandardScaler(), LogisticRegression(C=C, max_iter=2000))
        m.fit(X[tr], y[tr])
        p[te] = m.predict_proba(X[te])[:, 1]
    return p
