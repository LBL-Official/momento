"""Canonical FIRST80 live trade ledger + decision-time feature table (steps 1-2 of the study brief).

Source of truth: PORTFOLIO ledger (kind=trades, GET only; pulled to data/raw/). Reconciled against the independent
2026-11-05 snapshot in research/first80_v7_lossday_2026_11/data/exec/ for the overlapping period.

PRIMARY sample  = owner bot_1, strategy FIRST80, attribution EXACT, KXNBAGAME (NBA) or KXNCAAMBGAME (NCAAB), kept separate.
EXCLUDED        = owner manual (MANUAL_WEB / MANUAL_DESK) and bot_2 2839MRRV (a different strategy on the same host).
Version         = by opened_ms against data/strategy_versions.json (deployment times from the release repo's git log). The
                  stop-22 exit regime starts at the V6.2 owner decision on 2026-10-23 (live before the CHI@MIL 1:00 PM PT game).
Decision time   = the replay engine's trigger_ts (first in-window ask >= 80 equivalent: first taker BUY print >= 80 after a
                  print < 80) for the same team; the order submission and the first fill come later (fill - trigger is reported).
                  Trades the replay cannot match keep fill-time features and are labelled FILL_TIME (never in discovery).
Standardised    = net_c_per_contract (100*net/max_count) and net_per_dollar (net/entry_cost); raw cash `net` kept beside.

Run: ROLLER/.venv/bin/python research/first80_conditional_filters_v1/build_ledger.py
"""
from __future__ import annotations

import glob
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
OUT = HERE / "data"
STOP_START = datetime(2026, 10, 23, 20, 0, tzinfo=timezone.utc)  # V6.2 taker stop live (owner 2026-10-23, before 1 PM PT)
FIXED_VERSIONS = [  # (effective_utc, id, exit regime for the NBA lane)
    ("2026-10-09T05:47:00", "V5_hold", "HOLD"), ("2026-10-17T10:48:00", "V6.1_hold", "HOLD"),
    ("2026-10-23T20:00:00", "V6.2_stop22", "STOP22"), ("2026-11-04T09:01:00", "V7_stop22", "STOP22"),
    ("2026-11-10T08:20:00", "V7.1-7.2_stop22", "STOP22"), ("2026-11-11T06:36:00", "V7.3_stop22", "STOP22")]


def version_of(ms):
    iso = datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    cur = ("PRE_V5", "HOLD")
    for eff, vid, ex in FIXED_VERSIONS:
        if iso >= eff:
            cur = (vid, ex)
    return cur


