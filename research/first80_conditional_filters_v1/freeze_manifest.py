"""Write FROZEN_MANIFEST.json: rules, missing-data policy, evaluation metrics and acceptance criteria, BEFORE any 2025-26
outcome is joined to these rules. This script reads only the live canonical ledger (discovery sample); it never opens
signals_dev.parquet outcomes (it hashes the files without parsing them).

Run: ROLLER/.venv/bin/python research/first80_conditional_filters_v1/freeze_manifest.py
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

import rules as R

HERE = Path(__file__).resolve().parent


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def main():
    df = pd.read_parquet(HERE / "data/canonical_ledger.parquet")
    d = df[df.is_primary & (df.lg == "NBA") & (df.decision_time_basis == "TRIGGER_TIME") & ~df.flag_anomalous_entry & ~df.flag_tiny_size].copy()
    base = d.net_c_per_contract.mean()
    live = {}
    for name in R.RULES:
        ev, sk = R.evaluate(d, name)
        e = d[ev]
        s = sk[ev]
        kept, drop = e[~s], e[s]
        live[name] = {"evaluable": int(ev.sum()), "skipped": int(s.sum()), "skipped_wins": int((drop.net > 0).sum()), "skipped_losses": int((drop.net <= 0).sum()),
                      "ev_all_c": float(e.net_c_per_contract.mean()), "ev_kept_c": float(kept.net_c_per_contract.mean()) if len(kept) else None,
                      "ev_skipped_c": float(drop.net_c_per_contract.mean()) if len(drop) else None,
                      "delta_ev_c": float(kept.net_c_per_contract.mean() - e.net_c_per_contract.mean()) if len(kept) else None,
                      "net_usd_all": float(e.net.sum()), "net_usd_kept": float(kept.net.sum())}
    code_files = ["rules.py", "build_ledger.py", "discovery.py", "extra_features.py", "freeze_manifest.py", "build_signals.py", "build_features.py", "features_lib.py", "v7common.py"]
    man = {
        "frozen_utc": datetime.now(timezone.utc).isoformat(),
        "git_head_at_freeze": subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=HERE).stdout.strip(),
        "purpose": "Candidate FIRST80 NBA entry filters; evaluated once, without retuning, on the 2025-26 NBA replay (research-exposed data).",
        "exposure_disclosure": [
            "2025-26 NBA data built the original FIRST80 rule (first80_asked_six_*, first80_stops_lead 2026-10-12, first80_day_records 2026-10-11).",
            "It was the DEV set of research/first80_bucket_ev_v7 (prereg 2026-11-05): a univariate F1-F16 scan found 0 candidates at FWER adj p < 0.10. It is NOT an untouched holdout.",
            "The author of this study read v7's out/dev_top15_buckets.csv (DEV outcome splits of F1-F16 tertiles) before choosing rules. Rules P1-P6 use different cut points and G-features (G1-G10 never scored on DEV), but the exposure is real and is why every DEV result is labelled research-exposed.",
            "The live record (2026-10-10 .. 2026-11-16) is the discovery sample. The v7 study used part of it (to 2026-11-04) only as a holdout direction check."],
        "rules": {k: {"text": v["text"], "why": v["why"], "needs": v["needs"]} for k, v in R.RULES.items()},
        "n_rules": len(R.RULES),
        "missing_policy": "A rule is NOT_EVALUABLE on rows where any needed feature is missing; those rows leave BOTH baseline and filtered for that rule. No imputation, no favourable default.",
        "evaluation": {
            "sample": "NBA 2025-26 regular season strict FIRST80 signals from the repo's trade-tape replay (research/first80_stops_lead engine as vendored by v7: signals_dev.parquet), one signal per game, window Q1->Q2 break..Q3->Q4 break.",
            "primary_variant": "stop22 exit, 'through' fill (a taker SELL strictly below our bid): column net_stop_through, filled_through",
            "secondary_variants": ["net_stop_touch/filled_touch", "net_hold_through", "net_hold_touch"],
            "unit": "net cents per FILLED contract after fees (maker 0.0175 entry, taker 0.07 exit)",
            "paired_set": "filled rows (per variant) where the rule is evaluable; baseline = all those rows, filtered = rows not skipped",
            "metrics": ["n baseline/kept/skipped", "wins & losses skipped", "EV baseline, kept, skipped", "delta EV", "total net c retained", "trade retention",
                        "date-cluster bootstrap CI of delta", "random-skip permutation p", "split-half sign", "leave-3-top-dates-out delta", "monthly delta"],
            "tests": "n_rules = 8, Bonferroni alpha = 0.05/8 = 0.00625; permutation null = skip the same number of rows at random from the eligible set (one-sided, 20000 draws); bootstrap resamples game DATES",
            "not_evaluable_features": "possession, bonus/foul state, lineup, timeouts, quote age/spread (no point-in-time source in the 2025-26 replay)"},
        "acceptance_criteria": {
            "HISTORICALLY_ROBUST_NEEDS_PROSPECTIVE": [
                "primary delta EV > 0 AND permutation p <= 0.00625 AND bootstrap 99.375% lower bound > 0",
                "delta EV > 0 in all four variants (stop/hold x through/touch)",
                "delta EV > 0 in both halves of the season (split at the median game date)",
                "kept filled trades >= 50% of baseline",
                "kept EV > 0 in the primary variant",
                "total net cents of kept >= total net cents of baseline (the filter does not reduce total profit)",
                "delta EV still > 0 after removing the 3 dates that contribute most to the filter's gain"],
            "READY_FOR_PROSPECTIVE_SHADOW": "ROBUST + same sign on the live discovery sample + every needed feature available live with a source timestamp",
            "EXPLORATORY": "primary delta EV > 0 with nominal permutation p < 0.05 but any ROBUST criterion fails",
            "UNSUPPORTED": "everything else"},
        "discovery_sample_stats": live,
        "discovery_baseline_ev_c": float(base), "discovery_n": int(len(d)),
        "code_sha256": {f: sha(HERE / f) for f in code_files},
        "dev_inputs_hashed_not_parsed": {f: sha(HERE / "data" / f) for f in ("signals_dev.parquet", "features_dev.parquet", "extra_features_dev.parquet")},
    }
    (HERE / "FROZEN_MANIFEST.json").write_text(json.dumps(man, indent=1))
    print(json.dumps({"frozen_utc": man["frozen_utc"], "discovery_baseline_ev_c": man["discovery_baseline_ev_c"], "n": man["discovery_n"]}, indent=1))
    for k, v in live.items():
        print(k, {a: (round(b, 2) if isinstance(b, float) else b) for a, b in v.items()})


if __name__ == "__main__":
    main()
