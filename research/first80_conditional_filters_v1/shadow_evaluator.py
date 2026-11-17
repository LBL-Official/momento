"""SHADOW evaluator for the frozen FIRST80 filters. Disabled by default; research only.

It never imports order code, never calls a venue, and is not wired into any service. Given baseline FIRST80 signal records
(each with the decision-time features of rules.py) it appends one JSONL row per signal with, for EVERY frozen rule, whether
the rule would have skipped it. Accepted AND rejected signals are both logged so the opportunity cost of filtering is
measurable once outcomes are joined. Production behaviour is unchanged.

Enable only by setting FIRST80_FILTER_SHADOW=1 (anything else: the functions return immediately).

Usage (offline, on a feature frame):  FIRST80_FILTER_SHADOW=1 python shadow_evaluator.py features.parquet shadow_log.jsonl
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd

import rules as R

ENABLED = os.environ.get("FIRST80_FILTER_SHADOW") == "1"
MANIFEST = "FROZEN_MANIFEST.json"


def log_signals(feat: pd.DataFrame, path: str, id_col: str = "signal_id"):
    if not ENABLED:
        return 0
    masks = {name: R.evaluate(feat, name) for name in R.RULES}
    n = 0
    with open(path, "a") as fh:
        for i, rid in enumerate(feat[id_col].tolist()):
            rec = {"logged_utc": datetime.now(timezone.utc).isoformat(), "signal_id": rid, "manifest": MANIFEST, "decision": "BASELINE_ACCEPTED_UNCHANGED", "rules": {}}
            for name, (ev, sk) in masks.items():
                rec["rules"][name] = "NOT_EVALUABLE" if not ev[i] else ("WOULD_SKIP" if sk[i] else "WOULD_KEEP")
            fh.write(json.dumps(rec) + "\n")
            n += 1
    return n


if __name__ == "__main__":
    if not ENABLED:
        print("shadow evaluator disabled (set FIRST80_FILTER_SHADOW=1)")
        sys.exit(0)
    df = pd.read_parquet(sys.argv[1])
    print(log_signals(df, sys.argv[2]), "signals logged")
