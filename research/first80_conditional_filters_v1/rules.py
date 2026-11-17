"""FROZEN candidate entry filters (hash recorded in FROZEN_MANIFEST.json before any 2025-26 outcome is joined to them).

Every rule is a SKIP condition on decision-time features (trigger instant). Missing feature => NOT_EVALUABLE for that rule:
the row is excluded from that rule's paired comparison (baseline and filtered use the same rows); no favourable default.
P-rules: a-priori basketball/market hypotheses (the brief's own interaction examples), cut points fixed here, not fitted.
D-rules: the two highest-ranked discovery candidates on the live sample (NOT significant: adj p ~0.7); included only as a
replication check of "discovery ranking -> out of sample". They are EXPLORATORY by construction.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

RULES = {
    "P1_NO_LEAD": dict(
        text="SKIP if F3_margin <= 0 (the team is tied or trailing when its price reaches 80)",
        why="price confirmation without score confirmation: the market is leaning on pregame strength or a stale lead",
        needs=["F3_margin"], skip=lambda d: d.F3_margin <= 0),
    "P2_SHRINKING_LEAD": dict(
        text="SKIP if G4_drawdown >= 5 (lead is >= 5 points below its peak before the trigger)",
        why="shrinking lead = opponent has the momentum; the 80 print may be a bounce, not control",
        needs=["G4_drawdown"], skip=lambda d: d.G4_drawdown >= 5),
    "P3_OPP_RUN": dict(
        text="SKIP if G2_run10 <= -4 (team outscored by >= 4 net over the last 10 game-minutes)",
        why="recent opponent scoring run",
        needs=["G2_run10"], skip=lambda d: d.G2_run10 <= -4),
    "P4_SHRINK_x_VOL": dict(
        text="SKIP if G4_drawdown > 0 AND F14_vol_1m_std > 4 (lead off its peak while price volatility is elevated)",
        why="brief example: shrinking lead x elevated volatility",
        needs=["G4_drawdown", "F14_vol_1m_std"], skip=lambda d: (d.G4_drawdown > 0) & (d.F14_vol_1m_std > 4)),
    "P5_THIN_LEAD_FOR_TIME": dict(
        text="SKIP if F5_lead_vs_time <= 0.5 (margin / sqrt(minutes left + 1) at most 0.5)",
        why="brief example: time remaining x lead; a small lead with much time left is weak control",
        needs=["F5_lead_vs_time"], skip=lambda d: d.F5_lead_vs_time <= 0.5),
    "P6_UNDERDOG_THIN": dict(
        text="SKIP if F1_open_price < 50 AND F3_margin < 10 (tip-off underdog, lead under 10)",
        why="brief example: pregame probability x entry-time lead; an underdog 80 print on a small lead is fragile",
        needs=["F1_open_price", "F3_margin"], skip=lambda d: (d.F1_open_price < 50) & (d.F3_margin < 10)),
    "D1_TOTAL_DEV_HI": dict(
        text="KEEP ONLY F10_total_dev > 5 (SKIP if F10_total_dev <= 5): game scoring more than 5 above the pregame-total pace",
        why="top discovery candidate (live), not significant; replication check",
        needs=["F10_total_dev"], skip=lambda d: d.F10_total_dev <= 5),
    "D2_FAST_MOVE": dict(
        text="KEEP ONLY F13_min_since_le70 <= 2 (SKIP if > 2): price went from <= 70 to 80 within 2 minutes",
        why="second discovery candidate (live), not significant; replication check",
        needs=["F13_min_since_le70"], skip=lambda d: d.F13_min_since_le70 > 2),
}


def evaluate(df: pd.DataFrame, name: str):
    """(evaluable mask, skip mask) for rule `name` on a feature frame."""
    r = RULES[name]
    ev = np.ones(len(df), bool)
    for c in r["needs"]:
        ev &= df[c].notna().values
    sk = np.zeros(len(df), bool)
    if ev.any():
        sub = df[ev]
        sk[ev] = np.asarray(r["skip"](sub), bool)
    return ev, sk
