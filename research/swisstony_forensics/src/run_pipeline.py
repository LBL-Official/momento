"""Rebuild every derived table and result from the immutable raw archive, in dependency order.

Downloads are separate and resumable (see README):
  wallet_discovery, fill_downloader (all + taker), activity_downloader,
  market_discovery (positions, events, all-markets), volume_validation wallet-fetch,
  game_state (espn-wc, espn-nfl), market_tape_downloader (taker; all for the identity sample).

Usage: python src/run_pipeline.py [--from STEP]
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

SRC = Path(__file__).resolve().parent
STEPS = [
    ("normalize", ["normalize.py"]),
    ("pnl", ["pnl_engine.py"]),
    ("pairs", ["complementary_arbitrage.py"]),
    ("execution", ["execution_analysis.py"]),
    ("tape", ["tape_normalize.py"]),
    ("markouts", ["market_making_analysis.py"]),
    ("anchor", ["price_anchor_inference.py"]),
    ("cross_venue", ["cross_venue_anchor.py"]),
    ("kalshi", ["kalshi_applicability.py"]),
    ("score_speed", ["score_reaction_speed.py"]),
    ("replicas", ["strategy_replicas.py"]),
    ("selection", ["selection_skill.py"]),
    ("game_state", ["game_state.py", "build"]),
    ("event_study", ["game_event_study.py"]),
    ("models", ["model_validation.py"]),
    ("mean_reversion", ["mean_reversion_analysis.py"]),
    ("delay", ["delay_replication.py"]),
    ("games", ["inventory_reconstruction.py"]),
    ("case_studies", ["case_studies.py"]),
    ("report_tables", ["report_tables.py"]),
    ("integrity", ["volume_validation.py", "wallet-report"]),
    ("market_volume", ["volume_validation.py", "markets-report"]),
    ("identity", ["volume_validation.py", "maker-identity"]),
    ("dashboard", ["dashboard_export.py"]),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", default=STEPS[0][0])
    ap.add_argument("--only", default=None)
    a = ap.parse_args()
    names = [s[0] for s in STEPS]
    run = names[names.index(a.start):] if not a.only else [a.only]
    for name, args in STEPS:
        if name not in run:
            continue
        t = time.time()
        print(f"=== {name}: {' '.join(args)}", flush=True)
        subprocess.run([sys.executable, str(SRC / args[0]), *args[1:]], check=True)
        print(f"=== {name} done in {time.time() - t:.0f}s", flush=True)


if __name__ == "__main__":
    main()
