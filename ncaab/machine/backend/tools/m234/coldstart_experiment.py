"""Is a labelled partial-history fallback justified? Walk-forward on 2026-27 (dates first..last): fit M2 as served (>= 3 earlier games both teams), then for games
the served rule REFUSES but where both teams have >= 1 earlier game, forecast with the shrunk fallback (form shrunk to the league mean by n/(n+k), k=3 fixed a priori)
and compare with the flat baseline (training home win rate / mean margin / mean total) and with M1 where it has a forecast. Also counts the refused games by cause.
Usage: python coldstart_experiment.py [first] [last]"""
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

K = 3.0


def main():
    first = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2026, 11, 10)
    last = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.date(2026, 12, 1)
    mod = EP.load_model_module("m2"); hist = C.load_history()
    causes = {"served": 0, "partial_both_ge1": 0, "zero_history_side": 0}; by_min = {}
    rows = []; d = first
    while d <= last:
        games = [g for g in hist.games if g.date == d]
        if games:
            T = C.training_table(hist, d, mod.feat_fn)
            try:
                b = mod.fit_bundle(T, seed=0)
            except Exception:
                d += dt.timedelta(days=1); continue
            base = (float(T["y_win"].mean()), float(T["y_margin"].mean()), float(T["y_total"].mean()))
            for g in games:
                nh, na = len(hist.rows_before(g.home, d)), len(hist.rows_before(g.away, d))
                if min(nh, na) >= C.MIN_GAMES:
                    causes["served"] += 1; continue
                by_min[min(nh, na)] = by_min.get(min(nh, na), 0) + 1
                if min(nh, na) == 0:
                    causes["zero_history_side"] += 1; continue
                causes["partial_both_ge1"] += 1
                x = C.pregame_features(hist, g.home, g.away, d, g.neutral, None, partial_k=K)
                r = mod.predict_row(b, x)
                rows.append({"gid": g.gid, "date": d.isoformat(), "p": r["p_home"], "margin": r["margin"]["mean"], "total": r["total"]["mean"], "margin_q": r["margin"], "total_q": r["total"],
                             "flat": {"p": base[0], "margin": base[1], "total": base[2]}, "ridge": {"p": base[0], "margin": base[1], "total": base[2]},
                             "y_win": 1.0 if g.hp > g.ap else 0.0, "y_margin": float(g.hp - g.ap), "y_total": float(g.hp + g.ap), "min_games": min(nh, na)})
        d += dt.timedelta(days=1)
    sc = S.score(rows)
    out = {"window": [first.isoformat(), last.isoformat()], "k": K, "counts": causes, "refused_by_min_prior_games": by_min, "n_fallback_games": len(rows),
           "by_min_games": {m: S.score([r for r in rows if r["min_games"] == m], S.load_m1_ref()) .get("win") for m in (1, 2) if any(r["min_games"] == m for r in rows)}, "score": sc}
    (EP.OUT / "coldstart_experiment.json").write_text(json.dumps(out, indent=1, default=float))
    print(json.dumps({k: out[k] for k in ("window", "counts", "refused_by_min_prior_games", "n_fallback_games")}), json.dumps({k: sc.get(k) for k in ("win", "margin", "total", "vs_m1")}, default=float)[:2500])


if __name__ == "__main__":
    main()
