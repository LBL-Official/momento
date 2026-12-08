"""State at the first second-half official TV timeout, forecast at HALFTIME (SM V1 spec section 5), v2.

Target (three coupled quantities, all scored at the real timeout): t = game seconds elapsed into the 2H when the first official TV timeout starts; y_h, y_a = points
each team scored between the halftime snapshot and that timeout; f_h, f_a = team fouls of each team at the timeout (second-half count: fouls reset at the half).

Mean model (every coefficient fitted on DEV only; the DEV rows carry the point-in-time TEAM-FORM prior, never a market):
  points_i / 1200 s = poss_rate_i * ppp_i, with
    poss_rate = a0 + a1 * prior_poss_per_half + BETA_PACE * dp          dp  = 1H possessions per team - what the prior (plus the DEV half offset) expected
    ppp       = g0 + g1 * prior_ppp_i + BETA_PPP  * u_i                  u_i = 1H points per possession of team i - what the prior (plus the DEV half offset) expected
  BETA_* are the persistence priors of docs/HALFTIME_TOTALS_STUDY.md (possessions 0.17, possession duration 0.48, shooting 0.08, ppp ~0); the grid of candidates is
  scored on the DEV hold-out (2026-11-11..17, fit on <= 11-10) and ONE is frozen before EVAL.
Clock: t = c0 + c1 * dp (+ foul term) with the DEV empirical residual pool (conditional empirical distribution, joint with the points residuals so the dependence is kept).
Fouls (conditional): per-1200-s rate_i = f0 + f1 * own 1H fouls + f2 * opponent 1H fouls (opponent fouls = fouls drawn by team i, the study's 0.15 foul-drawing persistence),
  negative-binomial counts, fitted on DEV; the second-half count restarts at 0 at the half (rules), so nothing is carried from the 1H except through the rate.
Points dispersion = DEV joint residuals standardised by sqrt(t / 250); optionally the dispersion and dependence come from the halftime L1 kernel paths instead
(`l1_grid_increments`: the kernel's increments re-centred on this model's mean).
Nothing here executes, fills or trades.
"""
from __future__ import annotations
import itertools
import numpy as np
import pandas as pd

HALF = 1200.0
T_REF = 250.0
QS = (0.05, 0.25, 0.5, 0.75, 0.95)
PACE_BETAS = (0.0, 0.17, 0.48)
PPP_BETAS = (0.0, 0.08)


def pairs(rows: pd.DataFrame) -> pd.DataFrame:
    """One row per game with a halftime checkpoint and a first-2H TV timeout checkpoint (media_timeouts == 1 in the second half)."""
    ht = rows[rows.kind == "HALFTIME"].sort_values("seq").drop_duplicates("game_id").set_index("game_id")
    tv = rows[(rows.kind == "MEDIA_TIMEOUT") & (rows.elapsed_s > HALF) & (rows.media_timeouts == 1)].sort_values("seq").drop_duplicates("game_id").set_index("game_id")
    j = ht.join(tv[["elapsed_s", "home", "away", "tf_h", "tf_a", "poss_h", "poss_a", "seq", "receipt_ns"]], rsuffix="_tv", how="inner")
    P = pd.DataFrame({
        "game_id": j.index.astype(str), "date": j["date"].to_numpy(),
        "t": (j.elapsed_s_tv - HALF).to_numpy(float), "y_h": (j.home_tv - j.home).to_numpy(float), "y_a": (j.away_tv - j.away).to_numpy(float),
        "f_h": j.tf_h_tv.to_numpy(float), "f_a": j.tf_a_tv.to_numpy(float), "q_h": (j.poss_h_tv - j.poss_h).to_numpy(float), "q_a": (j.poss_a_tv - j.poss_a).to_numpy(float),
        "pts_h": j.home.to_numpy(float), "pts_a": j.away.to_numpy(float), "poss_h": j.poss_h.to_numpy(float), "poss_a": j.poss_a.to_numpy(float),
        "tf_h": j.tf_h.to_numpy(float), "tf_a": j.tf_a.to_numpy(float),
        "prior_total": j.prior_total.to_numpy(float), "prior_margin": j.prior_margin.to_numpy(float), "prior_pace": j.prior_pace.to_numpy(float),
        "seq_tv": j.seq_tv.to_numpy(), "receipt_tv": j.receipt_ns_tv.to_numpy()})
    return P.reset_index(drop=True)


