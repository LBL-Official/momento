"""Starter-history experiment on college data (spec 3C). Walk-forward, PIT.

Methods compared on the SAME eligible team-games (all use the same base minutes model; they differ only in starter information):
  (a) verified pre-tip projected five     -> NO SOURCE in the store (starters are box-score flags with no receipt time): coverage 0, not scored
  (b) prior_five      previous-game starting five (known at the cutoff)
  (b+) start_history  previous five + start rate over prior games (NBA 'FULL' analogue; extra comparator)
  (c) team_only       no player-level starter information
  (o) oracle_realised_five  realised starters = OUTCOME LABEL, ceiling only, never a pregame method
Run: python -m roster.experiment --season 2026-27 --eval-start 2026-11-11
"""
from __future__ import annotations

import argparse, json, pathlib, time
import numpy as np
import pandas as pd

from . import history as H
from .model import MinutesModel, simulate_team, METHODS

OUT = H.ROOT / "roster"
Q = (0.1, 0.5, 0.9)


def crps_ens(x, y):
    """ensemble CRPS per column: x [S, n] samples, y [n] -> [n]"""
    xs = np.sort(x, axis=0); S = len(xs)
    t1 = np.abs(xs - y).mean(0)
    k = np.arange(1, S + 1)[:, None]
    t2 = (xs * (2 * k - S - 1)).sum(0) / (S * S)
    return t1 - t2


def normal_crps(mu, sd, y):
    from scipy.stats import norm
    z = (y - mu) / sd
    return sd * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi))


def eligible_flags(df):
    g = df.groupby(["game_id", "team_id"])
    e = g.agg(date=("date", "first"), n_tg=("n_tg", "first"), pool=("athlete_id", "size"), prev_five=("prev_start", "sum"), periods=("periods", "first"), on_roster=("on_roster", "sum")).reset_index()
    e["cov_team_only"] = e.pool >= 5
    e["cov_prior_five"] = (e.n_tg >= 1) & (e.prev_five >= 3)
    e["cov_verified_pretip"] = False
    e["eligible"] = e.cov_team_only & e.cov_prior_five & (e.n_tg >= 3)
    return e


