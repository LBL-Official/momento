"""HALF_PERSIST evaluation: persistence-shrunk first-half residual vs the team-form prior, fitted on DEV only, scored on EVAL against PRIOR_ONLY, PRIOR_SCORE, FULL
(same rows, same metrics as ldirect/run.py) with a game-clustered bootstrap CI of the MAE difference vs PRIOR_ONLY.
    python -m ldirect.run_persist
Writes ~/MomentoArchive/ncaab/machine/live/direct/persist_eval.json. Reads the cached rows from ldirect.run; refits PRIOR_SCORE / FULL with the l2 chosen in direct_eval.json.
"""
from __future__ import annotations
import json, pathlib, pickle
import numpy as np
from lcommon.analyze import boot
from . import model as M
from .run import OUT, crps, S

STUDY_PERSISTENCE = 0.22      # HALFTIME_TOTALS_STUDY pooled total-points persistence [0.16, 0.28]


def sample_total(m, sub, seed0):
    """Vectorised equivalent of Direct.sample for the regulation remaining total: (CRPS, in50, in90, width90) arrays."""
    mh, ma = m.mean(sub)
    k0 = np.searchsorted(M.BUCKETS, sub["elapsed_s"].to_numpy(float), side="right") - 1
    cr, i50, i90, w90 = [], [], [], []
    y = (sub.home_rem + sub.away_rem).to_numpy(float)
    for i in range(len(sub)):
        rng = np.random.default_rng(seed0 + i)
        k = min(m.resid, key=lambda x: abs(x - int(k0[i])))
        e = m.resid[k][rng.integers(0, len(m.resid[k]), S)]
        s = np.maximum(np.rint(mh[i] + e[:, 0]), 0) + np.maximum(np.rint(ma[i] + e[:, 1]), 0)
        cr.append(crps(s, y[i]))
        q = np.quantile(s, [0.05, 0.25, 0.75, 0.95])
        i50.append(q[1] <= y[i] <= q[2]); i90.append(q[0] <= y[i] <= q[3]); w90.append(q[3] - q[0])
    return np.array(cr), np.array(i50), np.array(i90), np.array(w90)


def metrics(m, sub):
    mh, ma = m.mean(sub)
    ae = {"total": np.abs(mh + ma - (sub.home_rem + sub.away_rem)).to_numpy(), "home": np.abs(mh - sub.home_rem).to_numpy(),
          "away": np.abs(ma - sub.away_rem).to_numpy(), "margin": np.abs((mh - ma) - (sub.home_rem - sub.away_rem)).to_numpy()}
    cr, i50, i90, w90 = sample_total(m, sub, 11)
    out = {f"{k}_mae": float(v.mean()) for k, v in ae.items()}
    out.update(total_crps=float(cr.mean()), cover50=float(i50.mean()), cover90=float(i90.mean()), width90=float(w90.mean()))
    return out, ae


def main():
    dev, ev = pickle.load(open(OUT / "rows_dev.pkl", "rb")), pickle.load(open(OUT / "rows_eval.pkl", "rb")).reset_index(drop=True)
    sel = json.loads((OUT / "direct_eval.json").read_text())["selection"]
    models = {"PRIOR_ONLY": M.PriorOnly.fit(dev), "PRIOR_SCORE": M.Direct.fit(dev, "PRIOR_SCORE", sel["PRIOR_SCORE"]["chosen_l2"]),
              "FULL": M.Direct.fit(dev, "FULL", sel["FULL"]["chosen_l2"]), "HALF_PERSIST": M.HalfPersist.fit(dev)}
    ht = dev[dev.kind == "HALFTIME"]
    bt, bm, xt, xm, r = M.persist_terms(ht)
    yt = (ht.home_rem + ht.away_rem).to_numpy(float) - bt
    ym = (ht.home_rem - ht.away_rem).to_numpy(float) - bm
    ht_fit = {"n": len(ht), "b_total_halftime_only_through_origin": float((xt @ yt) / (xt @ xt)), "b_margin_halftime_only_through_origin": float((xm @ ym) / (xm @ xm))}
    res = {"coefficients_dev": models["HALF_PERSIST"].coef, "halftime_only_fit": ht_fit, "study_total_persistence": {"value": STUDY_PERSISTENCE, "ci95": [0.16, 0.28]},
           "rows": {"dev": len(dev), "eval": len(ev), "eval_games": int(ev.game_id.nunique())}, "eval": {}}
    for kind in ("ALL", "HALFTIME", "TV_TIMEOUT"):
        sub = ev if kind == "ALL" else ev[ev.kind == ("HALFTIME" if kind == "HALFTIME" else "MEDIA_TIMEOUT")].reset_index(drop=True)
        o, ae = {"n": len(sub), "n_games": int(sub.game_id.nunique())}, {}
        for n, m in models.items():
            o[n], ae[n] = metrics(m, sub)
        g = sub.game_id.to_numpy()
        for n in ("PRIOR_SCORE", "FULL", "HALF_PERSIST"):
            o[n]["mae_diff_vs_PRIOR_ONLY"] = {k: {"mean": float((ae[n][k] - ae["PRIOR_ONLY"][k]).mean()), "ci95": list(boot(ae[n][k] - ae["PRIOR_ONLY"][k], g))} for k in ("total", "margin")}
        o["HALF_PERSIST"]["mae_diff_vs_FULL"] = {k: {"mean": float((ae["HALF_PERSIST"][k] - ae["FULL"][k]).mean()), "ci95": list(boot(ae["HALF_PERSIST"][k] - ae["FULL"][k], g))} for k in ("total", "margin")}
        res["eval"][kind] = o
    (OUT / "persist_eval.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({k: res[k] for k in ("coefficients_dev", "halftime_only_fit")}, indent=1))
    for k, o in res["eval"].items():
        print(k, o["n"], o["n_games"])
        for n in models:
            x = o[n]
            print("  ", n, {a: round(b, 3) for a, b in x.items() if not isinstance(b, dict)})
        print("   HP vs PO", o["HALF_PERSIST"]["mae_diff_vs_PRIOR_ONLY"])


if __name__ == "__main__":
    main()
