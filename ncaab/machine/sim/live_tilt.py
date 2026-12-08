"""Live pace / efficiency tilt for the possession simulator (research, not deployed).

`live_tilt(base, state, contract)` shifts a calibrated pregame `Tilt` by the shrunk observed-vs-expected pace and efficiency of the game so far:
    r_pace = observed box possessions per team / (contract pace * elapsed fraction) - 1
    r_eff  = observed points per box possession / (contract expected points per possession) - 1
    remaining pace  *= 1 + lambda_pace * w * r_pace   ->  dur_scale /= that factor   (durations are inverse to possessions)
    remaining ppp   *= 1 + lambda_eff  * w * r_eff    ->  pm_mult   *= (1 + that / SHARE) (SHARE = 0.75: make-multiplier elasticity of points, as in api.calibrate)
w = min(elapsed fraction / 0.5, 1): lambda is estimated at the halftime (half the game observed); less evidence is shrunk proportionally.
Box possessions use the CONTRACT convention (fga - oreb + tov + 0.44 fta), recomputed from `state["possessions_box_convention"]["components"]`
(the checkpoint's 0.475 figure is a different convention). LiveState `poss_n` is a closed-possession count, about 3.8 per game below the box
count, and must not be compared with a box pace; it is used only if the caller passes allow_poss_n=True (documented bias, not recommended).
Persistence coefficients: see `estimate()` / docs/sim/LIVE_TILT.md. Defaults are what the CV said: lambda = 0 unless the CI excludes 0.
Does not touch kernel.py / fit.py / api.py / contract.py.
"""
from __future__ import annotations
import dataclasses
import json
import os
import sys
import pathlib
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

D = os.path.expanduser("~/MomentoArchive/ncaab/sim/")
LAMBDA_FILE = pathlib.Path(__file__).with_name("live_tilt_lambda.json")
SHARE = 0.75
BOX_FTA = 0.44
REG_S = 2400.0
HALF_S = 1200.0


def _load_default_lambda() -> tuple[float, float]:
    """Shipped coefficients (written by `python -m sim.live_tilt estimate` only when the cross-validated CI excludes 0; otherwise 0, 0)."""
    try:
        d = json.loads(LAMBDA_FILE.read_text())
        return float(d["ship"]["lambda_pace"]), float(d["ship"]["lambda_eff"])
    except Exception:
        return 0.0, 0.0


LAMBDA_PACE, LAMBDA_EFF = _load_default_lambda()


def box_poss_per_team(state: dict, allow_poss_n: bool = False) -> float | None:
    """Observed box possessions per team (contract convention, 0.44 FTA) from the checkpoint state dict; None when unavailable."""
    b = state.get("possessions_box_convention")
    if b and b.get("components"):
        tot = 0.0
        for c in b["components"].values():
            tot += c["fga"] - c["oreb"] + c["tov"] + BOX_FTA * c["fta"]
        return tot / 2.0
    if allow_poss_n and state.get("poss_n"):
        return float(sum(state["poss_n"])) / 2.0
    return None


def elapsed_s(state: dict) -> float:
    p, c = int(state["period"]), float(state["clock_s"])
    if p <= 2:
        return (p - 1) * HALF_S + (HALF_S - c)
    return REG_S + (p - 3) * 300.0 + (300.0 - c)


def residuals(state: dict, contract: dict, allow_poss_n: bool = False) -> dict | None:
    """Observed-vs-contract residuals of the game so far, or None (not in regulation, too little game, no possession count)."""
    el = elapsed_s(state)
    if int(state["period"]) > 2 or el < 120.0:
        return None
    pb = box_poss_per_team(state, allow_poss_n)
    pace = contract.get("pace_poss_per_team") or contract.get("pace")
    if pb is None or not pace or pb <= 0:
        return None
    frac = el / REG_S
    mu = contract["mu_home_points"] + contract["mu_away_points"]
    ppp_exp = mu / (2.0 * pace)
    pts = float(state["home"]) + float(state["away"])
    ppp_obs = pts / (2.0 * pb)
    return {"r_pace": pb / (pace * frac) - 1.0, "r_eff": ppp_obs / ppp_exp - 1.0, "frac": frac, "poss_obs": pb}


