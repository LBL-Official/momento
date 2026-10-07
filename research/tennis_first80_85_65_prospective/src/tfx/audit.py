"""Checkpoint audit sampler (PREREGISTRATION section 14): a SEEDED, category-stratified sample so the manual audit is never only
attractive winners. Each category draws up to ``PER_CATEGORY`` signals by a deterministic seed derived from the checkpoint label
and the category name; the file lists the replay command for each and a checklist to complete by hand."""
from __future__ import annotations

import hashlib
import random
import sys
from pathlib import Path

from . import ledger as LG

PER_CATEGORY = 3
STRONG_TIERS = ("GRAND_SLAM", "ATP_1000", "ATP_500", "ATP_250", "WTA_1000", "WTA_500", "WTA_250")

CATEGORIES = {
    "normal winners (resting 85 filled)": lambda r: r.get("barrier_outcome") == "TARGET_ALL",
    "normal losses (65 stop, no target fill)": lambda r: r.get("barrier_outcome") in ("STOP_ALL", "TARGET_MID_REACHED_NO_FILL_THEN_STOP"),
    "midpoint reached 85 but the resting 85 never filled": lambda r: bool(r.get("target_mid_reached_no_fill")),
    "rip-through 79 -> 85/90 (no fill)": lambda r: bool(r.get("rip_through_flag")),
    "no-fill missed WINNERS": lambda r: bool(r.get("missed_win_no_fill")),
    "no-fill missed LOSERS": lambda r: bool(r.get("missed_loss_no_fill")),
    "partial entries": lambda r: r.get("entry_outcome") == "PARTIAL_FILL" and bool(r.get("strategy_trade")),
    "partial targets then stop": lambda r: r.get("barrier_outcome") == "PARTIAL_TARGET_THEN_STOP",
    "stops with slippage": lambda r: (r.get("stop_slippage_c") or 0) > 0,
    "low-liquidity ITF": lambda r: r.get("tier") == "ITF",
    "high-liquidity ATP / WTA / Slam": lambda r: r.get("tier") in STRONG_TIERS,
    "same-minute 80 -> 85 cases": lambda r: bool(r.get("same_minute_85_flag")),
    "settlement-resolved or data-quality flagged": lambda r: r.get("barrier_outcome", "").startswith(("SETTLED", "SETTLEMENT")) or r.get("data_quality_flags") not in (None, "[]"),
}


def sample(signals: list[dict], label: str) -> dict[str, list[dict]]:
    out = {}
    prim = [r for r in signals if r.get("in_signal_primary")]
    for cat, pred in CATEGORIES.items():
        pool = sorted((r for r in prim if pred(r)), key=lambda r: r["match_id"])
        seed = int(hashlib.sha256(f"{label}|{cat}".encode()).hexdigest()[:12], 16)
        rnd = random.Random(seed)
        out[cat] = rnd.sample(pool, min(PER_CATEGORY, len(pool)))
    return out


def render(signals: list[dict], label: str) -> str:
    s = sample(signals, label)
    L = [f"# AUDIT SAMPLE - {label}", "",
         "Seeded, stratified (deterministic from the checkpoint label + category). Inspect EVERY category, not the attractive ones. "
         "For each case run the replay, then tick the checklist. Findings go in the table at the bottom; a finding that changes a rule "
         "is a NEW VERSION, never an edit.", "",
         "Checklist per case: [ ] trigger is the first crossing and in play  [ ] fill chronology proves entry before the escape  "
         "[ ] queue-ahead and prints plausible  [ ] target / stop handled per the preregistration  [ ] fees and P&L reconcile  "
         "[ ] data-quality flags correct", ""]
    for cat, rows in s.items():
        L.append(f"## {cat}  ({len(rows)} sampled)")
        if not rows:
            L.append("- none in the sample yet\n")
            continue
        for r in rows:
            out = r.get("barrier_outcome") if r.get("strategy_trade") else (r.get("no_fill_reason") or r.get("execution_outcome"))
            L.append(f"- `{r['match_id']}` {r.get('tier')} | {r.get('player_yes')} | trigger {r.get('candidate_ts')} | {out} | "
                     f"net ${r.get('net_pnl_usd')}  ->  `research/replay_tennis_first80 --market {r['ticker']}`")
        L.append("")
    L += ["## Findings", "", "| case | finding | action |", "|---|---|---|", "| | | |", ""]
    return "\n".join(L)


def write(study_dir: Path, label: str) -> Path:
    signals = LG.read_rows(Path(study_dir) / "signal_ledger.parquet")
    d = Path(study_dir) / "audits"
    d.mkdir(exist_ok=True)
    p = d / f"AUDIT_{label}.md"
    if not p.exists():
        p.write_text(render(signals, label))
    return p


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description="Write a seeded, stratified audit sample for a label (e.g. checkpoint_25).")
    ap.add_argument("--label", required=True)
    ap.add_argument("--study-dir", default=str(Path(__file__).resolve().parents[2]))
    a = ap.parse_args(argv)
    print(write(Path(a.study_dir), a.label))
    return 0


if __name__ == "__main__":
    sys.exit(main())
