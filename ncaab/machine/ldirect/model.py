"""Ridge regression for the means of each team's remaining regulation points + a joint empirical residual distribution per checkpoint bucket.

Variants: FULL (team-form prior + live score / clock / possession log / fouls), PRIOR_SCORE (prior + score and clock only: the fallback when possession or
lineup inputs are missing), SCORE_ONLY (score and clock only: no prior). The joint (home, away) residual pairs of the training rows in the same
elapsed bucket are resampled, so the dependence between the two teams' points (shared pace) is preserved. Overtime: if a sampled path is tied after
regulation, (ot_home, ot_away) is drawn from the training games that were tied after regulation.
"""
from __future__ import annotations
import numpy as np

BUCKETS = [0, 600, 1200, 1800, 2400.1]
FEATS = {
    "FULL": ["rem_s", "margin", "total", "prior_total_rem", "prior_margin_rem", "rate_h_rem", "rate_a_rem", "pace_rem", "bonus_h", "bonus_a"],
    "PRIOR_SCORE": ["rem_s", "margin", "total", "prior_total_rem", "prior_margin_rem"],
    "SCORE_ONLY": ["rem_s", "margin", "total", "rate_total_rem"],
}


def features(d):
    f = {}
    rem = d["rem_s"].to_numpy(float)
    f["rem_s"] = rem / 1200.0
    f["margin"] = d["margin"].to_numpy(float) * rem / 2400.0          # lead matters in proportion to time left (mean reversion handled by the ridge)
    f["total"] = d["total"].to_numpy(float) * 0.0 + (d["total"].to_numpy(float) - 70.0) * rem / 2400.0
    f["prior_total_rem"] = d["prior_total"].to_numpy(float) * rem / 2400.0 - 75.0 * rem / 2400.0
    f["prior_margin_rem"] = d["prior_margin"].to_numpy(float) * rem / 2400.0
    el = np.maximum(d["elapsed_s"].to_numpy(float), 1.0)
    f["rate_total_rem"] = d["total"].to_numpy(float) / el * rem - 75.0 * rem / 2400.0
    f["rate_h_rem"] = d["home"].to_numpy(float) / el * rem - 37.5 * rem / 2400.0
    f["rate_a_rem"] = d["away"].to_numpy(float) / el * rem - 37.5 * rem / 2400.0
    pace_obs = (d["poss_h"].to_numpy(float) + d["poss_a"].to_numpy(float)) / 2.0 / el * 2400.0
    f["pace_rem"] = (pace_obs - d["prior_pace"].to_numpy(float) / 1.0) * rem / 2400.0
    f["bonus_h"] = (d["tf_a"].to_numpy(float) >= 7).astype(float)
    f["bonus_a"] = (d["tf_h"].to_numpy(float) >= 7).astype(float)
    return f


def design(d, variant):
    f = features(d)
    return np.column_stack([np.ones(len(d))] + [f[k] for k in FEATS[variant]])