def live_tilt(base, state: dict, contract: dict, lambda_pace: float | None = None, lambda_eff: float | None = None, allow_poss_n: bool = False,
              clip: float = 0.25, return_diag: bool = False):
    """Updated Tilt (new object; `base` is not modified). lambda defaults = module LAMBDA_PACE / LAMBDA_EFF (0 -> returns `base` unchanged).
    `clip` bounds each shrunk shift to +-clip (a data glitch cannot move the clock or the make rate by more than 25 %)."""
    lp = LAMBDA_PACE if lambda_pace is None else lambda_pace
    le = LAMBDA_EFF if lambda_eff is None else lambda_eff
    r = residuals(state, contract, allow_poss_n)
    if r is None or (lp == 0.0 and le == 0.0):
        return (base, {"applied": False, "reason": "no residuals" if r is None else "lambda=0"}) if return_diag else base
    w = min(r["frac"] / 0.5, 1.0)
    dp = float(np.clip(lp * w * r["r_pace"], -clip, clip))
    de = float(np.clip(le * w * r["r_eff"], -clip, clip))
    pm = tuple(float(m) * (1.0 + de / SHARE) for m in base.pm_mult)
    t = dataclasses.replace(base, dur_scale=float(base.dur_scale) / (1.0 + dp), pm_mult=pm)
    return (t, {"applied": True, **r, "w": w, "d_pace": dp, "d_eff": de}) if return_diag else t


# ------------------------------------------------------------------------------------------------ estimation (no simulation)
def half_table(seg, period: int):
    """Per game: box possessions per team (0.44) and points per box possession of one regulation half, from the segments (cens == 0)."""
    s = seg[(seg.period == period) & (seg.cens == 0)]
    fga = s.outcome.isin(["m2", "m3", "x2", "x3"]).astype(int)
    import pandas as pd
    t = pd.DataFrame({"game_id": s.game_id, "fga": fga, "oreb": s.oreb + s.ft_oreb, "tov": (s.outcome == "tov").astype(int), "fta": s.nft, "pts": s.pts})
    g = t.groupby("game_id").sum()
    g["poss_team"] = (g.fga - g.oreb + g.tov + BOX_FTA * g.fta) / 2.0
    g["ppp"] = g.pts / (2.0 * g.poss_team)
    return g[["poss_team", "ppp"]]


