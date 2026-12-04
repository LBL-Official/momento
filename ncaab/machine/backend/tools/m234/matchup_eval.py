"""Do the 3 B matchup features add information? Walk-forward 2026-27 (default 2026-11-20..11-30, the dates M2 is eligible), linear models only (ridge / logistic ridge, fixed alphas):
  A = M2 inputs (opponent-adjusted rolling form, rest, neutral, availability proxy) | B = A + matchup features (shrunk) | R = A + matchup features RAW (no shrinkage).
Paired game-level bootstrap on loss differences. Also reports the shrinkage constants k per stat at the last date and the between-team conversion-luck spread.
Usage: python matchup_eval.py [first] [last]"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_pregame as EP   # noqa: E402
import score as S           # noqa: E402
from ncaab_machine import m234_common as C, matchup as MU   # noqa: E402
from sklearn.linear_model import LogisticRegression, Ridge   # noqa: E402


def fn(shrunk):
    def f(hist, home, away, date, neutral, cutoff_ns=None):
        x = C.pregame_features(hist, home, away, date, neutral, cutoff_ns)
        if x is None:
            return None
        if shrunk is not None:
            m = MU.features(hist, home, away, date, cutoff_ns, shrunk=shrunk)
            if not m:
                return None
            x = {**x, **m}
        return x
    return f


def main():
    first = dt.date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else dt.date(2026, 11, 20)
    last = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.date(2026, 11, 30)
    hist = C.load_history()
    MU_NAMES = tuple(k for k in MU.features(hist, hist.games[-1].home, hist.games[-1].away, last, None))
    variants = {"A": (fn(None), C.M2_FEATURES), "B": (fn(True), C.M2_FEATURES + MU_NAMES), "R": (fn(False), C.M2_FEATURES + MU_NAMES)}
    rows = {v: [] for v in variants}; d = first
    while d <= last:
        games = [g for g in hist.games if g.date == d]
        if games:
            TA = C.training_table(hist, d, variants["A"][0])
            if len(TA["X"]) >= 300:
                for v, (f, names) in variants.items():
                    T = C.training_table(hist, d, f); X = C.matrix(T["X"], names); mu, sd = X.mean(0), X.std(0) + 1e-9; Z = (X - mu) / sd
                    lg = LogisticRegression(C=0.05, max_iter=800).fit(Z, T["y_win"]); rm = Ridge(alpha=50.0).fit(Z, T["y_margin"]); rt = Ridge(alpha=50.0).fit(Z, T["y_total"])
                    for g in games:
                        x = f(hist, g.home, g.away, g.date, g.neutral, None)
                        if x is None or C.pregame_features(hist, g.home, g.away, g.date, g.neutral) is None:
                            continue
                        z = (C.matrix([x], names) - mu) / sd
                        rows[v].append({"gid": g.gid, "p": float(lg.predict_proba(z)[0, 1]), "m": float(rm.predict(z)[0]), "t": float(rt.predict(z)[0]),
                                        "yw": 1.0 if g.hp > g.ap else 0.0, "ym": float(g.hp - g.ap), "yt": float(g.hp + g.ap)})
        d += dt.timedelta(days=1)
    common = set.intersection(*[{r["gid"] for r in rows[v]} for v in variants])
    R = {v: {r["gid"]: r for r in rows[v] if r["gid"] in common} for v in variants}; ids = sorted(common)
    arr = lambda v, k: np.array([R[v][i][k] for i in ids])
    yw, ym, yt = arr("A", "yw"), arr("A", "ym"), arr("A", "yt"); out = {"n": len(ids), "window": [first.isoformat(), last.isoformat()], "variants": {}}
    for v in variants:
        out["variants"][v] = {"brier": S.brier(arr(v, "p"), yw), "logloss": S.logloss(arr(v, "p"), yw), "margin_mae": S.mae(arr(v, "m"), ym), "total_mae": S.mae(arr(v, "t"), yt)}
    for a, b in (("B", "A"), ("R", "A"), ("B", "R")):
        out[f"{a}_minus_{b}"] = {"brier": S.paired((arr(a, "p") - yw) ** 2, (arr(b, "p") - yw) ** 2), "margin_mae": S.paired(np.abs(arr(a, "m") - ym), np.abs(arr(b, "m") - ym)),
                                 "total_mae": S.paired(np.abs(arr(a, "t") - yt), np.abs(arr(b, "t") - yt))}
    lgd = MU.league(hist, last); out["shrinkage_k_at_last_date"] = {"k": lgd["k"], "basis": lgd["k_basis"], "lg": lgd["lg"], "n_teams": lgd["n_teams"]}
    # luck: spread of raw-minus-shrunk conversion points per game across teams with >= 6 games at `last`
    lk = [MU.team_side(hist, t, last)["conversion_luck_pts_per_game"] for t in hist.log if MU.team_side(hist, t, last)["n_games"] >= 6]
    out["conversion_luck_pts_per_game"] = {"n_teams": len(lk), "sd": float(np.std(lk)), "q05": float(np.quantile(lk, .05)), "q95": float(np.quantile(lk, .95))}
    EP.OUT.mkdir(parents=True, exist_ok=True)
    (EP.OUT / "matchup_eval.json").write_text(json.dumps(out, indent=1, default=float))
    print(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
