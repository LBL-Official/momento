"""DEV-only tuning for release 1.1.0: prior sd of the team-specific home deviation (tau_hteam) and of the schedule covariates (tau_cov),
per rate, rolling-origin held-out binomial log-loss, other priors fixed at the 1.0.0 values. Games <= DEV_LAST only.
Writes ROOT/dev_tuning_ctx.json."""
import json, sys, pathlib
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from common import *   # noqa
from ncaab_machine import estimation as E, context as CX
dev = json.loads((ROOT / "dev_tuning.json").read_text())
rows = CX.add_context(team_rows())
rows = [r for r in rows if r["date"] <= DEV_LAST]
dates = sorted({r["date"] for r in rows})
origins = [d for d in dates if sum(1 for r in rows if r["date"] < d) >= 500]
HG = [0.005, 0.02, 0.05, 0.1]; CG = [0.005, 0.03, 0.08, 0.2]
BD = dev["block_days"]; res = {}
for rate in E.RATES:
    sc = {(h, c): 0.0 for h in HG for c in CG}; cnt = 0.0
    for d in origins:
        tr = [r for r in rows if r["date"] < d]; te = [r for r in rows if r["date"] == d]
        teams = sorted({r["team"] for r in tr} | {r["opp"] for r in tr}); idx = {t: i for i, t in enumerate(teams)}; T = len(teams)
        cidx = E._conf_index(tr); C = len(cidx)
        anchor = min(E._date(r) for r in tr); blk = E._blocks(tr, anchor, BD); K = int(blk.max()) + 1; nd = K - 1
        te = [r for r in te if r["team"] in idx and r["opp"] in idx and r["team_conf"] in cidx and r["opp_conf"] in cidx]
        Xtr = E._design(tr, idx, blk, K, cidx, True, True); Xte = E._design(te, idx, E._blocks(te, anchor, BD, cap=K - 1), K, cidx, True, True)
        sn = np.array([E._rate_counts(r, rate) for r in tr], float); snt = np.array([E._rate_counts(r, rate) for r in te], float)
        P = len(CX.CTX_FEATURES)
        for h in HG:
            for c in CG:
                prec = np.concatenate([[1e-6, 4.0], np.full(nd, 1 / dev["tau_drift"][rate] ** 2), np.full(2 * T, 1 / dev["tau"][rate] ** 2),
                                       np.full(2 * C, 1 / dev["tau_conf"][rate] ** 2), np.full(T, 1 / h ** 2), np.full(P, 1 / c ** 2)])
                th, _ = E._fit_logit_ridge(Xtr, sn[:, 0], sn[:, 1], prec)
                p = np.clip(1 / (1 + np.exp(-(Xte @ th))), 1e-6, 1 - 1e-6)
                sc[(h, c)] += float(-(snt[:, 0] * np.log(p) + (snt[:, 1] - snt[:, 0]) * np.log(1 - p)).sum())
        cnt += snt[:, 1].sum()
    best = min(sc, key=sc.get); base = sc[(0.005, 0.005)]
    best_h_only = min((v, k) for k, v in sc.items() if k[1] == 0.005); best_c_only = min((v, k) for k, v in sc.items() if k[0] == 0.005)
    res[rate] = {"tau_hteam": best[0], "tau_cov": best[1], "logloss_best": sc[best] / cnt, "logloss_none": base / cnt,
                 "logloss_home_team_only": best_h_only[0] / cnt, "logloss_cov_only": best_c_only[0] / cnt}
    print(rate, res[rate], flush=True)
out = {"dev_last": DEV_LAST, "tau_hteam": {r: res[r]["tau_hteam"] for r in E.RATES}, "tau_cov": {r: res[r]["tau_cov"] for r in E.RATES}, "detail": res}
(ROOT / "dev_tuning_ctx.json").write_text(json.dumps(out, indent=1))