def ht_features(d) -> dict:
    """Halftime features (arrays or scalars) from a pairs()-style frame / dict: prior points per team, prior ppp, 1H possessions, 1H fouls."""
    g = lambda k: np.atleast_1d(np.asarray(d[k], float))      # noqa: E731
    ph, pa = (g("prior_total") + g("prior_margin")) / 2.0, (g("prior_total") - g("prior_margin")) / 2.0
    pace = g("prior_pace")
    return {"ph": ph, "pa": pa, "pc": pace / 2.0, "ppp_h": ph / np.maximum(pace, 1.0), "ppp_a": pa / np.maximum(pace, 1.0),
            "poss_h": g("poss_h"), "poss_a": g("poss_a"), "pts_h": g("pts_h"), "pts_a": g("pts_a"), "tf_h": g("tf_h"), "tf_a": g("tf_a")}


def _ols(X, y, w=None):
    X = np.column_stack([np.ones(len(X))] + [np.asarray(c, float) for c in X.T]) if X.ndim == 2 else np.column_stack([np.ones(len(X)), X])
    if w is None:
        w = np.ones(len(y))
    sw = np.sqrt(w)
    return np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)[0]


class TimeoutState:
    def __init__(self):
        self.opts, self.c, self.pool, self.meta = {}, {}, {}, {}

    # ------------------------------------------------------------------------------------------------------------------------------ fit (DEV only)
    @classmethod
    def fit(cls, P: pd.DataFrame, beta_pace=0.17, beta_ppp=0.0, clock_cond=True, foul_cond=True, use_prior=True, free=False):
        m = cls()
        m.opts = {"beta_pace": beta_pace, "beta_ppp": beta_ppp, "clock_cond": clock_cond, "foul_cond": foul_cond, "use_prior": use_prior, "free": free}
        F = ht_features(P)
        t = P.t.to_numpy(float)
        # 1H expectation (what the prior plus the DEV half offset predicted for the first half)
        pace1 = np.concatenate([F["poss_h"], F["poss_a"]])
        pc2 = np.concatenate([F["pc"], F["pc"]])
        e = _ols(pc2[:, None], pace1) if use_prior else np.array([pace1.mean(), 0.0])
        ppp1 = np.concatenate([F["pts_h"] / np.maximum(F["poss_h"], 1), F["pts_a"] / np.maximum(F["poss_a"], 1)])
        pp2 = np.concatenate([F["ppp_h"], F["ppp_a"]])
        h = _ols(pp2[:, None], ppp1) if use_prior else np.array([ppp1.mean(), 0.0])
        m.c["e"], m.c["h"] = e, h
        dp, u = m._dp(F), m._u(F)
        # 2H first-segment: possession rate and ppp per 1200 s, fitted with the persistence terms removed (they are priors, not fitted), unless free
        q = np.concatenate([P.q_h, P.q_a]) * HALF / np.concatenate([t, t])
        wq = np.concatenate([t, t])
        dp2 = np.concatenate([dp, dp])
        u2 = np.concatenate([u["h"], u["a"]])
        if free:
            X = np.column_stack([pc2, dp2]) if use_prior else dp2[:, None]
            m.c["a"] = _ols(X, q, wq)
        else:
            adj = q - beta_pace * dp2
            m.c["a"] = _ols(pc2[:, None], adj, wq) if use_prior else np.array([np.average(adj, weights=wq), 0.0])
        poss2 = np.concatenate([P.q_h, P.q_a])
        y = np.concatenate([P.y_h, P.y_a])
        ppp2 = y / np.maximum(poss2, 1.0)
        wp = np.maximum(poss2, 1.0)
        if free:
            X = np.column_stack([pp2, u2]) if use_prior else u2[:, None]
            m.c["g"] = _ols(X, ppp2, wp)
        else:
            adj = ppp2 - beta_ppp * u2
            m.c["g"] = _ols(pp2[:, None], adj, wp) if use_prior else np.array([np.average(adj, weights=wp), 0.0])
        # clock
        if clock_cond:
            m.c["clk"] = _ols(np.column_stack([dp, (F["tf_h"] + F["tf_a"] - 16.0)]), t)
        else:
            m.c["clk"] = np.array([t.mean(), 0.0, 0.0])
        # fouls: per-1200 s rate per team = f0 + f1*own + f2*opp (home and away separately)
        for side, own, opp, y_ in (("h", "tf_h", "tf_a", P.f_h), ("a", "tf_a", "tf_h", P.f_a)):
            if foul_cond:
                m.c["f" + side] = _ols(np.column_stack([F[own], F[opp]]), y_.to_numpy(float) * HALF / t, t)
            else:
                m.c["f" + side] = np.array([np.average(y_.to_numpy(float) * HALF / t, weights=t), 0.0, 0.0])
        # residual pools
        tm = m._mean_t(F)
        zh, za = m._z(F)
        mu_h, mu_a = zh * t / HALF, za * t / HALF
        s = np.sqrt(np.maximum(t, 60.0) / T_REF)
        m.pool = {"eps_t": t - tm, "eps_h": (P.y_h.to_numpy(float) - mu_h) / s, "eps_a": (P.y_a.to_numpy(float) - mu_a) / s}
        r = []
        for side, y_ in (("h", P.f_h), ("a", P.f_a)):
            mu = m._foul_mu(F, side, t)
            v = np.mean((y_.to_numpy(float) - mu) ** 2 - mu)
            r.append(np.clip(np.mean(mu ** 2) / max(v, 1e-6), 1.0, 60.0) if v > 0 else 60.0)
        m.c["nb_r"] = np.array(r)
        m.meta = {"n_pairs": int(len(P)), "train_through": str(P.date.max()), "coef": {k: [float(x) for x in np.atleast_1d(v)] for k, v in m.c.items()}}
        return m

    # ------------------------------------------------------------------------------------------------------------------------------ mean pieces
    def _dp(self, F):
        pace = (F["poss_h"] + F["poss_a"]) / 2.0
        e = self.c["e"]
        return pace - (e[0] + e[1] * F["pc"])

    def _u(self, F):
        h = self.c["h"]
        return {"h": F["pts_h"] / np.maximum(F["poss_h"], 1) - (h[0] + h[1] * F["ppp_h"]), "a": F["pts_a"] / np.maximum(F["poss_a"], 1) - (h[0] + h[1] * F["ppp_a"])}

    def _z(self, F):
        """Expected points per 1200 s of the first 2H segment, per team."""
        dp, u = self._dp(F), self._u(F)
        a, g, o = self.c["a"], self.c["g"], self.opts
        if o["free"]:
            rate = a[0] + (a[1] * F["pc"] if o["use_prior"] else 0) + a[-1] * dp
            ppp = {s: g[0] + (g[1] * F["ppp_" + s] if o["use_prior"] else 0) + g[-1] * u[s] for s in ("h", "a")}
            return rate * ppp["h"], rate * ppp["a"]
        rate = a[0] + a[1] * F["pc"] + o["beta_pace"] * dp
        return rate * (g[0] + g[1] * F["ppp_h"] + o["beta_ppp"] * u["h"]), rate * (g[0] + g[1] * F["ppp_a"] + o["beta_ppp"] * u["a"])

    def _mean_t(self, F):
        c = self.c["clk"]
        return c[0] + c[1] * self._dp(F) + c[2] * (F["tf_h"] + F["tf_a"] - 16.0)

    def _foul_mu(self, F, side, t):
        c = self.c["f" + side]
        own, opp = ("tf_h", "tf_a") if side == "h" else ("tf_a", "tf_h")
        return np.clip((c[0] + c[1] * F[own] + c[2] * F[opp]) * np.asarray(t, float) / HALF, 0.02, None)

    # ------------------------------------------------------------------------------------------------------------------------------ sample
    def sample(self, d, S: int, seed: int, l1_inc=None):
        """S joint draws of (t, y_h, y_a, f_h, f_a) for ONE halftime row `d` (dict or one-row frame). l1_inc = callable(t_array) -> (inc_h, inc_a) float arrays of
        the halftime L1 kernel increments at those clocks, one row per path (S paths): points dispersion / dependence from the kernel, re-centred on this model's mean."""
        rng = np.random.default_rng(seed)
        F = ht_features(d)
        n = len(self.pool["eps_t"])
        j = rng.integers(0, n, S)
        t = np.clip(np.rint(self._mean_t(F)[0] + self.pool["eps_t"][j]), 15, 1200)
        zh, za = self._z(F)
        mh, ma = zh[0] * t / HALF, za[0] * t / HALF
        if l1_inc is None:
            s = np.sqrt(np.maximum(t, 60.0) / T_REF)
            yh = mh + self.pool["eps_h"][j] * s
            ya = ma + self.pool["eps_a"][j] * s
        else:
            ih, ia = l1_inc(t)
            yh = mh + (ih - ih.mean())
            ya = ma + (ia - ia.mean())
        yh, ya = np.maximum(np.rint(yh), 0), np.maximum(np.rint(ya), 0)
        fo = []
        for k, side in enumerate(("h", "a")):
            mu = self._foul_mu(F, side, t)
            r = self.c["nb_r"][k]
            lam = rng.gamma(r, mu / r)
            fo.append(rng.poisson(lam).astype(float))
        return {"t": t, "y_h": yh, "y_a": ya, "f_h": fo[0], "f_a": fo[1]}


