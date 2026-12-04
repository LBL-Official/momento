"""Scores eval_games.pkl: CRPS (total, margin), Brier / log loss (win), calibration, interval coverage; model vs FLAT vs MARKET.
Market and flat spreads are fitted on DEV only (market) or training-to-date (flat). Paired bootstrap over games (2000)."""
import json, math, sys, pathlib
import numpy as np, pandas as pd
from math import erf, sqrt, pi
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
ndtr = np.vectorize(lambda z: 0.5 * (1 + erf(z / sqrt(2))))
rng = np.random.default_rng(20261202)
VER = sys.argv[1] if len(sys.argv) > 1 else "1.0.0"
SUF = "" if VER == "1.0.0" else f"_{VER}"
ev = pd.read_pickle(ROOT / "eval" / f"eval_games{SUF}.pkl")
lines = pd.read_parquet(PREP / "lines.parquet")
g = games()

def crps_ens(x, y):
    x = np.sort(np.asarray(x, float)); n = x.size
    return float(np.abs(x - y).mean() - (2.0 / n ** 2) * ((2 * np.arange(1, n + 1) - n - 1) * x).sum() / 2.0 * 1.0)
def crps_norm(mu, sd, y):
    z = (y - mu) / sd
    pdf = np.exp(-0.5 * z * z) / sqrt(2 * pi)
    return sd * (z * (2 * ndtr(z) - 1) + 2 * pdf - 1 / sqrt(pi))

# --- market sd/bias from DEV games with lines
dm = g[g.date <= DEV_LAST].merge(lines, on="game_id")
dm["res_t"] = dm.home_score + dm.away_score - dm.total
dm["res_m"] = (dm.home_score - dm.away_score) + dm.home_spread          # home margin minus (-spread)
mk = {"n_dev": int(len(dm)), "tot_bias": float(dm.res_t.mean()), "tot_sd": float(dm.res_t.std()), "marg_bias": float(dm.res_m.mean()), "marg_sd": float(dm.res_m.std())}
ev = ev.merge(lines[["game_id", "home_spread", "total", "home_ml", "away_ml"]], on="game_id", how="left")
ev["has_line"] = ev.total.notna()
# win prob from market: de-vigged moneylines when both exist, else normal cdf of spread / sd
def ml_p(h, a):
    ph = (-h / (-h + 100)) if h < 0 else (100 / (h + 100)); pa = (-a / (-a + 100)) if a < 0 else (100 / (a + 100))
    return ph / (ph + pa)
ev["mk_p"] = [ml_p(h, a) if (pd.notna(h) and pd.notna(a)) else (float(ndtr(-s / mk["marg_sd"])) if pd.notna(s) else np.nan)
              for h, a, s in zip(ev.home_ml, ev.away_ml, ev.home_spread)]
