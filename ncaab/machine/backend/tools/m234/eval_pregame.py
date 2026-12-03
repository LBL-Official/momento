"""Walk-forward (rolling-origin) DEV evaluation of the NCAAB M2/M3 pregame models on 2026-27 (the M1 eval block 2026-11-18..11-30 by default).
For every eval date D: fit on games dated < D only (PIT), forecast D's games, record. Nothing is tuned on these games; hyper-parameters are the
fixed constants in each model file (chosen a priori, see docs). Usage:  python eval_pregame.py m2|m3 [first_date] [last_date]"""
from __future__ import annotations

import datetime as dt
import importlib
import importlib.util
import json
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parent))
from ncaab_machine import m234_common as C   # noqa: E402
import score as S                            # noqa: E402

OUT = Path.home() / "MomentoArchive" / "ncaab" / "machine" / "m234" / "eval"


def load_model_module(name: str):
    root = HERE.parents[3] / name
    pkg = f"ncaab_ext_{name}"
    spec = importlib.util.spec_from_file_location(pkg, root / "__init__.py", submodule_search_locations=[str(root)])
    m = importlib.util.module_from_spec(spec); sys.modules[pkg] = m; spec.loader.exec_module(m)
    return importlib.import_module(f"{pkg}.model")


def ridge_baseline(T, mod):
    from sklearn.linear_model import LogisticRegression, Ridge
    X, vec = mod.design(T); mu, sd = X.mean(0), X.std(0) + 1e-9; Z = (X - mu) / sd
    lg = LogisticRegression(C=0.05, max_iter=500).fit(Z, T["y_win"])
    rm, rt = Ridge(alpha=50.0).fit(Z, T["y_margin"]), Ridge(alpha=50.0).fit(Z, T["y_total"])
    return lambda x: (lambda z: {"p": float(lg.predict_proba(z)[0, 1]), "margin": float(rm.predict(z)[0]), "total": float(rt.predict(z)[0])})((vec(x) - mu) / sd)


def run(name: str, first: dt.date, last: dt.date, db=None):
    mod = load_model_module(name)
    hist = C.load_history(db)
    names = mod.FEATURES
    rows, skipped = [], {"cold_start": 0, "not_eligible": 0}
    d = first
    t0 = time.time()
    while d <= last:
        games = [g for g in hist.games if g.date == d]
        if games:
            T = C.training_table(hist, d, mod.feat_fn)
            try:
                bundle = mod.fit_bundle(hist, d) if name == "m4" else mod.fit_bundle(T, seed=0)
            except Exception as e:     # NotEligible
                skipped["not_eligible"] += len(games); print(d, "not eligible:", e); d += dt.timedelta(days=1); continue
            rb = ridge_baseline(T, mod)
            base = (float(T["y_win"].mean()), float(T["y_margin"].mean()), float(T["y_total"].mean()))
            for g in games:
                x = mod.feat_fn(hist, g.home, g.away, g.date, g.neutral, None)
                if x is None:
                    skipped["cold_start"] += 1; continue
                if name == "m4":
                    sim = mod.simulate(bundle, x["vh"], x["va"], 2000, int(g.gid) % (2**31), neutral=g.neutral)
                    f = mod.forecast_from_sims(sim)
                    r = {"p_home": f["p_home"], "margin": f["margin"], "total": f["total"], "ens_sd": f["p_se"]}
                else:
                    r = mod.predict_row(bundle, x)
                rows.append({"gid": g.gid, "date": d.isoformat(), "p": r["p_home"], "raw_p": r.get("p_raw"), "margin": r["margin"]["mean"], "total": r["total"]["mean"],
                             "margin_q": r["margin"], "total_q": r["total"], "ens_sd": r.get("ens_sd"),
                             "flat": {"p": base[0], "margin": base[1], "total": base[2]}, "ridge": rb(x), "n_train": bundle.get("n_train", bundle.get("n_games")),
                             "y_win": 1.0 if g.hp > g.ap else 0.0, "y_margin": float(g.hp - g.ap), "y_total": float(g.hp + g.ap)})
        d += dt.timedelta(days=1)
    res = {"model": name, "version": mod.VERSION, "first": first.isoformat(), "last": last.isoformat(), "skipped": skipped, "elapsed_s": time.time() - t0,
           "data_fingerprint": hist.fingerprint(), "season": "2026-27", "scores": S.score(rows)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}_{mod.VERSION}_walkforward.json").write_text(json.dumps({"summary": res, "rows": rows}, default=float))
    return res


if __name__ == "__main__":
    name = sys.argv[1]
    first = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.date(2026, 11, 18)
    last = dt.date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else dt.date(2026, 11, 30)
    print(json.dumps(run(name, first, last), indent=1, default=float))