# ---------------------------------------------------------------------------------------------------------------------------------- scoring
def pinball(samples, y, qs=QS):
    q = np.quantile(samples, qs)
    return float(np.mean([max(a * (y - v), (a - 1) * (y - v)) for a, v in zip(qs, q)]))


def pit(samples, y, rng):
    lo, hi = float(np.mean(samples < y)), float(np.mean(samples <= y))
    return lo + rng.random() * (hi - lo)


def score_one(draw: dict, actual: dict, rng) -> dict:
    """Per-component interval hits, pinball loss, absolute error of the median (mean for fouls too, the median of a count is coarse) and randomised PIT."""
    o = {}
    for k in ("t", "y_h", "y_a", "f_h", "f_a"):
        s, y = draw[k], actual[k]
        q = np.quantile(s, [0.05, 0.25, 0.75, 0.95])
        o[k] = {"in50": bool(q[1] <= y <= q[2]), "in90": bool(q[0] <= y <= q[3]), "pinball": pinball(s, y), "ae_med": float(abs(np.median(s) - y)), "ae_mean": float(abs(s.mean() - y)),
                "pit": float(pit(s, y, rng)), "mean": float(s.mean()), "median": float(np.median(s)), "q05": float(q[0]), "q95": float(q[3]), "width90": float(q[3] - q[0])}
    return o