def main():
    raw_path = sorted(glob.glob(str(OUT / "raw/portfolio_trades_*.json")))[-1]
    raw = json.load(open(raw_path))
    df = pd.DataFrame(raw["rows"])
    df["lg"] = np.where(df.ticker.str.startswith("KXNBAGAME"), "NBA", np.where(df.ticker.str.startswith("KXNCAAMBGAME"), "NCAAB", "OTHER"))
    df["event_id"] = df.ticker.str.rsplit("-", n=1).str[0]
    df["opened_utc"] = pd.to_datetime(df.opened_ms, unit="ms", utc=True)
    df["closed_utc"] = pd.to_datetime(df.closed_ms, unit="ms", utc=True)
    df["is_primary"] = (df.owner == "bot_1") & (df.strategy == "FIRST80") & (df.attribution == "EXACT") & df.lg.isin(["NBA", "NCAAB"])
    df["exclusion"] = np.where(df.is_primary, "", np.where(df.owner == "manual", "MANUAL", np.where(df.owner == "bot_2", "OTHER_STRATEGY_2839MRRV", "OTHER")))
    v = df.opened_ms.map(version_of)
    df["version"], df["exit_regime"] = v.str[0], v.str[1]
    df["entry_price_c"] = 100.0 * df.entry_cost / df.max_count
    df["net_c_per_contract"] = 100.0 * df.net / df.max_count
    df["net_per_dollar"] = df.net / df.entry_cost
    df["win"] = df.net > 0
    df["stop_exit"] = df.how == "CLOSED"
    df["flag_partial_fills"] = df.n_fills > 3  # ask-follow reposts make several fills normal; >3 = repricing or partials, informational
    df["flag_anomalous_entry"] = df.entry_price_c < 70
    df["flag_tiny_size"] = df.max_count < 10
    df["flag_fractional_count"] = (df.max_count % 1) != 0
    df["flag_duplicate_ticker"] = df.duplicated("ticker", keep=False)
    df["flag_stop_regime_boundary"] = (df.opened_utc < STOP_START) & (df.closed_utc >= STOP_START)  # open across the regime change

    # ---- reconciliation vs the independent 2026-11-05 snapshot (same endpoint, different pull, earlier time)
    snap = json.load(open(next(Path(HERE.parent / "first80_v7_lossday_2026_11/data/exec").glob("portfolio_ledger_trades_*.json"))))
    srows = snap["rows"] if isinstance(snap, dict) else snap
    sdf = pd.DataFrame(srows)
    m = sdf.merge(df[["ticker", "opened_ms", "net", "max_count", "entry_cost", "how"]], on=["ticker", "opened_ms"], how="outer", suffixes=("_snap", "_now"), indicator=True)
    both = m[m._merge == "both"]
    rec = {
        "ledger_snapshot_now": Path(raw_path).name, "rows_now": int(len(df)), "rows_snap_2026_11_05": int(len(sdf)),
        "matched_on_ticker_opened_ms": int(len(both)), "only_in_snapshot": int((m._merge == "left_only").sum()),
        "net_mismatch_matched": int((np.abs(both.net_snap - both.net_now) > 0.005).sum()),
        "count_mismatch_matched": int((np.abs(both.max_count_snap - both.max_count_now) > 1e-6).sum()),
        "how_mismatch_matched": int((both.how_snap != both.how_now).sum()),
        "only_in_snapshot_rows": m[m._merge == "left_only"][["ticker", "opened_ms"]].to_dict("records"),
    }
    # owner/strategy totals now
    tot = df.groupby(["exclusion", "lg"]).agg(n=("net", "size"), wins=("win", "sum"), net=("net", "sum"), fees=("fees", "sum")).reset_index()
    rec["totals_now"] = json.loads(tot.to_json(orient="records"))
    rec["sum_net_all_rows"] = float(df.net.sum())

    # ---- decision-time features (NBA primary only: the replay engine and ESPN joins exist for NBA)
    sig = pd.read_parquet(OUT / "signals_holdout.parquet")
    fe = pd.read_parquet(OUT / "features_holdout.parquet").merge(pd.read_parquet(OUT / "extra_features_holdout.parquet"), on="signal_id", how="left")
    s2 = sig[["signal_id", "event_id", "ticker", "trigger_ts", "trigger_price", "segment", "tradable", "status", "clock_source"]].rename(
        columns={"trigger_ts": "decision_ts", "trigger_price": "decision_price_c", "segment": "decision_segment"})
    df = df.merge(s2, on=["event_id", "ticker"], how="left")
    df = df.merge(fe.drop(columns=[c for c in ("F4_segment",) if c in fe.columns]), on="signal_id", how="left")
    df["decision_time_basis"] = np.where(df.lg != "NBA", "NOT_BUILT_NCAAB", np.where(df.signal_id.notna(), "TRIGGER_TIME", "FILL_TIME_OR_MISSING"))
    df["fill_minus_decision_s"] = df.opened_ms / 1000.0 - df.decision_ts
    # fill-time-only fallbacks are NOT used for discovery; kept in live_trades.parquet from build_live.py
    nb = df[df.is_primary & (df.lg == "NBA")]
    rec["nba_primary"] = {"n": int(len(nb)), "with_trigger_time_features": int(nb.signal_id.notna().sum()),
                          "fill_minus_decision_s_quantiles": nb.fill_minus_decision_s.quantile([.05, .25, .5, .75, .95]).round(1).to_dict(),
                          "fill_before_decision": int((nb.fill_minus_decision_s < 0).sum())}
    df.to_parquet(OUT / "canonical_ledger.parquet", index=False)
    df.to_csv(OUT / "canonical_ledger.csv", index=False)
    (OUT / "ledger_reconciliation.json").write_text(json.dumps(rec, indent=1, default=str))
    print(json.dumps({k: v for k, v in rec.items() if k not in ("only_in_snapshot_rows",)}, indent=1, default=str))


if __name__ == "__main__":
    main()
