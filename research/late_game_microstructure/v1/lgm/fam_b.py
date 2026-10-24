"""Hypothesis B: does order-book pressure predict near-term repricing independently of the recent price change?

OLS of the forward composite-mid change on standardized book-pressure features with and without past price
changes, HOME orientation only (the AWAY view is its exact mirror), game-clustered standard errors, by regime.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

FEATS = ["imb0", "imb3", "imb10", "micro_dev", "flow2", "ofi2", "ask_depl3", "bid_build3"]
PAST = ["d1", "d5"]
REGIMES = {"Q1-Q3": lambda p: p.period <= 3, "Q4>2m": lambda p: (p.period >= 4) & (p.late_clock > 120),
           "last2m": lambda p: p.late_clock <= 120}


def fit(p: pd.DataFrame, y: str, xs: list[str]):
    d = p[[y, "game_key"] + xs].replace([np.inf, -np.inf], np.nan).dropna()
    X = d[xs]
    X = (X - X.mean()) / X.std(ddof=0).replace(0, 1)
    X = sm.add_constant(X)
    r = sm.OLS(d[y], X).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(d.game_key)[0]})
    return r, len(d)


def run(panel: pd.DataFrame, horizons=(1, 2, 5, 10)) -> pd.DataFrame:
    h = panel[(panel.side == "home") & panel.mid.between(3, 97) & (panel.spread <= 3)].copy()
    h["ofi2"] = np.sign(h.ofi2) * np.log1p(h.ofi2.abs())
    h["flow2"] = np.sign(h.flow2) * np.log1p(h.flow2.abs())
    rows = []
    for rn, rf in REGIMES.items():
        x = h[rf(h)]
        for H in horizons:
            for model, xs in (("book_only", FEATS), ("book+past", FEATS + PAST), ("past_only", PAST)):
                r, n = fit(x, f"fm{H}", xs)
                for v in xs:
                    rows.append({"regime": rn, "H": H, "model": model, "feature": v, "coef_c_per_sd": r.params[v],
                                 "t": r.tvalues[v], "p": r.pvalues[v], "n": n, "games": x.game_key.nunique(),
                                 "r2": r.rsquared})
    return pd.DataFrame(rows)