def summarise(per_game: list[dict], bins=10) -> dict:
    out = {"n": len(per_game)}
    for k in ("t", "y_h", "y_a", "f_h", "f_a"):
        g = [p[k] for p in per_game]
        pits = np.array([x["pit"] for x in g])
        out[k] = {"cover50": float(np.mean([x["in50"] for x in g])), "cover90": float(np.mean([x["in90"] for x in g])), "pinball": float(np.mean([x["pinball"] for x in g])),
                  "mae_median": float(np.mean([x["ae_med"] for x in g])), "mae_mean": float(np.mean([x["ae_mean"] for x in g])), "width90": float(np.mean([x["width90"] for x in g])),
                  "pit_hist": [int(c) for c in np.histogram(pits, bins=bins, range=(0, 1))[0]], "pit_mean": float(pits.mean())}
    out["points_pinball_sum"] = out["y_h"]["pinball"] + out["y_a"]["pinball"]
    out["fouls_pinball_sum"] = out["f_h"]["pinball"] + out["f_a"]["pinball"]
    return out


def score_model(model: TimeoutState, P: pd.DataFrame, S=1500, seed=17, l1_inc_for=None) -> tuple[dict, list]:
    rng = np.random.default_rng(seed)
    per = []
    for i in range(len(P)):
        r = P.iloc[i]
        d = r.to_dict()
        inc = l1_inc_for(r.game_id) if l1_inc_for else None
        if l1_inc_for and inc is None:
            continue
        dr = model.sample(d, S, seed + i, l1_inc=inc)
        per.append(dict(score_one(dr, {"t": r.t, "y_h": r.y_h, "y_a": r.y_a, "f_h": r.f_h, "f_a": r.f_a}, rng), gid=r.game_id))
    return summarise(per), per