def run(season, eval_start, n_sims=200, refit_days=3, seed=7, eval_end=None, sigma_scale=1.0, tag='', methods=("team_only", "prior_five", "start_history", "oracle_realised_five"), out=OUT, label="PRIMARY"):
    t0 = time.time(); out.mkdir(parents=True, exist_ok=True)
    pg, ro, tg = H.load()
    df, oop = H.build(pg, ro, season)
    df = df.merge(df.groupby(["game_id", "team_id"]).size().rename("pool_n").reset_index(), on=["game_id", "team_id"])
    elig = eligible_flags(df)
    dates = sorted(df.date.unique()); ev_dates = [d for d in dates if d >= eval_start and (eval_end is None or d <= eval_end)]
    team_games = df.groupby(["date", "game_id", "team_id"]).size().rename("n").reset_index()
    ot_df = tg[tg.season == season]
    rng_master = np.random.SeedSequence(seed)
    rows_out, snaps = [], []
    blocks = [ev_dates[i:i + refit_days] for i in range(0, len(ev_dates), refit_days)]
    for bi, block in enumerate(blocks):
        d0 = block[0]
        tr = df[(df.date < d0) & (df.n_tg >= 0)]
        gtr = team_games[team_games.date < d0]; otr = ot_df[ot_df.date < d0]
        # OTHER = PIT mean minutes of box-score players outside the pool, estimated on team-games that look like the eligible ones (n_tg>=3, pool>=5)
        ge = elig[(elig.date < d0) & (elig.n_tg >= 3) & (elig.pool >= 5)][["game_id", "team_id"]]
        oo = oop.merge(ge, on=["game_id", "team_id"]) if len(oop) else oop
        oop_pg = float(oo.y_min.sum()) / max(len(ge), 1)
        pper = otr.periods.fillna(2).to_numpy(); ot_p = np.array([(pper <= 2).mean(), (pper == 3).mean(), (pper >= 4).mean()])
        models = {m: MinutesModel(m).fit(tr, oop_pg, ot_p) for m in methods}
        for M in models.values(): M.sigma *= sigma_scale
        te = df[df.date.isin(block)]
        te = te.merge(elig[["game_id", "team_id", "eligible"]], on=["game_id", "team_id"])
        te = te[te.eligible]
        for (gid, tid), g in te.groupby(["game_id", "team_id"], sort=False):
            seedg = np.random.default_rng([seed, int(gid), int(tid)])
            actual = g.y_min.to_numpy(float)
            oop_actual = float(oop[(oop.game_id == gid) & (oop.team_id == tid)].y_min.sum())
            res = {}
            for m in methods:
                M = models[m]; p, mu = M.predict_rows(g)
                sims, nots = simulate_team(p, mu, M.sigma, M.oop_per_game, M.ot_probs, n_sims, np.random.default_rng([seed, int(gid), int(tid)]))
                res[m] = (sims, nots, p, mu)
            ref = res["team_only"][0][:, :-1].mean(0)
            rot = ref >= 5.0
            for m in methods:
                sims, nots, p, mu = res[m]
                S = sims[:, :-1]
                q = np.quantile(S, Q, axis=0)
                E = S.mean(0)
                cr = crps_ens(S, actual)
                top5 = set(np.argsort(-E)[:5]); st = set(np.where(g.y_start.to_numpy() > 0)[0]); top5min = set(np.argsort(-actual)[:5])
                rows_out.append(dict(season=season, game_id=gid, team_id=tid, date=g.date.iloc[0], method=m, n_pool=len(g), n_rot=int(rot.sum()), n_ot_actual=int(g.periods.iloc[0] - 2) if g.periods.iloc[0] and g.periods.iloc[0] > 2 else 0,
                    mae_all=float(np.abs(E - actual).mean()), mae_rot=float(np.abs(E - actual)[rot].mean()) if rot.any() else np.nan, se_rot=float(((E - actual) ** 2)[rot].mean()) if rot.any() else np.nan,
                    cov80=float(((actual >= q[0]) & (actual <= q[2]))[rot].mean()) if rot.any() else np.nan, width80=float((q[2] - q[0])[rot].mean()) if rot.any() else np.nan,
                    crps_rot=float(cr[rot].mean()) if rot.any() else np.nan, crps_all=float(cr.mean()),
                    top5_start_hit=len(top5 & st) / 5, top5_min_hit=len(top5 & top5min) / 5,
                    other_mae=float(abs(sims[:, -1].mean() - oop_actual)), other_mean=float(sims[:, -1].mean()), other_actual=oop_actual,
                    sum_err=float(np.abs(sims.sum(1) - (200 + 25 * nots)).max()),
                    # downstream roster-implied scoring index per 200 minutes (points) and its simulation spread
                    idx_mean=float(((sims[:, :-1] * g.ppm.to_numpy()).sum(1) + sims[:, -1] * H.PPM_PRIOR_RATE).__truediv__((200 + 25 * nots) / 200).mean()),
                    idx_var=float(((sims[:, :-1] * g.ppm.to_numpy()).sum(1) + sims[:, -1] * H.PPM_PRIOR_RATE).__truediv__((200 + 25 * nots) / 200).var()),
                    idx_typ=float((g.mean_min_typ * g.ppm).sum() + max(200 - g.mean_min_typ.sum(), 0) * H.PPM_PRIOR_RATE)))
                for i, (aid, nm) in enumerate(zip(g.athlete_id, g.name)):
                    snaps.append((season, gid, tid, m, aid, nm, float(p[i]), float(mu[i]), float(E[i]), float(q[0, i]), float(q[1, i]), float(q[2, i]), float(actual[i])))
        print(f"block {bi + 1}/{len(blocks)} {d0} rows {len(rows_out)} {time.time() - t0:.0f}s", flush=True)
    res_df = pd.DataFrame(rows_out)
    snap_df = pd.DataFrame(snaps, columns=["season", "game_id", "team_id", "method", "athlete_id", "name", "p_play", "mu_play", "e_min", "q10", "q50", "q90", "y_min_label"])
    res_df.to_parquet(out / f"exp_team_games_{season}{tag}.parquet"); snap_df.to_parquet(out / f"exp_player_preds_{season}{tag}.parquet")
    elig.to_parquet(out / f"coverage_team_games_{season}.parquet")
    return df, elig, res_df, snap_df


