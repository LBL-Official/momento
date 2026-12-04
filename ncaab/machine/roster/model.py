"""Minutes model: P(plays) logistic + E[minutes | plays] ridge, and a complete allocation simulator.

Allocation law (the 200-minute constraint): for a team game with `n_ot` overtimes the team plays exactly 200 + 25 n_ot player-minutes and no player
exceeds 40 + 5 n_ot. A simulation draws the set of players who play, positive raw weights  w_i = mu_i * lognormal(sigma),  and allocates
m_i = w_i / sum(w) * (200 + 25 n_ot), water-filling any player above the cap (mass is redistributed to the uncapped). Player minutes therefore sum to
the team total in EVERY simulated path (checked in tests), and uncertainty about who plays / who gets the minutes is the spread across paths.
OTHER is a pseudo-player holding the PIT-expected minutes of box-score players that are in neither the roster snapshot nor the team's history.
"""
from __future__ import annotations

import numpy as np

from .history import FEATURES

BASE = ["f", "mpg_all", "mpg_played", "l5", "prev_min", "prev_played", "played_share", "log1p_streak", "ps_mpg", "ps_mpg_same", "transfer_in", "fresh", "exp_yrs",
        "on_roster", "has_prior", "ps_start_rate"]
METHODS = {                                   # starter information added to BASE
    "team_only": [],                          # (c) no player-level starter information
    "prior_five": ["prev_start"],             # (b) the team's previous-game starting five
    "start_history": ["prev_start", "start_rate"],   # NBA 'FULL' analogue: previous five + start rate over prior games
    "oracle_realised_five": ["y_start"],      # OUTCOME LABEL used as a ceiling only; never a pregame method
}
REG_TOTAL, OT_TOTAL = 200.0, 25.0
REG_CAP, OT_CAP = 40.0, 5.0


def design(df, method):
    X = [df[c].to_numpy(float) for c in BASE + METHODS[method]]
    f = df["f"].to_numpy(float)
    X += [df["mpg_all"].to_numpy(float) * f, df["l5"].to_numpy(float) * f, df["ps_mpg"].to_numpy(float) * (1 - f), df["ps_mpg_same"].to_numpy(float) * (1 - f)]
    return np.column_stack(X)


class Logit:
    def __init__(self, l2=3.0): self.l2 = l2
    def fit(self, X, y):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.c_[np.ones(len(X)), (X - self.mu) / self.sd]
        th = np.zeros(Z.shape[1]); m = min(max(y.mean(), 1e-3), 1 - 1e-3); th[0] = np.log(m / (1 - m))
        pen = np.full(Z.shape[1], self.l2); pen[0] = 1e-6
        for _ in range(40):
            p = 1 / (1 + np.exp(-(Z @ th))); W = p * (1 - p) + 1e-9
            st = np.linalg.solve((Z * W[:, None]).T @ Z + np.diag(pen), Z.T @ (y - p) - pen * th); th += st
            if np.abs(st).max() < 1e-7: break
        self.th = th; return self
    def predict(self, X):
        return 1 / (1 + np.exp(-(np.c_[np.ones(len(X)), (X - self.mu) / self.sd] @ self.th)))


class Ridge:
    def __init__(self, l2=10.0): self.l2 = l2
    def fit(self, X, y):
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.c_[np.ones(len(X)), (X - self.mu) / self.sd]
        pen = np.full(Z.shape[1], self.l2); pen[0] = 0
        self.w = np.linalg.solve(Z.T @ Z + np.diag(pen), Z.T @ y); return self
    def predict(self, X):
        return np.c_[np.ones(len(X)), (X - self.mu) / self.sd] @ self.w


class MinutesModel:
    """Fit on rows strictly before a cutoff date (the caller filters); one instance per starter-information method."""
    def __init__(self, method="team_only", l2_p=3.0, l2_m=10.0):
        self.method = method; self.l2_p, self.l2_m = l2_p, l2_m

    def fit(self, rows, oop_per_game: float, ot_probs=(0.93, 0.06, 0.01)):
        # rows may carry realised-label columns for the oracle method only; every other method's design excludes them.
        X = design(rows, self.method); y_played = rows["y_played"].to_numpy(float)
        self.p_model = Logit(self.l2_p).fit(X, y_played)
        pl = y_played > 0
        self.m_model = Ridge(self.l2_m).fit(X[pl], rows["y_min"].to_numpy(float)[pl])
        # sigma: spread of log(actual / scaled prediction) among players who played, conditional on the actual played set
        mu = np.clip(self.m_model.predict(X), 1.0, 45.0)
        r = rows.assign(mu=mu, played=y_played)
        res = []
        for _, g in r[r.played > 0].groupby(["game_id", "team_id"], sort=False):
            if len(g) < 5: continue
            pred = g.mu.to_numpy() / g.mu.sum() * g.y_min.sum()
            res.extend(np.log(np.clip(g.y_min.to_numpy(), 0.5, None) / pred))
        self.sigma = float(np.std(res)) if res else 0.5
        self.oop_per_game = float(oop_per_game); self.ot_probs = tuple(ot_probs)
        self.n_train = len(rows); return self

    def predict_rows(self, rows):
        X = design(rows, self.method)
        return self.p_model.predict(X), np.clip(self.m_model.predict(X), 1.0, 45.0)


def allocate(w, total, cap):
    """Water-fill: m = w/sum(w)*total, capped; returns minutes summing to total (requires >= total/cap players with w>0)."""
    w = np.asarray(w, float); m = np.zeros_like(w); free = w > 0; rem = float(total)
    for _ in range(len(w) + 1):
        if not free.any(): break
        cand = np.where(free, w, 0.0); m_try = cand / cand.sum() * rem
        over = free & (m_try > cap + 1e-12)
        if not over.any():
            m[free] = m_try[free]; return m
        m[over] = cap; rem -= cap * over.sum(); free &= ~over
    return m


def simulate_team(p, mu, sigma, oop_mu, ot_probs, n_sims, rng, force_n_ot=None):
    """Returns (minutes [n_sims, n_players+1] with OTHER last, n_ot [n_sims]). Every row sums to 200+25 n_ot."""
    n = len(p); out = np.zeros((n_sims, n + 1)); nots = np.zeros(n_sims, int)
    pp = np.r_[np.clip(p, 0.0, 1.0), 1.0 if oop_mu > 0 else 0.0]; mm = np.r_[mu, max(oop_mu, 0.0)]
    order = np.argsort(-pp[:n])
    for s in range(n_sims):
        k = int(rng.choice(3, p=np.asarray(ot_probs) / np.sum(ot_probs))) if force_n_ot is None else int(force_n_ot)
        nots[s] = k
        plays = rng.random(n + 1) < pp
        if plays[:n].sum() + (1 if pp[n] > 0 else 0) < 5 + 0:        # a team must dress five: force the likeliest
            plays[order[: max(0, 6 - int(plays.sum()))]] = True
        w = np.where(plays, mm * np.exp(sigma * rng.standard_normal(n + 1) - sigma ** 2 / 2), 0.0)
        # OTHER pseudo-player cannot absorb more than one real player's cap share: cap it like a player
        if w.sum() <= 0 or (w > 0).sum() < 5:
            w = np.maximum(w, 0); idx = np.argsort(-mm)[:5]; w[idx] = np.maximum(w[idx], 1e-3)
        out[s] = allocate(w, REG_TOTAL + OT_TOTAL * k, REG_CAP + OT_CAP * k)
    return out, nots
