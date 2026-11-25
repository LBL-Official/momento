"""Forward-readout table (report-only; added 2026-11-25 after the reconciliation in RECONCILE.md).

Keeps the four figures separate so no denominator hides another: eligible games, signals, contracts filled,
net cents per FILLED contract (plus net cents per intended contract over eligible games), for 100- and
800-contract orders, strict and optimistic print fills. Also splits the selection edge into model-vs-mid,
half-spread and fee. Selection, coefficients and triggers are not touched.
"""
import math

import numpy as np
import pandas as pd


def _fee(p, rate=0.0175, n=100):
    return math.ceil(rate * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def readout(sel: pd.DataFrame, n_eligible: int, p_col: str) -> list[str]:
    """sel = the frozen rule's selected rows (one per game) with columns under, no_bid, yes_bid, yes_ask,
    p_under_mkt, fill_strict_300, fill_opt_300 and the model probability column p_col."""
    out = []
    if not len(sel):
        return [f"Eligible games {n_eligible}; signals 0."]
    net = 100 * (sel.under - sel.no_bid - sel.no_bid.map(_fee))          # cents per contract if filled at the bid
    half = sel.yes_ask - (sel.yes_bid + sel.yes_ask) / 2
    out.append(f"Edge split of the {len(sel)} signals (means, ¢): model−mid {100 * (sel[p_col] - sel.p_under_mkt).mean():+.2f}, "
               f"half-spread {100 * half.mean():+.2f}, maker fee {-100 * sel.no_bid.map(_fee).mean():.2f}; "
               f"mean spread {100 * (sel.yes_ask - sel.yes_bid).mean():.1f}¢.\n")
    out.append("| order size | fill rule | eligible games | signals | orders with any fill | contracts filled | net ¢ per filled contract | net ¢ per intended contract, all eligible games |")
    out.append("|---|---|---|---|---|---|---|---|")
    for size in (100, 800):
        for mode, col in (("strict (trade-through)", "fill_strict_300"), ("optimistic (at or through)", "fill_opt_300")):
            q = np.minimum(sel[col].fillna(0).to_numpy(), size)
            filled = float(q.sum())
            per_filled = float((net.to_numpy() * q).sum() / filled) if filled else float("nan")
            per_elig = float((net.to_numpy() * q).sum() / (size * n_eligible)) if n_eligible else float("nan")
            out.append(f"| {size} | {mode} | {n_eligible} | {len(sel)} | {int((q > 0).sum())} | {filled:,.0f} | "
                       f"{per_filled:+.2f} | {per_elig:+.3f} |")
    out.append(f"\nHypothetical bid-fill benchmark (every signal fills in full at the bid): {net.mean():+.2f}¢ per contract over {len(sel)} signals.")
    return out
