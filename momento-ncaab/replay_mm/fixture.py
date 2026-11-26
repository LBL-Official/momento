"""Task F: Virginia-Marquette execution fixture (KXNCAAMBTOTAL-26NOV25UVAMARQ, 2026-11-25 = frozen forward holdout). Used ONLY to list tape candidates for a
known account round trip and to check fee arithmetic. Nothing is fitted on it and it is not part of any aggregate. Reads the local copy of the S3 hour
(19Z) that was already downloaded; no network."""
import glob, json, sys
from pathlib import Path
import numpy as np, pandas as pd, pyarrow.parquet as pq
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import calc

D = Path("/private/tmp/claude-501/vamarq"); EVENT = "KXNCAAMBTOTAL-26NOV25UVAMARQ"

def main():
    tus, trs = sorted(glob.glob(str(D / "tu/*.parquet"))), sorted(glob.glob(str(D / "tr/*.parquet")))
    if not tus or not trs: return {"available": False, "note": "local fixture hour files missing; network not used"}
    flt = [("ticker", ">=", EVENT), ("ticker", "<", EVENT + "~")]
    tu = pd.concat([pq.read_table(f, columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4"], filters=flt).to_pandas() for f in tus]).sort_values("wall_ns")
    tr = pd.concat([pq.read_table(f, columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side"], filters=flt).to_pandas() for f in trs]).sort_values("wall_ns")
    t0 = tu.wall_ns.min()
    out = {"available": True, "event": EVENT, "rows_quotes": len(tu), "rows_prints": len(tr), "span_s": round((tu.wall_ns.max() - t0) / 1e9),
           "note": "FROZEN-HOLDOUT FIXTURE: not used for fitting, not in any aggregate"}
    # --- fee arithmetic on the known account facts
    fills = [(200, 0.47, True), (100, 0.30, True), (300, 0.58, True)]
    fe = [calc.fee(q, p, m) for q, p, m in fills]
    cost = 200 * 0.47 + 100 * 0.30; sales = 300 * 0.58
    gross = sales - cost
    out["fees"] = {"cost": round(cost, 2), "sales": round(sales, 2), "gross": round(gross, 2), "fee_each_leg_maker": fe, "modelled_total_maker": round(sum(fe), 2),
                   "implied_total_from_net_47.48": round(gross - 47.48, 2), "implied_vs_modelled_gap": round(sum(fe) - (gross - 47.48), 2),
                   "all_taker_would_be": round(sum(calc.fee(q, p, False) for q, p, _ in fills), 2),
                   "consistent": bool(abs(sum(fe) - (gross - 47.48)) <= 0.02),
                   "note": "$124.00 cost and $174.00 sales are exact; net 47.48 implies 2.52 fees; ceil-per-leg maker fees give 2.53 (one cent of per-fill rounding)"}
    # --- candidates
    cands = []
    for t, g in tr.groupby("ticker"):
        px = g.no_price_e4.values / 1e4; ct = g.count_h.values / 100.0; ts = (g.wall_ns.values - t0) / 1e9
        lo = (px >= 0.29) & (px <= 0.325); hi = (px >= 0.55) & (px <= 0.61)
        if not lo.any() or not hi.any(): continue
        # a buy at ~30c needs prints at/below 30c; a later maker sale at 58c needs prints at/above 58c
        b30 = (px <= 0.30 + 1e-9); s58 = (px >= 0.58 - 1e-9)
        first_lo = ts[lo][0]; later_hi = ts[hi & (ts > first_lo)]
        cands.append({"ticker": t, "strike": int(t.rsplit("-", 1)[1]) - 0.5, "prints": int(len(g)), "n_lo_prints_29_32c": int(lo.sum()), "contracts_lo": round(float(ct[lo].sum()), 1),
                      "contracts_at_or_below_30c": round(float(ct[b30].sum()), 1), "first_lo_s": round(float(first_lo)), "last_lo_s": round(float(ts[lo][-1])),
                      "n_hi_prints_55_61c_after_lo": int(len(later_hi)), "contracts_hi_after": round(float(ct[hi & (ts > first_lo)].sum()), 1),
                      "contracts_at_or_above_58c_after": round(float(ct[s58 & (ts > first_lo)].sum()), 1), "first_hi_after_s": round(float(later_hi[0])) if len(later_hi) else None})
    out["candidates"] = sorted(cands, key=lambda c: -min(c["contracts_at_or_below_30c"], 100) - min(c["contracts_at_or_above_58c_after"], 300))
    # 47c leg: strikes with sizeable prints at/below 47c
    c47 = []
    for t, g in tr.groupby("ticker"):
        px = g.no_price_e4.values / 1e4; ct = g.count_h.values / 100.0; ts = (g.wall_ns.values - t0) / 1e9
        m = (px >= 0.46) & (px <= 0.475)
        if m.any(): c47.append({"ticker": t, "contracts_46_47.5c": round(float(ct[m].sum()), 1), "first_s": round(float(ts[m][0]))})
    out["prints_near_47c"] = sorted(c47, key=lambda c: -c["contracts_46_47.5c"])
    rows = []
    for t, g in tr.groupby("ticker"):
        px = g.no_price_e4.values / 1e4; ct = g.count_h.values / 100.0
        rows.append({"ticker": t, "prints": int(len(g)), "contracts": round(float(ct.sum()), 1), "min_no_px": float(px.min()), "max_no_px": float(px.max()),
                     "contracts_le_30c": round(float(ct[px <= 0.30 + 1e-9].sum()), 1), "contracts_29_32.5c": round(float(ct[(px >= 0.29) & (px <= 0.325)].sum()), 1),
                     "contracts_ge_56c": round(float(ct[px >= 0.56].sum()), 1), "contracts_ge_58c": round(float(ct[px >= 0.58 - 1e-9].sum()), 1)})
    out["per_strike_hour_summary"] = rows
    out["hour_window_utc"] = [str(pd.to_datetime(tu.wall_ns.min())), str(pd.to_datetime(tu.wall_ns.max()))]
    out["unambiguous"] = False
    n_full = [c for c in out["candidates"] if c["contracts_at_or_below_30c"] >= 100 and c["contracts_at_or_above_58c_after"] >= 300]
    out["full_size_candidates"] = [c["ticker"] for c in n_full]
    out["verdict"] = ("single candidate strike: " + n_full[0]["ticker"]) if len(n_full) == 1 else (f"{len(n_full)} strikes could carry the full-size round trip; strike not identified")
    return out

if __name__ == "__main__":
    r = main(); print(json.dumps(r, indent=1)[:6000])
    Path(__file__).with_name("fixture_result.json").write_text(json.dumps(r, indent=1))