def build_table(min_prior: int = 1):
    """One row per finished 2026-27 game with a PIT form contract: first-half and second-half residuals vs the contract (form `at(date)` uses prior
    games only; the affine contract calibration is the one validate.py uses: DEV 2026-11-08..17 actuals, a mild in-sample element, labelled)."""
    import pandas as pd
    from sim import contract as C, fit as F
    seg = pd.read_parquet(D + "segments.parquet")
    gm = pd.read_parquet(D + "games.parquet")
    gm["date_et"] = gm.date_et.astype(str)
    tg = C.team_games(seg, gm)
    form = C.Form(tg)
    C.fit_cal(form, gm, "2026-11-08", F.DEV_END)
    h1, h2 = half_table(seg, 1), half_table(seg, 2)
    rows = []
    for g in gm.itertuples():
        if g.game_id not in h1.index or g.game_id not in h2.index:
            continue
        c = form.at(g.date_et, g.home, g.away, bool(g.neutral))
        if c is None or min(c["n_home"], c["n_away"]) < min_prior:
            continue
        pace = c["pace_poss_per_team"]
        ppp_e = (c["mu_home_points"] + c["mu_away_points"]) / (2 * pace)
        a, b = h1.loc[g.game_id], h2.loc[g.game_id]
        if a.poss_team < 15 or b.poss_team < 15:
            continue
        rows.append({"game_id": g.game_id, "date": g.date_et, "split": "DEV" if g.date_et <= F.DEV_END else "EVAL", "pace": pace, "ppp_e": ppp_e,
                     "x_pace": a.poss_team / (pace / 2) - 1, "x_eff": a.ppp / ppp_e - 1, "y_pace": b.poss_team / (pace / 2) - 1, "y_eff": b.ppp / ppp_e - 1,
                     "poss1": a.poss_team, "poss2": b.poss_team, "n_min": min(c["n_home"], c["n_away"])})
    df = pd.DataFrame(rows)
    d0 = pd.to_datetime(df.date).min()
    df["week"] = ((pd.to_datetime(df.date) - d0).dt.days // 7).astype(int)
    return df


def _ols(x, y):
    X = np.column_stack([np.ones(len(x)), x])
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    res = y - X @ beta
    s2 = res @ res / (len(y) - 2)
    se = float(np.sqrt(s2 / ((x - x.mean()) ** 2).sum()))
    return float(beta[0]), float(beta[1]), se


def persistence(df, xcol: str, ycol: str, n_boot: int = 4000, seed: int = 11) -> dict:
    """lambda = OLS slope of the second-half residual on the first-half residual (with intercept). Leave-one-week-out CV (out-of-sample skill vs an
    intercept-only model), game bootstrap and week-cluster bootstrap CIs."""
    x, y, wk = df[xcol].values, df[ycol].values, df.week.values
    a, lam, se = _ols(x, y)
    # leave-one-week-out
    pred1, pred0, folds = np.zeros(len(y)), np.zeros(len(y)), []
    for w in np.unique(wk):
        te, tr = wk == w, wk != w
        a_, b_, _ = _ols(x[tr], y[tr])
        pred1[te] = a_ + b_ * x[te]
        pred0[te] = y[tr].mean()
        folds.append(b_)
    mse1, mse0 = float(np.mean((y - pred1) ** 2)), float(np.mean((y - pred0) ** 2))
    d = (y - pred0) ** 2 - (y - pred1) ** 2                            # per-game loss reduction of the slope model, paired
    rng = np.random.default_rng(seed)
    bg = []
    for _ in range(n_boot):
        i = rng.integers(0, len(y), len(y))
        bg.append(_ols(x[i], y[i])[1])
    weeks = np.unique(wk)
    idx = {w: np.nonzero(wk == w)[0] for w in weeks}
    bw = []
    for _ in range(n_boot):
        ws = rng.choice(weeks, len(weeks))
        i = np.concatenate([idx[w] for w in ws])
        bw.append(_ols(x[i], y[i])[1])
    pc = lambda v: [float(np.percentile(v, 2.5)), float(np.percentile(v, 97.5))]  # noqa: E731
    return {"n": int(len(y)), "n_weeks": int(len(weeks)), "intercept": a, "lambda": lam, "ols_se": se, "ci_game_boot": pc(bg), "ci_week_boot": pc(bw),
            "cv_fold_slopes": [float(v) for v in folds], "cv_slope_mean": float(np.mean(folds)), "cv_mse_slope": mse1, "cv_mse_intercept_only": mse0,
            "cv_skill": float(1 - mse1 / mse0), "cv_loss_reduction_mean": float(d.mean()), "cv_loss_reduction_se": float(d.std(ddof=1) / np.sqrt(len(d))),
            "x_sd": float(x.std()), "y_sd": float(y.std()), "corr": float(np.corrcoef(x, y)[0, 1])}


def estimate(out: str | None = None, min_prior: int = 1) -> dict:
    df = build_table(min_prior)
    rep = {"n_games": int(len(df)), "min_prior": min_prior,
           "label": "DEV+EVAL POOLED: EVAL games (>= 2026-11-18) were already scored once; any effect on EVAL numbers from these coefficients is IN-SAMPLE",
           "pace": persistence(df, "x_pace", "y_pace"), "eff": persistence(df, "x_eff", "y_eff"),
           "cross_pace_to_eff": persistence(df, "x_pace", "y_eff"), "cross_eff_to_pace": persistence(df, "x_eff", "y_pace")}
    # joint regression (both first-half residuals -> each second-half residual), bootstrapped by week
    X = np.column_stack([np.ones(len(df)), df.x_pace, df.x_eff])
    joint = {}
    for nm in ("y_pace", "y_eff"):
        joint[nm] = [float(v) for v in np.linalg.lstsq(X, df[nm].values, rcond=None)[0]]
    rep["joint_[icpt,x_pace,x_eff]"] = joint
    rep["by_split"] = {s: {"pace": persistence(df[df.split == s], "x_pace", "y_pace", 1000), "eff": persistence(df[df.split == s], "x_eff", "y_eff", 1000)} for s in ("DEV", "EVAL")}
    ship = {"lambda_pace": 0.0, "lambda_eff": 0.0}
    for k, key in (("pace", "lambda_pace"), ("eff", "lambda_eff")):
        r = rep[k]
        sig = min(r["ci_game_boot"][0], r["ci_week_boot"][0]) > 0 and r["cv_loss_reduction_mean"] > 2 * r["cv_loss_reduction_se"]
        rep[k]["distinguishable_from_0"] = bool(sig)
        if sig:
            ship[key] = float(r["lambda"])
    rep["ship"] = ship
    if out:
        pathlib.Path(out).write_text(json.dumps(rep, indent=1))
    return rep


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "estimate":
        r = estimate(str(LAMBDA_FILE))
        for k in ("pace", "eff"):
            x = r[k]
            print(k, "lambda %.3f  ols_se %.3f  game CI %s  week CI %s  cv skill %.4f  distinguishable %s" % (x["lambda"], x["ols_se"], [round(v, 3) for v in x["ci_game_boot"]], [round(v, 3) for v in x["ci_week_boot"]], x["cv_skill"], x["distinguishable_from_0"]))
        print("ship", r["ship"], "n", r["n_games"])
