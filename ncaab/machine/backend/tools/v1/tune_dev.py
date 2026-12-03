"""DEV-block tuning for ncaab-machine-mcs1/1.0.0: prior sds (rolling-origin held-out binomial log-loss), pace prior,
duration quantiles, residual sd. Uses ONLY games dated <= DEV_LAST. Writes ROOT/dev_tuning.json."""
import json, math, sys, pathlib
import numpy as np, pandas as pd
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import estimation as E

rows = [r for r in team_rows() if r["date"] <= DEV_LAST]
dates = sorted({r["date"] for r in rows})
print("dev team-rows", len(rows), "games", len(rows) // 2, "dates", dates[0], dates[-1])
origins = [d for d in dates if sum(1 for r in rows if r["date"] < d) >= 500]
print("origins", origins)
GRID = [0.03, 0.08, 0.15, 0.25]
CGRID = [0.01, 0.1, 0.2, 0.4]
DGRID = [0.005, 0.03, 0.06]
BD = E.DEFAULT_HYPER["block_days"]
res = {}
for rate in E.RATES:
    scores = {(tau, tc, dr): 0.0 for tau in GRID for tc in CGRID for dr in DGRID}
    cnt = 0.0
    for d in origins:
        tr = [r for r in rows if r["date"] < d]; te = [r for r in rows if r["date"] == d]
        teams = sorted({r["team"] for r in tr} | {r["opp"] for r in tr}); idx = {t: i for i, t in enumerate(teams)}; T = len(teams)
        cidx = E._conf_index(tr); C = len(cidx)
        anchor = min(E._date(r) for r in tr); blk = E._blocks(tr, anchor, BD); K = int(blk.max()) + 1; nd = K - 1
        Xtr = E._design(tr, idx, blk, K, cidx)
        sn = np.array([E._rate_counts(r, rate) for r in tr], float)
        te = [r for r in te if r["team"] in idx and r["opp"] in idx and (r["team_conf"] in cidx) and (r["opp_conf"] in cidx)]
        Xte = E._design(te, idx, E._blocks(te, anchor, BD, cap=K - 1), K, cidx); snt = np.array([E._rate_counts(r, rate) for r in te], float)
        for tau in GRID:
            for tc in CGRID:
                for dr in DGRID:
                    prec = np.concatenate([[1e-6, 4.0], np.full(nd, 1 / dr ** 2), np.full(2 * T, 1 / tau ** 2), np.full(2 * C, 1 / tc ** 2)])
                    th, _ = E._fit_logit_ridge(Xtr, sn[:, 0], sn[:, 1], prec)
                    p = 1 / (1 + np.exp(-(Xte @ th))); p = np.clip(p, 1e-6, 1 - 1e-6)
                    scores[(tau, tc, dr)] += float(-(snt[:, 0] * np.log(p) + (snt[:, 1] - snt[:, 0]) * np.log(1 - p)).sum())
        cnt += snt[:, 1].sum()
    best = min(scores, key=scores.get)
    base = min(v for k, v in scores.items() if k[1] == 0.01)       # best WITHOUT a conference level
    res[rate] = {"best_tau": best[0], "best_conf": best[1], "best_drift": best[2], "no_conf_best_logloss": base / cnt,
                 "heldout_logloss_per_trial": {f"{k[0]}|{k[1]}|{k[2]}": v / cnt for k, v in scores.items()}}
    print(rate, "best", best, round(scores[best] / cnt, 5), "best without conf level", round(base / cnt, 5), flush=True)
PG = [0.01, 0.03, 0.05, 0.08]
pe = {(t, d): [] for t in PG for d in DGRID}
for d in origins:
    tr = [r for r in rows if r["date"] < d]; te = [r for r in rows if r["date"] == d]
    for tau in PG:
        for dr in DGRID:
            hy = {**E.DEFAULT_HYPER, "tau_pace": tau, "tau_drift": {**E.DEFAULT_HYPER["tau_drift"], "pace": dr}}
            cs = E.fit(tr, hyper=hy)
            seen = set(cs.teams)
            for i in range(0, len(te) - 1, 2):
                a, b = te[i], te[i + 1]
                if a["game_id"] != b["game_id"] or a["team"] not in seen or a["opp"] not in seen:
                    continue
                pred = cs.league["pace_per_reg"] * cs.teams[a["team"]]["pace_rel"][0] * cs.teams[a["opp"]]["pace_rel"][0]
                act = (E.pace_rows_target(a) + E.pace_rows_target(b)) / 2
                pe[(tau, dr)].append(math.log(act / pred))
pace_tab = {f"{k[0]}|{k[1]}": {"rmse": float(np.sqrt(np.mean(np.square(v)))), "mean": float(np.mean(v)), "n": len(v)} for k, v in pe.items()}
bestp = min(pe, key=lambda k: pace_tab[f"{k[0]}|{k[1]}"]["rmse"])
print("pace best", bestp, pace_tab[f"{bestp[0]}|{bestp[1]}"])
# duration quantiles (clipped to the 30 s shot-clock bound the kernel enforces)
dd = pd.read_parquet(PREP / "poss_dur.parquet")
dd = dd[dd.game_id.isin({r["game_id"] for r in rows})]
dur_q, dur_meta = {}, {}
name = {"fga": "fga", "ft_trip": "ft_trip", "turnover": "turnover"}
for o in name:
    x = dd[dd.outcome == o].dur.to_numpy()
    dur_meta[o] = {"n": int(x.size), "share_over_30s": float((x > 30).mean()), "mean": float(np.clip(x, 0, 30).mean())}
    dur_q[o] = [float(v) for v in np.quantile(np.clip(x, 0, 30), [0.10, 0.25, 0.50, 0.75, 0.90])]
print(dur_q, dur_meta)
# games length factor and modelled-share
g = games(); g = g[g.date <= DEV_LAST]
mean_game_min = float((40 + 5 * (g.periods - 2).clip(lower=0)).mean())
out = {"dev_last": DEV_LAST, "n_dev_games": int(len(rows) // 2), "origins": origins,
       "tau": {r: res[r]["best_tau"] for r in E.RATES}, "tau_drift": {**{r: res[r]["best_drift"] for r in E.RATES}, "pace": bestp[1]}, "tau_conf": {r: res[r]["best_conf"] for r in E.RATES},
       "tau_detail": res, "tau_pace": bestp[0], "pace_table": pace_tab, "block_days": BD,
       "duration_q": dur_q, "duration_meta": dur_meta, "mean_game_minutes": mean_game_min,
       "sd_log_residual_dev_heldout": pace_tab[f"{bestp[0]}|{bestp[1]}"]["rmse"]}
(ROOT / "dev_tuning.json").write_text(json.dumps(out, indent=1))
