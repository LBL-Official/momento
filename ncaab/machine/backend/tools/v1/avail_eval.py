"""Availability layer evidence (2026-27 only, PIT, chronological). (1) p_plays: M0 table vs M1 logistic, walk-forward log loss / Brier / calibration.
(2) value of availability as a covariate on the six possession rates: held-out log loss of the 1.0.0 rate model with / without own_miss, opp_miss,
for EXPECTED (deployable, from M1) and REALISED (oracle: uses the game's own participation -> upper bound) missing-minutes share.
DEV = games <= DEV_LAST (priors chosen here), EVAL = later. Writes ROOT/avail/avail_eval.json."""
import json, sys, pathlib, math
import numpy as np, pandas as pd, duckdb
sys.path.insert(0, str(pathlib.Path(__file__).parent)); sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3]))
from common import *   # noqa
from ncaab_machine import estimation as E
from availability import participation as PA, pplays as PP
OUT = ROOT / "avail"; OUT.mkdir(exist_ok=True)
con = duckdb.connect(str(ROOT / "db/ncaab_stryke.duckdb"), read_only=True); con.execute("pragma memory_limit='2GB'")
pg = con.execute("""select p.game_id, strftime(g.date_et,'%Y-%m-%d') date, p.team_id, p.athlete_id, p.minutes, p.starter, p.did_not_play
                    from player_game p join games g using(game_id) where p.season='2026-27' and g.completed""").fetchdf()
pg["minutes"] = pg.minutes.fillna(0.0); pg["starter"] = pg.starter.fillna(False); pg["did_not_play"] = pg.did_not_play.fillna(False)
recs = PA.build(pg.to_dict("records"))
df = pd.DataFrame(recs); df = df[df.n_prior_team_games >= 2].reset_index(drop=True)
print("candidate rows", len(df), "mean played", df.played.mean().round(3), flush=True)
dates = sorted(df.date.unique()); dev_dates = [d for d in dates if d <= DEV_LAST]; ev_dates = [d for d in dates if d > DEV_LAST]
# ---- (1) p_plays walk-forward
def ll(y, p): p = np.clip(p, 1e-4, 1 - 1e-4); return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())
L2G = [1.0, 5.0, 20.0, 80.0]
def wf(model_fn, ds, start):
    P = {}
    for d in ds:
        tr = df[df.date < d]
        if d < start or len(tr) < 1500: continue
        te = df[df.date == d]
        P[d] = (te.index.to_numpy(), model_fn().fit(tr.to_dict("records")).predict(te.to_dict("records")))
    return P
def score(P):
    idx = np.concatenate([v[0] for v in P.values()]); p = np.concatenate([v[1] for v in P.values()]); y = df.loc[idx, "played"].to_numpy()
    return idx, p, y
dev_start = dev_dates[min(7, len(dev_dates) - 1)]
l2_scores = {}
for l2 in L2G:
    idx, p, y = score(wf(lambda: PP.M1(l2), dev_dates, dev_start)); l2_scores[l2] = ll(y, p)
best_l2 = min(l2_scores, key=l2_scores.get); print("M1 l2 dev", l2_scores, "->", best_l2, flush=True)
res = {"l2_dev": {str(k): v for k, v in l2_scores.items()}, "best_l2": best_l2}
Pm0 = wf(lambda: PP.M0(), dates, dev_dates[0]); Pm1 = wf(lambda: PP.M1(best_l2), dates, dev_dates[0])
for nm, ds in (("dev", dev_dates), ("eval", ev_dates)):
    a = {d: Pm0[d] for d in ds if d in Pm0}; b = {d: Pm1[d] for d in ds if d in Pm1}
    i0, p0, y = score(a); i1, p1, _ = score(b)
    d01 = None
    # paired bootstrap of log-loss difference M1-M0 over rows grouped by team-game
    eps = 1e-4; l0 = -(y * np.log(np.clip(p0, eps, 1 - eps)) + (1 - y) * np.log(1 - np.clip(p0, eps, 1 - eps))); l1 = -(y * np.log(np.clip(p1, eps, 1 - eps)) + (1 - y) * np.log(1 - np.clip(p1, eps, 1 - eps)))
    grp = df.loc[i0, ["team_id", "game_id"]].astype(str).agg("|".join, axis=1).to_numpy(); u, inv = np.unique(grp, return_inverse=True)
    diff = np.bincount(inv, weights=l1 - l0) / np.bincount(inv); rng = np.random.default_rng(20261203)
    bm = diff[rng.integers(0, diff.size, (2000, diff.size))].mean(1)
    res[nm] = {"n": int(len(y)), "base_rate": float(y.mean()), "logloss_M0": ll(y, p0), "logloss_M1": ll(y, p1), "logloss_const": ll(y, np.full_like(p1, y.mean())),
               "brier_M0": float(((p0 - y) ** 2).mean()), "brier_M1": float(((p1 - y) ** 2).mean()),
               "M1_minus_M0_logloss": {"mean": float(diff.mean()), "lo": float(np.percentile(bm, 2.5)), "hi": float(np.percentile(bm, 97.5))}}
    q = pd.cut(pd.Series(p1), [0, .1, .3, .5, .7, .9, .97, 1]); c = pd.DataFrame({"q": q, "p": p1, "y": y}).groupby("q", observed=True).agg(n=("y", "size"), p=("p", "mean"), f=("y", "mean"))
    res[nm]["M1_calibration"] = [{"bin": str(i), "n": int(r.n), "mean_p": float(r.p), "freq": float(r.f)} for i, r in c.iterrows()]
