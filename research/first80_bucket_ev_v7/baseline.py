"""Baselines (PREREG.md "Outcome"): EV per filled trade (bootstrap 95% CI, 10,000 resamples), win rate (net > 0),
per-signal EV (unfilled = 0), fill and stop rates, and the breakeven win rate at the V7 economics, for
DEV, HOLDOUT (a) strict (warehouse tape, the prereg set), HOLDOUT (a+) all 2026-27 tape (recorded extension), and the
live trades (b). Run only after data/cutpoints.json is frozen and committed.

Writes data/baseline.json.

Run: ROLLER/.venv/bin/python research/first80_bucket_ev_v7/baseline.py
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

import v7common as C

MAKER, TAKER = C.S.e.MAKER, C.S.e.TAKER


def fee(p, k):
    return C.S.fee(p, k)


def boot_ci(x, n=10_000, seed=20261105):
    x = np.asarray(x, float)
    if len(x) == 0:
        return [None, None]
    rng = np.random.default_rng(seed)
    m = np.sort(x[rng.integers(0, len(x), size=(n, len(x)))].mean(axis=1))
    return [round(float(m[int(0.025 * n)]), 2), round(float(m[int(0.975 * n) - 1]), 2)]


def breakeven(net):
    net = np.asarray(net, float)
    w, l = net[net > 0], -net[net <= 0]
    if not len(w) or not len(l):
        return None
    return round(float(l.mean() / (w.mean() + l.mean())), 4)


def nominal_breakeven(fp, stop: bool):
    win = 100 - fp - fee(fp, MAKER)
    loss = fp + fee(fp, MAKER) if not stop else fp - C.STOP_LEVEL + fee(fp, MAKER) + fee(C.STOP_LEVEL, TAKER)
    return round(loss / (win + loss), 4)


def block(sig):
    tr = sig[sig.tradable]
    out = {"signals_total": int(len(sig)), "dead_86_at_trigger": int((sig.status == "DEAD_86").sum()), "tradable_signals": int(len(tr))}
    for m in ("through", "touch"):
        f = tr[tr[f"filled_{m}"].astype("boolean").fillna(False).astype(bool)]
        d = {"filled": int(len(f)), "fill_rate": round(len(f) / len(tr), 4) if len(tr) else None,
             "mean_fill_price": round(float(f[f"fill_price_{m}"].mean()), 3) if len(f) else None,
             "unfilled_reasons": tr[~tr[f"filled_{m}"].astype("boolean").fillna(False).astype(bool)][f"unfilled_reason_{m}"].value_counts().to_dict()}
        for ex in ("stop", "hold"):
            net = f[f"net_{ex}_{m}"].astype(float).values
            per_sig = np.concatenate([net, np.zeros(len(tr) - len(f))])
            d[ex] = {"ev_per_fill_c": round(float(net.mean()), 3) if len(net) else None, "ev_ci95": boot_ci(net),
                     "win_rate": round(float((net > 0).mean()), 4) if len(net) else None, "n": int(len(net)),
                     "ev_per_signal_c": round(float(per_sig.mean()), 3) if len(per_sig) else None,
                     "breakeven_win_rate_realized": breakeven(net),
                     "breakeven_win_rate_nominal_at_mean_fill": nominal_breakeven(float(f[f"fill_price_{m}"].mean()), ex == "stop") if len(f) else None}
        if len(f):
            d["stop"]["stop_fire_rate"] = round(float(f[f"stop_fired_{m}"].mean()), 4)
            fired = f[f[f"stop_fired_{m}"].astype(bool)]
            d["stop"]["stopped_that_settled_yes"] = int(fired.team_won.sum())
            d["stop"]["mean_exit_vwap"] = round(float(fired[f"stop_exit_vwap_{m}"].mean()), 2) if len(fired) else None
            d["stop"]["ev_per_fill_c_size157"] = round(float(f[f"net_stop157_{m}"].mean()), 3)
            d["hold_team_win_rate"] = round(float(f.team_won.mean()), 4)
        out[m] = d
    return out


def main():
    dev = pd.read_parquet(C.OUT / "signals_dev.parquet")
    ho = pd.read_parquet(C.OUT / "signals_holdout.parquet")
    res = {"DEV (NBA 2025-26 regular season)": block(dev),
           "HOLDOUT (a) strict: 2026-27 games with warehouse tape": block(ho[ho.in_warehouse]),
           "HOLDOUT (a+) all 2026-27 tape (warehouse + Kalshi public; extension)": block(ho),
           "HOLDOUT (a+) regular season only": block(ho[ho.phase.fillna("REGULAR_SEASON").ne("PRESEASON") & (ho.game_date >= "2026-10-20")])}
    lv = pd.read_parquet(C.OUT / "live_trades.parquet")
    oc = lv.outcome_c.values
    res["HOLDOUT (b) live trades (bot_1 NBA FIRST80, per contract)"] = {
        "n": int(len(lv)), "win_rate": round(float(lv.win.mean()), 4), "ev_c_per_contract_mean": round(float(oc.mean()), 3), "ev_ci95": boot_ci(oc),
        "ev_c_size_weighted": round(float(100 * lv.net.sum() / lv.max_count.sum()), 3), "net_usd": round(float(lv.net.sum()), 2),
        "breakeven_win_rate_realized": breakeven(oc), "stopped_or_closed": int((lv.how == "CLOSED").sum()),
        "mean_entry_price_c": round(float(lv.entry_price_avg_c.mean()), 3),
        "by_era_approx": {k: {"n": int(len(g)), "win": round(float(g.win.mean()), 3), "ev_c": round(float(g.outcome_c.mean()), 2)} for k, g in lv.groupby("era_approx")}}
    res["nominal_breakeven_at_fill_79_80_81"] = {f"{fp}c": {"hold": nominal_breakeven(fp, False), "stop22": nominal_breakeven(fp, True)} for fp in (79, 80, 81)}
    (C.OUT / "baseline.json").write_text(json.dumps(res, indent=1, default=str))
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
