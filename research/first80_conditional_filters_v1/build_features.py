"""Features F1-F16 (PREREG.md) at the signal instant t = trigger_ts, information available at t only.

- Game state, 3PT, rebounds, possessions, lead changes: ESPN plays known at t (common.EspnGame: a play counts once the
  running max of wallclock over the play sequence has passed, so no later event leaks in).
- Price path: the signalled team's Kalshi trade tape up to and including the trigger print.
- F1 tip-off price: last print before the ESPN tip within 30 min, else the 1-min candle close.
- Pregame spread / total: ESPN summary pickcenter (prereg), else ESPN core odds (recorded deviation); never a live line.
DEV games whose clock fell back to the NBA CDN modeled clock take F3/F4/F5/F7 from that clock's snapshot; their
box-score features stay missing.

Writes data/features_{dev,holdout}.parquet keyed by signal_id. No outcomes are read.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/build_features.py
"""
from __future__ import annotations

import json
import math
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

import v7common as C
import features_lib as FL
from build_signals import tape_from_cache

SIG_COLS = ["signal_id", "set", "event_id", "espn_id", "ticker", "team", "is_home", "tip_ts", "trigger_ts", "trigger_price", "segment",
            "clock_source", "tape_source", "period_at_trigger", "clock_rem_at_trigger", "margin_clock", "total_clock"]  # no outcome columns

_CTX = {}


def ctx():
    if not _CTX:
        for k, wh in (("DEV", C.WH_DEV), ("HOLDOUT", C.WH_HO)):
            _CTX[k] = ({p.stem: p for p in (wh / "normalized/nba/trades").rglob("*.parquet")},
                       {p.stem: p for p in (wh / "normalized/nba/candles_1m").rglob("*.parquet")})
    return _CTX


def team_tape(r):
    trades, _ = ctx()[r["set"]]
    if r["tape_source"] == "warehouse":
        return C.S.tape_from_parquet(trades[r["ticker"]])
    return tape_from_cache(r["ticker"])


def team_candles(r):
    _, candles = ctx()[r["set"]]
    return FL.candles_for(r["ticker"], candles.get(r["ticker"]))


def features_at(r, t, price_at_t, tape, eg):
    """Every feature at instant t for the team r['ticker']; eg = EspnGame or None."""
    f = {}
    o, how = FL.open_price(tape, r["tip_ts"], team_candles(r)) if r.get("tip_ts") is not None else (np.nan, "no_reliable_tip")
    f["F1_open_price"], f["F1_method"] = o, how
    f["F2_move_from_open"] = price_at_t - o if not np.isnan(o) else np.nan
    f["F6_home"] = bool(r["is_home"])
    sp, tot, src = FL.pregame_line(r.get("espn_id"), r["team"], bool(r["is_home"]))
    f["pregame_spread_team"], f["pregame_total"], f["line_source"] = sp, tot, src
    f.update(FL.path_features(tape, t))
    if eg is not None:
        f.update(FL.state_features(eg, t, bool(r["is_home"]), sp, tot))
        f["state_source"] = "espn"
    elif r.get("margin_clock") is not None and not pd.isna(r.get("margin_clock")):
        p, rem, m = int(r["period_at_trigger"]), float(r["clock_rem_at_trigger"] or 0.0), float(r["margin_clock"])
        secs_left = (4 - p) * 720 + rem if p <= 4 else 0.0
        f.update({"F3_margin": m, "F4_secs_left": secs_left, "F5_lead_vs_time": m / math.sqrt(secs_left / 60.0 + 1.0), "state_source": "cdn"})
        if r.get("total_clock") is not None and not pd.isna(r.get("total_clock")):
            f["F7_total_pts"] = float(r["total_clock"])
            elapsed = FL.REG_S - secs_left
            if tot is not None:
                f["F10_total_dev"] = float(r["total_clock"]) - tot * elapsed / FL.REG_S
            if sp is not None:
                f["F9_spread_dev"] = m - (-sp) * elapsed / FL.REG_S
    return f


def load_eg(espn_id):
    if not espn_id:
        return None
    eg = C.EspnGame(C.espn_summary(espn_id))
    return eg if eg.ok else None


def one(r):
    tape = team_tape(r)
    eg = load_eg(r.get("espn_id")) if r["clock_source"] == "espn" else None
    f = features_at(r, r["trigger_ts"], r["trigger_price"], tape, eg)
    f["signal_id"] = r["signal_id"]
    f["F4_segment"] = r["segment"]
    return f


def main(sets=("dev", "holdout")):
    for name in sets:
        sig = pd.read_parquet(C.OUT / f"signals_{name}.parquet", columns=SIG_COLS)
        rows = sig.to_dict("records")
        with ProcessPoolExecutor(8) as ex:
            feats = list(ex.map(one, rows, chunksize=8))
        df = pd.DataFrame(feats)
        df = df[["signal_id"] + [c for c in df.columns if c != "signal_id"]]
        df.to_parquet(C.OUT / f"features_{name}.parquet", index=False)
        miss = {c: int(df[c].isna().sum()) for c in df.columns if c.startswith("F")}
        print(name, len(df), "missing:", miss, flush=True)
        print(name, "line_source", df.line_source.value_counts(dropna=False).to_dict(), "F1_method", df.F1_method.value_counts(dropna=False).to_dict(),
              "F8_method", df.get("F8_method", pd.Series(dtype=object)).value_counts(dropna=False).to_dict(), flush=True)


if __name__ == "__main__":
    import sys

    main(tuple(sys.argv[1].split(",")) if len(sys.argv) > 1 else ("dev", "holdout"))