class Direct:
    def __init__(self, variant, beta_h, beta_a, resid, ot, l2, meta):
        self.variant, self.bh, self.ba, self.resid, self.ot, self.l2, self.meta = variant, np.asarray(beta_h), np.asarray(beta_a), resid, ot, l2, meta

    @classmethod
    def fit(cls, d, variant, l2=3.0):
        X = design(d, variant)
        pen = np.eye(X.shape[1]) * l2
        pen[0, 0] = 0.0
        sol = lambda y: np.linalg.solve(X.T @ X + pen, X.T @ y)       # noqa: E731
        bh, ba = sol(d["home_rem"].to_numpy(float)), sol(d["away_rem"].to_numpy(float))
        rh = d["home_rem"].to_numpy(float) - X @ bh
        ra = d["away_rem"].to_numpy(float) - X @ ba
        b = np.searchsorted(BUCKETS, d["elapsed_s"].to_numpy(float), side="right") - 1
        resid = {int(k): np.column_stack([rh[b == k], ra[b == k]]) for k in range(len(BUCKETS) - 1) if (b == k).sum() >= 30}
        tied = d[d["reg_tied"]].drop_duplicates("game_id")
        ot = np.column_stack([tied["ot_home"], tied["ot_away"]]).astype(float)
        return cls(variant, bh, ba, resid, ot, l2, {"n_rows": int(len(d)), "n_games": int(d["game_id"].nunique()), "train_through": str(d["date"].max()), "n_ot_games": int(len(ot))})

    def mean(self, d):
        X = design(d, self.variant)
        return X @ self.bh, X @ self.ba

    def sample(self, row, S: int, seed: int):
        """Joint samples (home_rem_reg, away_rem_reg, ot_home, ot_away) for ONE checkpoint row (a one-row DataFrame)."""
        rng = np.random.default_rng(seed)
        mh, ma = self.mean(row)
        k = int(np.searchsorted(BUCKETS, float(row["elapsed_s"].iloc[0]), side="right") - 1)
        k = min(self.resid, key=lambda x: abs(x - k))
        e = self.resid[k][rng.integers(0, len(self.resid[k]), S)]
        hr, ar = np.maximum(np.rint(mh[0] + e[:, 0]), 0), np.maximum(np.rint(ma[0] + e[:, 1]), 0)
        tie = (row["margin"].iloc[0] + hr - ar) == 0
        oh, oa = np.zeros(S), np.zeros(S)
        if tie.any() and len(self.ot):
            pick = self.ot[rng.integers(0, len(self.ot), tie.sum())]
            oh[tie], oa[tie] = pick[:, 0], pick[:, 1]
        return hr, ar, oh, oa


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
# HALF_PERSIST (added 2026-12-03; the variants above are unchanged) and PRIOR_ONLY (reference with the same residual machinery).
# Mean of the remaining total / margin = team-form prior x time left + persistence x (what has happened so far minus the prior's expectation so far).
# resid_so_far = score_so_far - prior * elapsed / 2400; the rate is carried over the time left: x = resid_so_far * rem / max(elapsed, 1200)
# (at halftime x = resid_so_far, so the coefficient is directly the 2H-on-1H persistence; earlier checkpoints are shrunk by the 1200 s floor).
# Coefficients (total, margin) and a prior-scaled offset are fitted by least squares on DEV only. No team-specific or market input.
# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def persist_terms(d):
    rem, el = d["rem_s"].to_numpy(float), d["elapsed_s"].to_numpy(float)
    pt, pm = d["prior_total"].to_numpy(float), d["prior_margin"].to_numpy(float)
    base_t, base_m = pt * rem / 2400.0, pm * rem / 2400.0
    scale = rem / np.maximum(el, 1200.0)
    x_t = (d["total"].to_numpy(float) - pt * el / 2400.0) * scale
    x_m = (d["margin"].to_numpy(float) - pm * el / 2400.0) * scale
    return base_t, base_m, x_t, x_m, rem / 2400.0


class PriorOnly(Direct):
    """Remaining mean = prior x time left (no fitted coefficients); residuals resampled as in the other variants."""
    @classmethod
    def fit(cls, d, variant="PRIOR_ONLY", l2=0.0):
        m = cls._with_resid(d, cls("PRIOR_ONLY", [0], [0], {}, np.zeros((0, 2)), l2, {}))
        return m

    @staticmethod
    def _with_resid(d, m):
        mh, ma = m.mean(d)
        rh, ra = d["home_rem"].to_numpy(float) - mh, d["away_rem"].to_numpy(float) - ma
        b = np.searchsorted(BUCKETS, d["elapsed_s"].to_numpy(float), side="right") - 1
        m.resid = {int(k): np.column_stack([rh[b == k], ra[b == k]]) for k in range(len(BUCKETS) - 1) if (b == k).sum() >= 30}
        tied = d[d["reg_tied"]].drop_duplicates("game_id")
        m.ot = np.column_stack([tied["ot_home"], tied["ot_away"]]).astype(float)
        m.meta = {"n_rows": int(len(d)), "n_games": int(d["game_id"].nunique()), "train_through": str(d["date"].max()), "n_ot_games": int(len(m.ot))}
        return m

    def mean(self, d):
        bt, bm, _, _, _ = persist_terms(d)
        return (bt + bm) / 2.0, (bt - bm) / 2.0


class HalfPersist(PriorOnly):
    def __init__(self, coef, *a):
        super().__init__("HALF_PERSIST", [0], [0], {}, np.zeros((0, 2)), 0.0, {})
        self.coef = dict(coef)          # b_total, b_margin, c_total, c_margin

    @classmethod
    def fit(cls, d, variant="HALF_PERSIST", l2=0.0, floor_rows=None):
        bt, bm, xt, xm, r = persist_terms(d)
        yt = (d["home_rem"] + d["away_rem"]).to_numpy(float) - bt
        ym = (d["home_rem"] - d["away_rem"]).to_numpy(float) - bm
        sol = lambda x, y: np.linalg.lstsq(np.column_stack([x, r]), y, rcond=None)[0]      # noqa: E731
        (b_t, c_t), (b_m, c_m) = sol(xt, yt), sol(xm, ym)
        m = cls({"b_total": float(b_t), "b_margin": float(b_m), "c_total": float(c_t), "c_margin": float(c_m)})
        return cls._with_resid(d, m)

    def mean(self, d):
        bt, bm, xt, xm, r = persist_terms(d)
        c = self.coef
        t = bt + c["b_total"] * xt + c["c_total"] * r
        mg = bm + c["b_margin"] * xm + c["c_margin"] * r
        return (t + mg) / 2.0, (t - mg) / 2.0
