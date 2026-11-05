"""Freeze the DEV cut points (PREREG.md: "computed once on the DEV filled trades and frozen before any EV is looked at").

Population: DEV signals that were tradable and filled under the through model. Reads ONLY feature columns and the
signal_id / tradable / filled_through flags: no net, win or settlement column is loaded.

Tertiles: q1 = 1/3 and q2 = 2/3 quantiles (numpy 'linear') of the non-missing values. Buckets: low x <= q1,
mid q1 < x <= q2, high x > q2; NaN is its own bucket 'missing' (never imputed).
Fixed buckets: F1 [0,50) [50,65) [65,75) [75,80) (+ '>=80' guard), F3 alt <=0 / 1-9 / >=10, F4 segment,
F6 home/away, F16 0-2 / 3-6 / >=7. Every bucketing is also given as an explicit rule in the JSON ('closed').

Writes data/cutpoints.json.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/freeze_cutpoints.py
"""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone

import numpy as np
import pandas as pd

import v7common as C

TERTILE = {"F2_move_from_open": "F2 price change from open", "F3_margin": "F3 score margin", "F4_secs_left": "F4 seconds left",
           "F5_lead_vs_time": "F5 lead / sqrt(min left + 1)", "F7_total_pts": "F7 total points", "F8_pace": "F8 pace",
           "F9_spread_dev": "F9 spread deviation", "F10_total_dev": "F10 total deviation", "F11a_3pm_diff": "F11a 3PM diff",
           "F11b_3pct_diff": "F11b 3P% diff", "F12_reb_diff": "F12 rebound diff", "F13_min_since_le70": "F13 minutes since last <=70",
           "F14_vol_1m_std": "F14 1-min price change std (10 min)", "F15_swing_15m": "F15 15-min swing"}
FIXED = {
    "F1_open_price": {"type": "bins", "edges": [0, 50, 65, 75, 80], "labels": ["<50", "50-65", "65-75", "75-80"], "above": ">=80", "closed": "left"},
    "F3_margin": {"type": "bins_alt", "name": "F3alt", "edges": [-1e9, 0.5, 9.5, 1e9], "labels": ["<=0", "1-9", ">=10"], "closed": "right"},
    "F4_segment": {"type": "categorical", "levels": list(C.WINDOW)},
    "F6_home": {"type": "categorical", "levels": [True, False], "labels": ["home", "away"]},
    "F16_lead_changes": {"type": "bins", "edges": [-0.5, 2.5, 6.5, 1e9], "labels": ["0-2", "3-6", ">=7"], "closed": "right"},
}


def main():
    sig = pd.read_parquet(C.OUT / "signals_dev.parquet", columns=["signal_id", "tradable", "filled_through"])
    feat_cols = ["signal_id", "F1_open_price", "F4_segment", "F6_home", "F16_lead_changes"] + list(TERTILE)
    feat = pd.read_parquet(C.OUT / "features_dev.parquet", columns=feat_cols)
    pop = sig[sig.tradable & sig.filled_through.astype("boolean").fillna(False).astype(bool)][["signal_id"]].merge(feat, on="signal_id", how="left")
    cut = {"frozen_utc": datetime.now(timezone.utc).isoformat(), "population": "DEV tradable signals filled under the through model",
           "n_population": int(len(pop)), "columns_read": {"signals_dev": list(sig.columns), "features_dev": feat_cols},
           "outcome_columns_read": [], "quantile_method": "numpy linear", "bucket_rule": "low: x <= q1; mid: q1 < x <= q2; high: x > q2; NaN: missing",
           "prereg_commit": "0cd208b9",
           "inputs_sha256": {p: C.sha256(C.OUT / p) for p in ("signals_dev.parquet", "features_dev.parquet")}, "tertiles": {}, "fixed": FIXED}
    for col, desc in TERTILE.items():
        x = pop[col].astype(float)
        x = x[~x.isna()].values
        q1, q2 = (float(np.quantile(x, 1 / 3)), float(np.quantile(x, 2 / 3))) if len(x) else (None, None)
        lo = int((x <= q1).sum()) if len(x) else 0
        hi = int((x > q2).sum()) if len(x) else 0
        cut["tertiles"][col] = {"desc": desc, "q1": q1, "q2": q2, "n_nonmissing": int(len(x)), "n_missing": int(len(pop) - len(x)),
                                "n_low": lo, "n_mid": int(len(x) - lo - hi), "n_high": hi}
    try:
        cut["code_commit_at_freeze"] = subprocess.run(["git", "-C", str(C.REPO), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    except Exception:
        pass
    (C.OUT / "cutpoints.json").write_text(json.dumps(cut, indent=1))
    for col, v in cut["tertiles"].items():
        print(f"{col:22s} q1={v['q1']!s:>10.10} q2={v['q2']!s:>10.10} n={v['n_nonmissing']} missing={v['n_missing']} low/mid/high={v['n_low']}/{v['n_mid']}/{v['n_high']}")


if __name__ == "__main__":
    main()