def summarize(season, elig, res_df, eval_start, label):
    allg = elig
    win = elig[elig.date >= eval_start]
    cov = {"label": label, "season": season, "eval_start": eval_start,
           "team_games_all": int(len(allg)), "team_games_eval_window": int(len(win)),
           "coverage_all_games": {k: float(allg[c].mean()) for k, c in [("verified_pretip_five", "cov_verified_pretip"), ("prior_five", "cov_prior_five"), ("team_only", "cov_team_only")]},
           "coverage_eval_window": {k: float(win[c].mean()) for k, c in [("verified_pretip_five", "cov_verified_pretip"), ("prior_five", "cov_prior_five"), ("team_only", "cov_team_only")]},
           "n_verified_pretip_five_games": int(allg.cov_verified_pretip.sum()),
           "eligible_team_games_eval": int(win.eligible.sum()), "eligible_share_eval_window": float(win.eligible.mean())}
    tab = {}
    base = res_df[res_df.method == "team_only"].set_index(["game_id", "team_id"])
    for m, g in res_df.groupby("method"):
        gi = g.set_index(["game_id", "team_id"])
        d = {"n_team_games": int(len(g)), "mae_all": g.mae_all.mean(), "mae_rot": g.mae_rot.mean(), "rmse_rot": float(np.sqrt(g.se_rot.mean())), "crps_rot": g.crps_rot.mean(),
             "cov80_rot": g.cov80.mean(), "width80_rot": g.width80.mean(), "top5_start_hit": g.top5_start_hit.mean(), "top5_min_hit": g.top5_min_hit.mean(), "other_mae": g.other_mae.mean(), "sum_err_max": g.sum_err.max()}
        if m != "team_only":
            rng = np.random.default_rng(11); games = g.game_id.unique(); a = g.groupby("game_id").mae_rot.mean(); b = base.reset_index().groupby("game_id").mae_rot.mean().reindex(a.index)
            diff = (a - b).to_numpy(); bs = [diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(2000)]
            d["mae_rot_minus_team_only"] = float(diff.mean()); d["mae_rot_minus_team_only_ci95"] = [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]
            a = g.groupby("game_id").crps_rot.mean(); b = base.reset_index().groupby("game_id").crps_rot.mean().reindex(a.index); diff = (a - b).to_numpy()
            bs = [diff[rng.integers(0, len(diff), len(diff))].mean() for _ in range(2000)]
            d["crps_rot_minus_team_only"] = float(diff.mean()); d["crps_rot_minus_team_only_ci95"] = [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))]
        tab[m] = {k: (float(v) if isinstance(v, (np.floating, float)) else v) for k, v in d.items()}
    return {"coverage": cov, "minutes": tab}