y_t = (ev.act_home + ev.act_away).to_numpy(float); y_m = (ev.act_home - ev.act_away).to_numpy(float); y_w = (y_m > 0).astype(float)
ev["crps_t_model"] = [crps_ens(np.array(s), y) for s, y in zip(ev.sim_total, y_t)]
ev["crps_m_model"] = [crps_ens(np.array(s), y) for s, y in zip(ev.sim_margin, y_m)]
ev["crps_t_flat"] = crps_norm(ev.flat_tot_mu.to_numpy(), ev.flat_tot_sd.to_numpy(), y_t)
mu_m_flat = np.where(ev.neutral, 0.0, ev.flat_marg_home_mu)
ev["crps_m_flat"] = crps_norm(mu_m_flat, ev.flat_marg_sd.to_numpy(), y_m)
ev["crps_t_mkt"] = np.where(ev.has_line, crps_norm(ev.total.fillna(0).to_numpy() + mk["tot_bias"], mk["tot_sd"], y_t), np.nan)
ev["crps_m_mkt"] = np.where(ev.has_line, crps_norm(-ev.home_spread.fillna(0).to_numpy() + mk["marg_bias"] * 0 - mk["marg_bias"] + 0.0, mk["marg_sd"], y_m), np.nan)
# NB: market margin centre = -home_spread - marg_bias? res_m = margin + spread  =>  margin = -spread + res_m, mean offset = marg_bias
ev["crps_m_mkt"] = np.where(ev.has_line, crps_norm(-ev.home_spread.fillna(0).to_numpy() + mk["marg_bias"], mk["marg_sd"], y_m), np.nan)
ev["brier_model"] = (ev.p_home - y_w) ** 2
ev["brier_flat"] = (ev.flat_p_home - y_w) ** 2
ev["brier_mkt"] = (ev.mk_p - y_w) ** 2
cl = lambda p: np.clip(p, 1e-4, 1 - 1e-4)
ev["ll_model"] = -(y_w * np.log(cl(ev.p_home)) + (1 - y_w) * np.log(1 - cl(ev.p_home)))
ev["ll_flat"] = -(y_w * np.log(cl(ev.flat_p_home)) + (1 - y_w) * np.log(1 - cl(ev.flat_p_home)))
ev["ll_mkt"] = -(y_w * np.log(cl(ev.mk_p)) + (1 - y_w) * np.log(1 - cl(ev.mk_p)))

def boot(d):
    d = np.asarray(d, float); d = d[~np.isnan(d)]
    if d.size == 0: return None
    idx = rng.integers(0, d.size, (2000, d.size)); bm = d[idx].mean(1)
    return {"n": int(d.size), "mean": float(d.mean()), "lo": float(np.percentile(bm, 2.5)), "hi": float(np.percentile(bm, 97.5))}
def block(sub, tag):
    o = {"n_games": int(len(sub))}
    for nm, mcol, fcol, kcol in (("total_crps", "crps_t_model", "crps_t_flat", "crps_t_mkt"), ("margin_crps", "crps_m_model", "crps_m_flat", "crps_m_mkt"),
                                  ("win_brier", "brier_model", "brier_flat", "brier_mkt"), ("win_logloss", "ll_model", "ll_flat", "ll_mkt")):
        o[nm] = {"model": float(sub[mcol].mean()), "flat": float(sub[fcol].mean()),
                 "model_minus_flat": boot(sub[mcol] - sub[fcol])}
        k = sub[kcol]
        if k.notna().any():
            both = sub[k.notna()]
            o[nm]["on_lined_games"] = {"n": int(len(both)), "model": float(both[mcol].mean()), "flat": float(both[fcol].mean()), "market": float(both[kcol].mean()),
                                       "model_minus_market": boot(both[mcol] - both[kcol]), "market_minus_flat": boot(both[kcol] - both[fcol])}
    # point errors + coverage
    o["total_bias"] = float((sub.m_total - (sub.act_home + sub.act_away)).mean()); o["margin_bias"] = float((sub.m_margin - (sub.act_home - sub.act_away)).mean())
    o["total_mae_mean"] = float((sub.m_total - (sub.act_home + sub.act_away)).abs().mean()); o["margin_mae_mean"] = float((sub.m_margin - (sub.act_home - sub.act_away)).abs().mean())
    o["total_rmse_mean"] = float(np.sqrt(((sub.m_total - (sub.act_home + sub.act_away)) ** 2).mean()))
    o["margin_rmse_mean"] = float(np.sqrt(((sub.m_margin - (sub.act_home - sub.act_away)) ** 2).mean()))
    cov = {}
    for lv in (0.5, 0.8, 0.9):
        lo, hi = (1 - lv) / 2, 1 - (1 - lv) / 2
        ct = [np.quantile(s, lo) <= y <= np.quantile(s, hi) for s, y in zip(sub.sim_total, (sub.act_home + sub.act_away))]
        cm = [np.quantile(s, lo) <= y <= np.quantile(s, hi) for s, y in zip(sub.sim_margin, (sub.act_home - sub.act_away))]
        cov[str(lv)] = {"total": float(np.mean(ct)), "margin": float(np.mean(cm))}
    o["interval_coverage"] = cov
    # PIT-free sd calibration: realised sd of z = (y - mean)/sim_sd
    sdt = np.array([np.std(s) for s in sub.sim_total]); sdm = np.array([np.std(s) for s in sub.sim_margin])
    o["z_sd"] = {"total": float(((sub.act_home + sub.act_away - sub.m_total) / sdt).std()), "margin": float(((sub.act_home - sub.act_away - sub.m_margin) / sdm).std()),
                 "mean_sim_sd_total": float(sdt.mean()), "mean_sim_sd_margin": float(sdm.mean())}
    # win calibration table + logistic slope
    q = pd.cut(sub.p_home, [0, .1, .2, .35, .5, .65, .8, .9, 1.0], include_lowest=True)
    ct = sub.assign(q=q, w=(sub.act_home > sub.act_away).astype(float)).groupby("q", observed=True).agg(n=("w", "size"), mean_p=("p_home", "mean"), freq=("w", "mean"))
    o["win_calibration"] = [{"bin": str(i), **{k: float(v) for k, v in r.items()}} for i, r in ct.iterrows()]
    lp = np.log(cl(sub.p_home) / (1 - cl(sub.p_home))).to_numpy(); w = (sub.act_home > sub.act_away).to_numpy(float)
    b = np.zeros(2)
    for _ in range(30):                                               # 2-parameter logistic recalibration (diagnostic only)
        X = np.c_[np.ones_like(lp), lp]; p = 1 / (1 + np.exp(-(X @ b))); W = p * (1 - p)
        b += np.linalg.solve((X * W[:, None]).T @ X + 1e-9 * np.eye(2), X.T @ (w - p))
    o["win_recal_diagnostic"] = {"intercept": float(b[0]), "slope": float(b[1])}
    # total/margin linear recalibration of the mean (diagnostic)
    for nm, mcol, y in (("total", "m_total", sub.act_home + sub.act_away), ("margin", "m_margin", sub.act_home - sub.act_away)):
        A = np.c_[np.ones(len(sub)), sub[mcol].to_numpy()]; co = np.linalg.lstsq(A, y.to_numpy(float), rcond=None)[0]
        o[f"{nm}_mean_recal_diagnostic"] = {"intercept": float(co[0]), "slope": float(co[1])}
    return o
