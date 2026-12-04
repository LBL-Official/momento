"""Measure and (with --write) enable the LABELLED partial-history rule of M2 / M3 / M4.
Walk-forward 2026-27 (dates first..last, default 11-10..12-01): fit each model as served; for every game the served rule REFUSES (a side below the model's
minimum history, including sides with no earlier game) forecast it with the partial rule (sides shrunk toward / replaced by the cold-group prior, M3 pads the
missing sequence slots) and score against flat and M1. The predictive-spread inflation factor of the rule = RMS(actual - point forecast) / RMS(stated predictive sd)
on those games (floored at 1), separately for margin and total. --write stores it in <model dir>/partial_rule.json (the models read that file; no file = rule off).
Usage: python partial_experiment.py m2|m3|m4 [first] [last] [--write]"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_pregame as EP   # noqa: E402
import score as S           # noqa: E402
from ncaab_machine import m234_common as C   # noqa: E402


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    name = args[0]
    first = dt.date.fromisoformat(args[1]) if len(args) > 1 else dt.date(2026, 11, 10)
    last = dt.date.fromisoformat(args[2]) if len(args) > 2 else dt.date(2026, 12, 1)
    mod = EP.load_model_module(name); hist = C.load_history(); ref = S.load_m1_ref()
    rows, refused_unscorable = [], 0
    d = first
    while d <= last:
        games = [g for g in hist.games if g.date == d]
        if games:
            T = C.training_table(hist, d, mod.feat_fn)
            try:
                bundle = mod.fit_bundle(hist, d) if name == "m4" else mod.fit_bundle(T, seed=0)
            except Exception:
                d += dt.timedelta(days=1); continue
            base = (float(T["y_win"].mean()), float(T["y_margin"].mean()), float(T["y_total"].mean()))
            for g in games:
                if mod.feat_fn(hist, g.home, g.away, d, g.neutral, None) is not None:
                    continue                                                     # served rule covers it
                try:
                    x = (C.pregame_features(hist, g.home, g.away, d, g.neutral, None, partial_k=C.PARTIAL_K) if name == "m2"
                         else mod.feat_fn(hist, g.home, g.away, d, g.neutral, None, partial=True))
                except KeyError:
                    x = None
                if x is None:
                    refused_unscorable += 1; continue
                if name == "m4":
                    f = mod.forecast_from_sims(mod.simulate(bundle, x["vh"], x["va"], 2000, int(g.gid) % (2**31), neutral=g.neutral))
                    r = {"p_home": f["p_home"], "margin": f["margin"], "total": f["total"]}
                else:
                    r = mod.predict_row(bundle, x)
                rows.append({"gid": g.gid, "date": d.isoformat(), "p": r["p_home"], "margin": r["margin"]["mean"], "total": r["total"]["mean"], "margin_q": r["margin"], "total_q": r["total"],
                             "sd_m": r["margin"]["sd"], "sd_t": r["total"]["sd"], "flat": {"p": base[0], "margin": base[1], "total": base[2]},
                             "ridge": {"p": base[0], "margin": base[1], "total": base[2]}, "modes": x["partial_modes"],
                             "y_win": 1.0 if g.hp > g.ap else 0.0, "y_margin": float(g.hp - g.ap), "y_total": float(g.hp + g.ap)})
        d += dt.timedelta(days=1)
    if len(rows) < 20:
        print("too few partial games:", len(rows)); return
    rms = lambda a: float(np.sqrt(np.mean(np.square(a))))
    inf_m = max(1.0, rms([r["y_margin"] - r["margin"] for r in rows]) / rms([r["sd_m"] for r in rows]))
    inf_t = max(1.0, rms([r["y_total"] - r["total"] for r in rows]) / rms([r["sd_t"] for r in rows]))
    modes = {}
    for r in rows:
        k = "+".join(sorted(r["modes"])); modes[k] = modes.get(k, 0) + 1
    # score AFTER inflation (what the served forecast carries)
    for r in rows:
        r["margin_q"] = C.inflate(r["margin_q"], inf_m); r["total_q"] = C.inflate(r["total_q"], inf_t)
    sc = S.score(rows, ref)
    rule = {"rule": f"sides with fewer than the model's minimum history are shrunk toward (1..n-1 games, w=n/(n+{C.PARTIAL_K:g})) or replaced by (0 games) the PIT cold-group prior; "
                    "predictive spread of margin and total widened by the measured factors", "k": C.PARTIAL_K, "margin_inflation": inf_m, "total_inflation": inf_t,
            "measured_on": {"window": [first.isoformat(), last.isoformat()], "n_games": len(rows), "modes": modes, "unscorable": refused_unscorable,
                            "generated": dt.datetime.now(dt.timezone.utc).isoformat(), "protocol": "walk-forward, fit before each date, 2026-27 only"},
            "scores_after_inflation": {k: sc.get(k) for k in ("win", "margin", "total", "vs_m1")}}
    out = EP.OUT / f"partial_{name}.json"
    out.write_text(json.dumps(rule, indent=1, default=float))
    print(name, "n", len(rows), "modes", modes, "inflation margin %.2f total %.2f" % (inf_m, inf_t))
    print(json.dumps(rule["scores_after_inflation"], default=float)[:2200])
    if "--write" in sys.argv:
        (EP.HERE.parents[3] / name / "partial_rule.json").write_text(json.dumps(rule, indent=1, default=float))
        print("wrote", EP.HERE.parents[3] / name / "partial_rule.json")


if __name__ == "__main__":
    main()
