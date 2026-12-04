"""Fit (DEV) and evaluate (EVAL) the direct remaining-score model. Chronological: train <= 2026-11-10, selection on 2026-11-11..17 (DEV hold), refit on all DEV,
score on EVAL (>= 2026-11-18, never fitted on). Writes artifacts/direct_models.npz + ~/MomentoArchive/ncaab/machine/live/direct/direct_eval.json.
    python -m ldirect.run
"""
from __future__ import annotations
import json, pathlib, pickle, sys, time
import numpy as np
import pandas as pd
from lcommon.fit_constants import ROOT, DEV_LAST, load as load_consts
from . import data as D, model as M

OUT = pathlib.Path.home() / "MomentoArchive/ncaab/machine/live/direct"
TRAIN_LAST = "2026-11-10"
S = 400


def crps(samples, y):
    s = np.sort(samples)
    n = len(s)
    return float(np.mean(np.abs(s - y)) - np.sum((2 * np.arange(1, n + 1) - n - 1) * s) / (n * n))


def games(prep, lo=None, hi=None):
    g = pd.read_parquet(prep / "games.parquet")
    g["date"] = g["date"].astype(str).str[:10]
    if lo:
        g = g[g.date >= lo]
    if hi:
        g = g[g.date <= hi]
    return g.to_dict("records")


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    c = load_consts()
    form = D.form_table()
    db = ROOT / "db/ncaab_stryke.duckdb"
    f_dev, f_ev = OUT / "rows_dev.pkl", OUT / "rows_eval.pkl"
    if not f_dev.exists():
        pickle.dump(D.build(db, games(ROOT / "prep", None, DEV_LAST), form, c), open(f_dev, "wb"))
    if not f_ev.exists():
        pickle.dump(D.build(db, games(ROOT / "prep", "2026-11-18", "2026-11-30"), form, c), open(f_ev, "wb"))
    dev, ev = pickle.load(open(f_dev, "rb")), pickle.load(open(f_ev, "rb"))
    dev = dev[(dev.n_prior_h >= 1) & (dev.n_prior_a >= 1)] if False else dev
    tr, ho = dev[dev.date <= TRAIN_LAST], dev[dev.date > TRAIN_LAST]
    res = {"rows": {"train": len(tr), "dev_hold": len(ho), "eval": len(ev), "eval_games": int(ev.game_id.nunique()), "train_games": int(tr.game_id.nunique())}, "selection": {}, "eval": {}}
    best = {}
    for v in M.FEATS:
        sc = {}
        for l2 in (1.0, 3.0, 10.0, 30.0, 100.0):
            m = M.Direct.fit(tr, v, l2)
            mh, ma = m.mean(ho)
            sc[l2] = float(np.mean(np.abs((mh + ma) - (ho.home_rem + ho.away_rem))))
        best[v] = min(sc, key=sc.get)
        res["selection"][v] = {"dev_hold_total_mae_by_l2": sc, "chosen_l2": best[v]}
    models = {v: M.Direct.fit(dev, v, best[v]) for v in M.FEATS}         # refit on all DEV, then frozen
    # ---- EVAL scoring
    rng_seed = 11
    base = {"PACE_EXTRAPOLATION": lambda d: (d.total / np.maximum(d.elapsed_s, 1) * d.rem_s).to_numpy(float),
            "PRIOR_ONLY": lambda d: (d.prior_total * d.rem_s / 2400.0).to_numpy(float)}
    ev = ev.reset_index(drop=True)
    for kind in ("ALL", "HALFTIME", "TV_TIMEOUT"):
        sub = ev if kind == "ALL" else ev[ev.kind == ("HALFTIME" if kind == "HALFTIME" else "MEDIA_TIMEOUT")]
        y_tot = (sub.home_rem + sub.away_rem).to_numpy(float)
        o = {"n": len(sub), "n_games": int(sub.game_id.nunique())}
        for name, fn in base.items():
            o[name] = {"total_mae": float(np.mean(np.abs(fn(sub) - y_tot)))}
        for v, m in models.items():
            mh, ma = m.mean(sub)
            o[v] = {"total_mae": float(np.mean(np.abs(mh + ma - y_tot))), "home_mae": float(np.mean(np.abs(mh - sub.home_rem))), "away_mae": float(np.mean(np.abs(ma - sub.away_rem))),
                    "margin_mae": float(np.mean(np.abs((mh - ma) - (sub.home_rem - sub.away_rem))))}
            cr, cov50, cov90, wid90 = [], [], [], []
            for i, (_, r) in enumerate(sub.iterrows()):
                hr, ar, oh, oa = m.sample(r.to_frame().T.astype({"rem_s": float}), S, rng_seed + i)
                s = hr + ar
                cr.append(crps(s, y_tot[i]))
                q = np.quantile(s, [0.05, 0.25, 0.75, 0.95])
                cov50.append(q[1] <= y_tot[i] <= q[2]); cov90.append(q[0] <= y_tot[i] <= q[3]); wid90.append(q[3] - q[0])
            o[v].update(total_crps=float(np.mean(cr)), cover50=float(np.mean(cov50)), cover90=float(np.mean(cov90)), width90=float(np.mean(wid90)))
        res["eval"][kind] = o
    np.savez_compressed(pathlib.Path(__file__).with_name("artifacts") / "direct_models.npz",
                        **{f"{v}_{k}": getattr(m, k) for v, m in models.items() for k in ("bh", "ba")}, **{f"{v}_resid_{b}": r for v, m in models.items() for b, r in m.resid.items()},
                        **{f"{v}_ot": m.ot for v, m in models.items()})
    res["models"] = {v: m.meta | {"l2": m.l2, "features": M.FEATS[v]} for v, m in models.items()}
    (OUT / "direct_eval.json").write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({"rows": res["rows"], "selection": {k: v["chosen_l2"] for k, v in res["selection"].items()}}, indent=1))
    for k, o in res["eval"].items():
        print(k, o["n"], {n: round(x["total_mae"], 2) for n, x in o.items() if isinstance(x, dict)}, {v: (round(o[v]["total_crps"], 2), round(o[v]["cover90"], 2)) for v in M.FEATS})


if __name__ == "__main__":
    main()