out = {"market_sd_from_dev": mk, "all": block(ev, "all")}
exp = ev[(ev.n_train_home >= 5) & (ev.n_train_away >= 5)]
out["both_teams_ge5_games"] = block(exp, "ge5") if len(exp) > 30 else {"n_games": int(len(exp))}
out["non_neutral"] = block(ev[~ev.neutral], "nn"); out["neutral"] = block(ev[ev.neutral], "n")
first, second = ev[ev.date <= ev.date.sort_values().unique()[len(ev.date.unique()) // 2 - 1]], ev[ev.date > ev.date.sort_values().unique()[len(ev.date.unique()) // 2 - 1]]
out["first_half_of_eval_dates"] = block(first, "a"); out["second_half_of_eval_dates"] = block(second, "b")
out["eval_dates"] = [str(ev.date.min()), str(ev.date.max())]
out["pace_sigma_mean"] = float(ev.pace_sigma.mean())
(ROOT / "eval" / f"eval_summary{SUF}.json").write_text(json.dumps(out, indent=1))
ev.drop(columns=["sim_total", "sim_margin"]).to_parquet(ROOT / "eval" / f"eval_games_scored{SUF}.parquet")
def pr(k, o):
    print(k, o["n_games"], {m: (round(o[m]["model"], 3), round(o[m]["flat"], 3), (round(o[m]["on_lined_games"]["market"], 3) if "on_lined_games" in o[m] else None)) for m in ("total_crps", "margin_crps", "win_brier", "win_logloss")})
for k in ("all", "both_teams_ge5_games", "non_neutral", "neutral"):
    if "total_crps" in out[k]: pr(k, out[k])
