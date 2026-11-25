"""Reconcile two denominators on EXISTING outputs (no refit, no Nov 25+ data). Writes mto/RECONCILE.md.

A. Pace-study EVAL (Nov 18-23, 16:00 state): which rows produced "243 quoted games", "3 qualifying trades" and
   "-4.3c taker"; the three U1 trades listed individually.
B. Media-timeout "market control": the implemented edge = P - NO bid - maker fee. With P = market P(under) = 1 - mid,
   P - NO bid = (1 - mid) - (1 - yes_ask) = yes_ask - mid = HALF THE SPREAD. Decompose every selection's edge into
   model-vs-mid + half spread - fee and recount signals with the spread removed (report only; frozen rules unchanged).

  nice -n 10 uv run --with pandas --with numpy --with pyarrow --with tabulate python mto/reconcile.py
"""
import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
A = Path.home() / "MomentoArchive/ncaab/h2pace"
CFG = json.loads((HERE.parent / "config_frozen.json").read_text())


def fee(p, rate, n=100):
    return math.ceil(rate * n * p * (1 - p) * 100 - 1e-9) / 100 / n


def main():
    out = ["# Reconciliation of two denominators (existing outputs only; frozen rules unchanged)\n"]
    # ---------------------------------------------------------------- A
    L = pd.read_parquet(A / "panel/ladder_scored.parquet")
    G = pd.read_parquet(A / "panel/games.parquet")[["espn_id", "title"]]
    prim = L[(L.panel == "PRIMARY") & L.primary_strike & (L.split == "EVAL")].merge(G, on="espn_id")
    taker = prim[prim.no_ask_taker.notna()].copy()
    taker["net_taker_c"] = 100 * (taker.y - taker.no_ask_taker - taker.no_ask_taker.map(lambda p: fee(p, 0.07)))
    u1 = taker[(taker.z >= CFG["rule_U1"]["z_min"]) & (taker.raw_accel >= CFG["rule_U1"]["raw_accel_min"])].copy()
    u1["net_maker_bench_c"] = 100 * (u1.y - u1.no_bid_maker - u1.no_bid_maker.map(lambda p: fee(p, 0.0175)))
    out.append("## A. Pace-study EVAL (Nov 18–23), 16:00 state\n")
    out.append("| Figure | Rows that produced it | Count |\n|---|---|---|")
    out.append(f"| 243 quoted games | EVAL games whose 16:00 state had ≥1 strike with a valid quote (both sides, spread ≤ 10¢, age ≤ 60 s); one row per game = strike nearest 50% | {prim.espn_id.nunique()} |")
    out.append(f"| −4.3¢ taker | the **all-primary benchmark**: every one of those games that also had a taker quote ≥ 2 s after the decision, buy NO at that ask, taker fee, hold | {len(taker)} games, mean {taker.net_taker_c.mean():+.2f}¢ |")
    out.append(f"| 3 qualifying trades | the frozen rule **U1** (z ≥ 1 and raw acceleration ≥ 30%) inside those {len(taker)} rows | {len(u1)} games, mean {u1.net_taker_c.mean():+.2f}¢ |")
    out.append("\nSo −4.3¢ is **not** the rule's result: it is buying the 50% strike in every game. The rule itself fired 3 times.\n")
    cols = ["sched_date", "title", "ticker", "clock_s", "S", "H", "raw_accel", "z", "p_under_mkt", "no_ask_taker", "no_bid_maker", "under", "net_taker_c", "net_maker_bench_c"]
    out.append("The three U1 trades:\n")
    out.append(u1[cols].round(3).to_markdown(index=False))
    # ---------------------------------------------------------------- B
    k = pd.read_parquet(A / "mto/oof_strikes.parquet")
    band = k[k.no_bid.between(0.25, 0.60)].copy()
    band["half_spread"] = band.yes_ask - (band.yes_bid + band.yes_ask) / 2
    band["fee_m"] = band.no_bid.map(lambda p: fee(p, 0.0175))
    band["fee_t"] = band.no_ask.map(lambda p: fee(p, 0.07))
    out.append("\n## B. Media-timeout selection: what the 'edge' measures\n")
    out.append("Implemented (`mto_models.py` `select`, also `primary16.py`): **edge = P_under(source) − NO bid − maker fee**, "
               "trade if ≥ 3¢, one max-edge strike per game in the 25–60¢ band. Because NO bid = 1 − YES ask and market "
               "P(under) = 1 − mid, edge = **(P_source − P_mkt) + (YES ask − mid) − fee = model-vs-mid + half spread − fee**. "
               "For the market control P_source = P_mkt, so its edge is half the spread minus the fee: it is ≥ 3¢ whenever the "
               "spread is wide enough. The label 'edge<0 always' was **wrong**; the 41 market-control signals are wide-spread strikes.\n")
    rows = []
    for src, lab in (("p_c", "challenger"), ("p_b", "baseline"), ("p_under_mkt", "market control")):
        x = band.assign(edge=band[src] - band.no_bid - band.fee_m, model_vs_mid=band[src] - band.p_under_mkt)
        sel = x.sort_values(["espn_id", "edge"], ascending=[True, False]).groupby("espn_id").head(1)
        sel = sel[sel.edge >= 0.03]
        mid_rule = x.assign(e2=x.model_vs_mid - x.fee_m).sort_values(["espn_id", "e2"], ascending=[True, False]).groupby("espn_id").head(1)
        mid_rule = mid_rule[mid_rule.e2 >= 0.03]
        ask_rule = x.assign(e3=x[src] - x.no_ask - x.fee_t).sort_values(["espn_id", "e3"], ascending=[True, False]).groupby("espn_id").head(1)
        ask_rule = ask_rule[ask_rule.e3 >= 0.03]
        rows.append({"source": lab, "signals (frozen rule)": len(sel), "mean edge ¢": 100 * sel.edge.mean(),
                     "of which model−mid ¢": 100 * sel.model_vs_mid.mean(), "of which half-spread ¢": 100 * sel.half_spread.mean(),
                     "fee ¢": -100 * sel.fee_m.mean(), "mean spread ¢": 100 * (sel.yes_ask - sel.yes_bid).mean(),
                     "share of edge from half-spread": (sel.half_spread / (sel.edge + sel.fee_m)).clip(upper=5).median(),
                     "signals if edge vs MID": len(mid_rule), "signals if edge vs taker ASK": len(ask_rule),
                     "under (frozen sel.)": sel.under.mean(), "mkt P(u) (frozen sel.)": sel.p_under_mkt.mean()})
    out.append(pd.DataFrame(rows).round(3).to_markdown(index=False))
    out.append("\nReading: for the market control every cent of 'edge' is spread (its 41 signals have an 8.6¢ mean spread). "
               "For the media-timeout models the spread is a minor part (~11% of the pre-fee edge; most selections survive "
               "an edge measured vs the mid, about 60% survive vs the taker ask). 'Edge vs mid' (model disagreement only) and "
               "'edge vs taker ask' (what a taker must beat) are reported for information; the frozen Nov 25+ rules are not "
               "changed by this file.\n")
    if len(u1):
        out.append(f"\nNote on A: the three U1 trades were deep under favourites (market P(under) {u1.p_under_mkt.min():.2f}–"
                   f"{u1.p_under_mkt.max():.2f}, NO ask {u1.no_ask_taker.min():.2f}–{u1.no_ask_taker.max():.2f}). In those games no "
                   "strike near 50% had a valid quote at 16:00, so the 'strike nearest 50%' was a ~90% strike. They are not "
                   "25–60¢ trades.\n")
    # PRIMARY16 dev check of the same decomposition (frozen coefficients, dev games)
    try:
        import sys
        sys.path.insert(0, str(HERE))
        import primary16 as p16
        fz = json.loads(p16.FROZEN.read_text())
        y = p16.panel("c16_dev", True)
        _, pch = p16.predict(y, fz)
        y = y.assign(p_ch=pch, half_spread=y.yes_ask - (y.yes_bid + y.yes_ask) / 2,
                     fee_m=y.no_bid.map(lambda p: fee(p, 0.0175)))
        y["edge"] = y.p_ch - y.no_bid - y.fee_m
        s = y[y.edge >= 0.03]
        out.append(f"\nPRIMARY16 (dev games, frozen coefficients, strike nearest 50%): {len(s)} of {len(y)} games pass edge ≥ 3¢; "
                   f"mean edge {100 * s.edge.mean():.2f}¢ = model−mid {100 * (s.p_ch - s.p_under_mkt).mean():+.2f}¢ + half-spread "
                   f"{100 * s.half_spread.mean():.2f}¢ − fee {100 * s.fee_m.mean():.2f}¢. With edge measured vs the mid, "
                   f"{int(((y.p_ch - y.p_under_mkt - y.fee_m) >= 0.03).sum())} games would pass.\n")
    except Exception as e:  # noqa: BLE001
        out.append(f"\nPRIMARY16 dev decomposition skipped: {e}\n")
    (HERE / "RECONCILE.md").write_text("\n".join(out))
    print("\n".join(out))


if __name__ == "__main__":
    main()