print(json.dumps({k: res[k] for k in ("dev", "eval")}, indent=0)[:1800], flush=True)
# ---- (2) missing-minutes covariate
exp_p = {}
for d, (idx, p) in Pm1.items():
    for i, pp in zip(idx, p): exp_p[i] = pp
sub = df[df.index.isin(exp_p)].copy(); sub["p"] = [exp_p[i] for i in sub.index]
ms = PP.team_missing_share(sub.to_dict("records"), sub.p.to_numpy())
rows = [r for r in team_rows()]
for r in rows:
    m = ms.get((r["team"], r["game_id"]))
    r["miss_exp"] = m["expected"] if m else np.nan; r["miss_real"] = m["realised"] if m else np.nan
    r["miss_usual"] = m["usual"] if m else np.nan
tg = {(r["team"], r["game_id"]): r for r in rows}
for r in rows:
    o = tg.get((r["opp"], r["game_id"]))
    r["opp_miss_exp"] = o["miss_exp"] if o else np.nan; r["opp_miss_real"] = o["miss_real"] if o else np.nan
rows = [r for r in rows if not (np.isnan(r["miss_exp"]) or np.isnan(r["opp_miss_exp"]))]
print("rows with availability", len(rows), "mean expected missing share", np.mean([r["miss_exp"] for r in rows]).round(4), "realised", np.mean([r["miss_real"] for r in rows]).round(4), flush=True)
dev = json.loads((ROOT / "dev_tuning.json").read_text()); BD = dev["block_days"]
def run(rate, ds, variant, tau_m):
    tot = cnt = 0.0
    for d in ds:
        tr = [r for r in rows if r["date"] < d]; te = [r for r in rows if r["date"] == d]
        if len(tr) < 400: continue
        teams = sorted({r["team"] for r in tr} | {r["opp"] for r in tr}); idx = {t: i for i, t in enumerate(teams)}; T = len(teams)
        cidx = E._conf_index(tr); C = len(cidx); anchor = min(E._date(r) for r in tr); blk = E._blocks(tr, anchor, BD); K = int(blk.max()) + 1; nd = K - 1
        te = [r for r in te if r["team"] in idx and r["opp"] in idx and r["team_conf"] in cidx and r["opp_conf"] in cidx]
        if not te: continue
        def X(rr, bl):
            M = E._design(rr, idx, bl, K, cidx)
            if variant == "none": return M
            a, b = ("miss_exp", "opp_miss_exp") if variant == "exp" else ("miss_real", "opp_miss_real")
            return np.c_[M, [10.0 * r[a] for r in rr], [10.0 * r[b] for r in rr]]      # share x10 so a unit coefficient is O(1)
        sn = np.array([E._rate_counts(r, rate) for r in tr], float); snt = np.array([E._rate_counts(r, rate) for r in te], float)
        prec = np.concatenate([[1e-6, 4.0], np.full(nd, 1 / dev["tau_drift"][rate] ** 2), np.full(2 * T, 1 / dev["tau"][rate] ** 2), np.full(2 * C, 1 / dev["tau_conf"][rate] ** 2)] + ([] if variant == "none" else [np.full(2, 1 / tau_m ** 2)]))
        th, _ = E._fit_logit_ridge(X(tr, blk), sn[:, 0], sn[:, 1], prec)
        p = np.clip(1 / (1 + np.exp(-(X(te, E._blocks(te, anchor, BD, cap=K - 1)) @ th))), 1e-6, 1 - 1e-6)
        tot += float(-(snt[:, 0] * np.log(p) + (snt[:, 1] - snt[:, 0]) * np.log(1 - p)).sum()); cnt += snt[:, 1].sum()
    return tot, cnt
dd = sorted({r["date"] for r in rows}); dev_o = [d for d in dd if d <= DEV_LAST][4:]; ev_o = [d for d in dd if d > DEV_LAST]
cov = {}
for rate in E.RATES:
    base_dev, nd_ = run(rate, dev_o, "none", 0)
    best = {}
    for var in ("exp", "real"):
        sc = {tm: run(rate, dev_o, var, tm)[0] for tm in (0.1, 0.5, 2.0)}; tm = min(sc, key=sc.get); best[var] = (tm, sc[tm] / nd_)
    base_ev, ne = run(rate, ev_o, "none", 0)
    e_ev = run(rate, ev_o, "exp", best["exp"][0])[0]; r_ev = run(rate, ev_o, "real", best["real"][0])[0]
    cov[rate] = {"dev_logloss_none": base_dev / nd_, "dev_logloss_exp": best["exp"][1], "dev_logloss_real": best["real"][1], "tau_exp": best["exp"][0], "tau_real": best["real"][0],
                 "eval_logloss_none": base_ev / ne, "eval_logloss_exp": e_ev / ne, "eval_logloss_oracle": r_ev / ne,
                 "eval_gain_exp": (base_ev - e_ev) / ne, "eval_gain_oracle": (base_ev - r_ev) / ne}
    print(rate, {k: (round(v, 5) if isinstance(v, float) else v) for k, v in cov[rate].items()}, flush=True)
res["rate_covariate"] = cov
res["missing_share"] = {"mean_expected": float(np.mean([r["miss_exp"] for r in rows])), "mean_realised": float(np.mean([r["miss_real"] for r in rows])),
                        "corr_expected_realised": float(np.corrcoef([r["miss_exp"] for r in rows], [r["miss_real"] for r in rows])[0, 1])}
(OUT / "avail_eval.json").write_text(json.dumps(res, indent=1, default=float))
