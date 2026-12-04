"""Chronological 2026-27 calibration checks for M5-M8 on finished games (PIT). --source walk (default, EVAL walk-forward predictions) | db <supervisor.sqlite> <store root>."""
from __future__ import annotations
import json, pickle, sys
import numpy as np
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent))
import mm_common as C
from ncaab_machine.mm import calcheck as K

def run_walk():
    PRED, META = pickle.load(open(C.OUT / "preds.pkl", "rb"))
    h = C.hist.History(); G = h.by_gid
    out = {}
    sets = {"M5": "M5", "M5_v1.0.0_constant_sigma": "M5:recency_v100", "M6": "M6", "M7_calibrated": "M7", "M8_headline": "M8"}
    for name, key in sets.items():
        gs = [g for g in PRED[key]]
        p = np.array([PRED[key][g]["p"] for g in gs]); y = np.array([G[g]["hs"] > G[g]["as"] for g in gs], float); d = [G[g]["date"] for g in gs]
        out[name] = K.chronological(p, y, d)
    for name, key in (("M7_raw", "M7"), ("M8_raw_logit", "M8"), ("M6_raw", "M6")):
        gs = list(PRED[key]); p = np.array([PRED[key][g]["p_raw"] for g in gs]); y = np.array([G[g]["hs"] > G[g]["as"] for g in gs], float)
        out[name] = K.chronological(p, y, [G[g]["date"] for g in gs])
    for name, key in (("M5", "M5"), ("M5_v1.0.0", "M5:recency_v100")):
        gs = list(PRED[key])
        out[f"{name}_margin_pit"] = K.margin_pit([G[g]["hs"] - G[g]["as"] for g in gs], [PRED[key][g]["margin"] for g in gs], [PRED[key][g]["margin_sd"] for g in gs])
    gs = list(PRED["M5"]); p5 = np.array([PRED["M5"][g]["p"] for g in gs]); p0 = np.array([PRED["M5:recency_v100"][g]["p"] for g in gs]); y = np.array([G[g]["hs"] > G[g]["as"] for g in gs], float)
    from ncaab_machine.mm import stats as S
    out["M5_v110_vs_v100_logloss"] = S.paired_boot(S.logloss_each(p5, y), S.logloss_each(p0, y))
    out["M5_v110_vs_v100_brier"] = S.paired_boot(S.brier_each(p5, y), S.brier_each(p0, y))
    return out

if __name__ == "__main__":
    res = run_walk()
    json.dump(res, open(C.OUT / "calibration.json", "w"), indent=1, default=float)
    for k, v in res.items():
        if isinstance(v, dict) and "all" in v:
            a = v["all"]; tb = a["top_bin"]
            print(f"{k:26s} n={a['n']} LL={a['log_loss']:.4f} ece={a['ece10']:.3f} slope={a['slope']:.2f} ci={[round(x,2) for x in a['slope_ci95']]} citl={a['citl']:+.2f} p>.99 share={a['share_p_gt_0.99']:.3f} top95 {tb['wins']}/{tb['n_p_ge_0.95']} upper-upset {tb['upset_rate_upper95']:.3f}",
                  " | blocks:", {b: (round(r['slope'], 2), round(r['ece10'], 3)) for b, r in v.items() if b != "all"})
        else:
            print(k, json.dumps(v, default=float)[:300])
