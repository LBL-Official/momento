"""Chronological, point-in-time calibration check of M2 / M3 / M4 on FINISHED 2026-27 games.
For every ET date D in [first, last]: fit on games dated < D only, forecast D's completed games (eval_pregame.run), then score the pooled forecasts:
reliability (5 quantile bins), ECE, logit calibration slope/intercept (1 / 0 = calibrated), Brier + log loss vs the flat baseline, margin / total bias, MAE and
50% / 90% interval coverage, and stability (first vs second half of the window by date). Output: ~/MomentoArchive/ncaab/machine/m234/calibration/<model>_<version>.json
Usage: python calibration.py m2|m3|m4|all [first] [last]   (needs NCAAB_STRYKE_DATA or NCAAB_M234_DB)"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_pregame as EP   # noqa: E402
import score as S           # noqa: E402

OUT = Path.home() / "MomentoArchive" / "ncaab" / "machine" / "m234" / "calibration"


def _calib(rows):
    from sklearn.linear_model import LogisticRegression
    p = np.clip(np.array([r["p"] for r in rows]), 1e-4, 1 - 1e-4); y = np.array([r["y_win"] for r in rows])
    z = np.log(p / (1 - p)).reshape(-1, 1)
    m = LogisticRegression(C=1e4).fit(z, y)
    edges = np.quantile(p, np.linspace(0, 1, 6)); rel = []; ece = 0.0
    for i in range(5):
        k = (p >= edges[i]) & ((p <= edges[i + 1]) if i == 4 else (p < edges[i + 1]))
        if k.sum():
            rel.append({"bin": i + 1, "n": int(k.sum()), "mean_p": float(p[k].mean()), "freq": float(y[k].mean())}); ece += k.sum() / len(p) * abs(p[k].mean() - y[k].mean())
    return {"slope": float(m.coef_[0, 0]), "intercept": float(m.intercept_[0]), "ece": float(ece), "reliability": rel, "brier": S.brier(p, y), "logloss": S.logloss(p, y),
            "brier_flat": S.brier([r["flat"]["p"] for r in rows], y), "mean_p": float(p.mean()), "home_win_rate": float(y.mean())}


def _interval(rows, key, yk):
    a = np.array([r[key] for r in rows]); y = np.array([r[yk] for r in rows])
    return {"bias": float((a - y).mean()), "mae": float(np.abs(a - y).mean()), "mae_flat": S.mae([r["flat"][key] for r in rows], y),
            "cov50": S.coverage(rows, key + "_q", yk, "q25", "q75"), "cov90": S.coverage(rows, key + "_q", yk)}


def report(rows: list[dict], meta: dict) -> dict:
    rows = sorted(rows, key=lambda r: r["date"]); h = len(rows) // 2
    out = {**meta, "n": len(rows), "window": [rows[0]["date"], rows[-1]["date"]] if rows else None}
    if len(rows) < 60:
        out["status"] = "INSUFFICIENT (< 60 games)"; return out
    out["status"] = "ok"; out["win"] = _calib(rows); out["margin"] = _interval(rows, "margin", "y_margin"); out["total"] = _interval(rows, "total", "y_total")
    out["stability"] = {"first_half": {"n": h, "window": [rows[0]["date"], rows[h - 1]["date"]], "brier": S.brier([r["p"] for r in rows[:h]], [r["y_win"] for r in rows[:h]]),
                                       "margin_bias": _interval(rows[:h], "margin", "y_margin")["bias"], "total_bias": _interval(rows[:h], "total", "y_total")["bias"]},
                        "second_half": {"n": len(rows) - h, "window": [rows[h]["date"], rows[-1]["date"]], "brier": S.brier([r["p"] for r in rows[h:]], [r["y_win"] for r in rows[h:]]),
                                        "margin_bias": _interval(rows[h:], "margin", "y_margin")["bias"], "total_bias": _interval(rows[h:], "total", "y_total")["bias"]}}
    w = out["win"]
    out["verdict"] = {"win_calibrated": bool(0.75 <= w["slope"] <= 1.25 and w["ece"] < 0.06),
                      "margin_unbiased": bool(abs(out["margin"]["bias"]) < 1.5), "total_unbiased": bool(abs(out["total"]["bias"]) < 1.5),
                      "intervals_ok": bool(0.4 <= out["margin"]["cov50"] <= 0.6 and 0.85 <= out["margin"]["cov90"] <= 0.95 and 0.4 <= out["total"]["cov50"] <= 0.6 and 0.85 <= out["total"]["cov90"] <= 0.95),
                      "rule": "slope in [0.75,1.25] and ECE < 0.06; |bias| < 1.5 pts; coverage 50% in [.4,.6], 90% in [.85,.95]"}
    return out


def main():
    names = ["m2", "m3", "m4"] if sys.argv[1] == "all" else [sys.argv[1]]
    first = dt.date.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else dt.date(2026, 11, 10)
    last = dt.date.fromisoformat(sys.argv[3]) if len(sys.argv) > 3 else dt.date(2026, 12, 1)
    OUT.mkdir(parents=True, exist_ok=True)
    for n in names:
        res = EP.run(n, first, last)
        rows = json.loads((EP.OUT / f"{n}_{res['version']}_walkforward.json").read_text())["rows"]
        rep = report(rows, {"model": n.upper(), "version": res["version"], "protocol": "walk-forward, refit every ET date on games dated before it, 2026-27 only, completed games",
                            "skipped": res["skipped"], "data_fingerprint": res["data_fingerprint"], "generated": dt.datetime.now(dt.timezone.utc).isoformat()})
        (OUT / f"{n.upper()}_{res['version']}.json").write_text(json.dumps(rep, indent=1, default=float))
        print(n, json.dumps({k: rep.get(k) for k in ("n", "window", "skipped", "verdict")}, default=float))


if __name__ == "__main__":
    main()