def l1_grid_increments(grid: np.ndarray, start_h: int, start_a: int, start_elapsed: float = HALF):
    """Callable t -> (inc_h, inc_a): increments (score at start_elapsed + t minus the start score) of the L1 kernel grid paths, linearly interpolated between the
    30-s grid points. Paths not simulated at a grid point (-1) are replaced by the path's last simulated value (cannot happen before the end of regulation at t <= 1200)."""
    g = grid.astype(float)
    g[g < 0] = np.nan
    def f(t):
        x = (start_elapsed + np.asarray(t, float)) / 30.0
        i0 = np.clip(np.floor(x).astype(int), 0, g.shape[1] - 2)
        w = x - i0
        n = len(t)
        a, b = g[np.arange(n), i0], g[np.arange(n), i0 + 1]
        v = a * (1 - w)[:, None] + b * w[:, None]
        v = np.where(np.isnan(v), 0.0, v)
        return v[:, 0] - start_h, v[:, 1] - start_a
    return f


def select_options(train: pd.DataFrame, hold: pd.DataFrame, S=1200) -> dict:
    """Sequential selection on the DEV hold-out (fit on train only): clock conditioning, foul conditioning, then the persistence betas (pinball of the points)."""
    log = {"clock": {}, "fouls": {}, "points": {}}
    base = dict(beta_pace=0.17, beta_ppp=0.0, clock_cond=False, foul_cond=False)
    for cc in (False, True):
        s, _ = score_model(TimeoutState.fit(train, **dict(base, clock_cond=cc)), hold, S)
        log["clock"][str(cc)] = {"t_pinball": s["t"]["pinball"], "t_mae": s["t"]["mae_median"]}
    cc = min((False, True), key=lambda c: log["clock"][str(c)]["t_pinball"])
    for fc in (False, True):
        s, _ = score_model(TimeoutState.fit(train, **dict(base, clock_cond=cc, foul_cond=fc)), hold, S)
        log["fouls"][str(fc)] = {"fouls_pinball_sum": s["fouls_pinball_sum"], "mae_mean_h": s["f_h"]["mae_mean"], "mae_mean_a": s["f_a"]["mae_mean"]}
    fc = min((False, True), key=lambda c: log["fouls"][str(c)]["fouls_pinball_sum"])
    for bp, bq in itertools.product(PACE_BETAS, PPP_BETAS):
        s, _ = score_model(TimeoutState.fit(train, beta_pace=bp, beta_ppp=bq, clock_cond=cc, foul_cond=fc), hold, S)
        log["points"][f"{bp}|{bq}"] = {"points_pinball_sum": s["points_pinball_sum"], "mae_h": s["y_h"]["mae_median"], "mae_a": s["y_a"]["mae_median"]}
    s, _ = score_model(TimeoutState.fit(train, clock_cond=cc, foul_cond=fc, free=True), hold, S)
    log["points"]["FREE"] = {"points_pinball_sum": s["points_pinball_sum"], "mae_h": s["y_h"]["mae_median"], "mae_a": s["y_a"]["mae_median"]}
    s, _ = score_model(TimeoutState.fit(train, clock_cond=cc, foul_cond=fc, use_prior=False, beta_pace=0.0, beta_ppp=0.0), hold, S)
    log["points"]["NO_PRIOR_NO_PERSIST"] = {"points_pinball_sum": s["points_pinball_sum"], "mae_h": s["y_h"]["mae_median"], "mae_a": s["y_a"]["mae_median"]}
    fixed = {k: v for k, v in log["points"].items() if "|" in k}
    best = min(fixed, key=lambda k: fixed[k]["points_pinball_sum"])
    bp, bq = (float(x) for x in best.split("|"))
    return {"clock_cond": cc, "foul_cond": fc, "beta_pace": bp, "beta_ppp": bq, "log": log}