def downstream(res_df, season, m1_path, split_date):
    """Team-score distributions: M1 saved team means vs M1 + b * (roster-implied scoring index - typical-roster index). b fitted on M1 games BEFORE split_date, scored after."""
    m1 = pd.read_parquet(m1_path)
    m1 = m1.assign(date=pd.to_datetime(m1.date).dt.strftime("%Y-%m-%d"))
    rows = []
    for r in m1.itertuples():
        mu_h = (r.m_total + r.m_margin) / 2; mu_a = (r.m_total - r.m_margin) / 2
        rows.append((r.game_id, r.home, r.date, mu_h, r.act_home)); rows.append((r.game_id, r.away, r.date, mu_a, r.act_away))
    t = pd.DataFrame(rows, columns=["game_id", "team_id", "date", "mu_m1", "y"]); t["game_id"] = t.game_id.astype(str); t["team_id"] = t.team_id.astype(str)
    r2 = res_df.copy(); r2["game_id"] = r2.game_id.astype(str); r2["team_id"] = r2.team_id.astype(str)
    out = {}
    for m, g in r2.groupby("method"):
        j = t.merge(g[["game_id", "team_id", "idx_mean", "idx_var", "idx_typ"]], on=["game_id", "team_id"])
        j["delta"] = j.idx_mean - j.idx_typ; j["resid"] = j.y - j.mu_m1
        tr, te = j[j.date < split_date], j[j.date >= split_date]
        if len(tr) < 50 or len(te) < 50: out[m] = {"n_train": len(tr), "n_test": len(te)}; continue
        X = np.c_[np.ones(len(tr)), tr.delta]; w = np.linalg.lstsq(X, tr.resid, rcond=None)[0]
        res_sd = float(np.std(tr.resid - X @ w)); sd0 = float(np.std(tr.resid))
        c_raw = normal_crps(te.mu_m1.to_numpy(), sd0, te.y.to_numpy())             # M1 team mean as saved + empirical sd
        a0 = float(tr.resid.mean()); sdb = float(np.std(tr.resid - a0))
        c0 = normal_crps(te.mu_m1.to_numpy() + a0, sdb, te.y.to_numpy())           # M1 + train-mean bias correction (the fair baseline for the roster term)
        mu1 = te.mu_m1.to_numpy() + w[0] + w[1] * te.delta.to_numpy(); sd1 = np.sqrt(res_sd ** 2 + (w[1] ** 2) * te.idx_var.to_numpy())
        c1 = normal_crps(mu1, sd1, te.y.to_numpy())
        # paired game-level bootstrap (games keep both teams)
        d = pd.DataFrame({"g": te.game_id.to_numpy(), "d": c1 - c0}).groupby("g").d.mean().to_numpy(); rng = np.random.default_rng(5)
        bs = [d[rng.integers(0, len(d), len(d))].mean() for _ in range(2000)]
        out[m] = {"n_train_team_games": int(len(tr)), "n_test_team_games": int(len(te)), "coef_intercept": float(w[0]), "coef_delta": float(w[1]), "sd_m1_only": sd0, "sd_with_roster": float(sd1.mean()),
                  "mae_m1": float(np.abs(te.y - te.mu_m1).mean()), "mae_m1_bias_corrected": float(np.abs(te.y - te.mu_m1 - a0).mean()), "mae_roster": float(np.abs(te.y - mu1).mean()), "crps_m1_raw": float(c_raw.mean()), "crps_m1_bias_corrected": float(c0.mean()), "crps_roster": float(c1.mean()), "bias_intercept_only": a0,
                  "crps_diff_vs_bias_corrected_m1": float(d.mean()), "crps_diff_ci95": [float(np.percentile(bs, 2.5)), float(np.percentile(bs, 97.5))], "corr_delta_resid_test": float(np.corrcoef(te.delta, te.resid)[0, 1]),
                  "delta_sd": float(te.delta.std())}
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--season", default="2026-27"); ap.add_argument("--dev-start", default="2026-11-11"); ap.add_argument("--eval-start", default="2026-11-18")
    ap.add_argument("--label", default="PRIMARY"); ap.add_argument("--n-sims", type=int, default=150); ap.add_argument("--split", default="2026-11-25"); ap.add_argument("--kappas", default="0.35,0.5,0.65,0.8,1.0"); ap.add_argument("--eval-end", default=None)
    a = ap.parse_args()
    dev_end = (pd.Timestamp(a.eval_start) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")
    dev = {}
    for k in [float(x) for x in a.kappas.split(",")]:       # sigma scale chosen on the DEV window only (dev-start..eval-start-1), by closeness of 80% coverage
        _, _, r, _ = run(a.season, a.dev_start, a.n_sims, eval_end=dev_end, sigma_scale=k, tag=f"_dev_k{k}", out=OUT)
        g = r[r.method == "team_only"]; dev[k] = {"cov80": float(g.cov80.mean()), "crps": float(g.crps_rot.mean()), "width": float(g.width80.mean()), "n": int(len(g))}
    kappa = min(dev, key=lambda k: abs(dev[k]["cov80"] - 0.8))
    print("dev", dev, "-> kappa", kappa, flush=True)
    df, elig, res_df, snap_df = run(a.season, a.eval_start, a.n_sims, sigma_scale=kappa, eval_end=a.eval_end)
    out = summarize(a.season, elig, res_df, a.eval_start, a.label)
    out["sigma_scale"] = {"dev_window": [a.dev_start, dev_end], "dev_results": {str(k): v for k, v in dev.items()}, "chosen": kappa}
    m1 = H.ROOT / "eval" / "eval_games_scored.parquet"
    if a.season == "2026-27" and m1.exists():
        out["downstream_team_score"] = downstream(res_df, a.season, m1, a.split)
    p = OUT / f"experiment_{a.season}.json"; p.write_text(json.dumps(out, indent=1, default=float)); print(json.dumps(out["minutes"], indent=1, default=float))
