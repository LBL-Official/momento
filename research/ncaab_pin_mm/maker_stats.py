"""Historical maker stats for the desk's Maker panel (read-only, local archive 11-03..11-23, no Pinnacle needed so every game counts).
For each window (HT, 2H-TO1, 1H-LAST) x NO-price bucket: a resting NO bid at the touch, strict fill within 300 s (through-prints), then exits; all per $1000 size.
Writes momento-ncaab/hist/maker_stats.json"""
import json, math, sys
from pathlib import Path
import numpy as np, pandas as pd
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parents[1] / "momento-ncaab")); sys.path.insert(0, str(HERE.parents[0] / "ncaab_pace_gap_reversion"))
import calc, study as base
DAYS = [d for d in pd.date_range("2026-11-03", "2026-11-23").strftime("%Y-%m-%d")]
BUCKETS = [(25, 35), (35, 45), (45, 55), (55, 65), (65, 75)]; XS = (8, 12, 16); USD = 1000.0; TTL = 300; HOLD = 300

def windows(g):
    w = {}; pl = g.pl; p1 = pl[pl.period == 1].first_seen_ns.values / 1e9; p2 = pl[pl.period == 2].first_seen_ns.values / 1e9
    i = np.where(g.sb_status == "STATUS_HALFTIME")[0]
    if len(i): w["HT"] = float(g.sb_t[i[0]])
    if len(p2): w["2H-TO1"] = float(p2.min())
    if len(p1): w["1H-LAST"] = float(p1.max())
    return w

def one(g, i, t, bid_c, strict=True):
    p = bid_c / 100.0; qty = int(USD / p); ts, npx, side, cnt = g.tr[i] if g.tr[i] is not None else (np.array([]),) * 4
    m = (ts > t + 1) & (ts <= t + TTL) & (side == "yes") & ((npx < p - 1e-9) if strict else (npx <= p + 1e-9))
    r = dict(filled=bool(m.any()), frac=0.0)
    if not r["filled"]: return r
    tf = float(ts[m][0]); filled = float(min(qty, cnt[m].sum())); r["frac"] = filled / qty
    grid = tf + 1.0 + np.arange(0, HOLD); nb = base.nobid_series(g, i, grid); t_end = tf + HOLD
    px = nb[-1] if np.isfinite(nb[-1]) else np.nan
    fee_in = calc.fee(filled, p, True)
    for X in XS:
        q = (bid_c + X) / 100.0
        mt = (ts > tf) & (ts <= t_end) & (side == "no") & (npx > q + 1e-9); hit = bool(mt.any() and cnt[mt].sum() >= filled)
        r[f"hit{X}"] = hit
        if hit: pnl = filled * q - calc.fee(filled, q, True) - filled * p - fee_in
        elif np.isfinite(px): pnl = filled * px - calc.fee(filled, px, False) - filled * p - fee_in
        else: pnl = np.nan
        r[f"pnl{X}"] = pnl / filled * 100 if np.isfinite(pnl) else np.nan          # cents per filled contract
    r["maxup"] = float(np.nanmax(nb) - p) * 100 if np.isfinite(nb).any() else np.nan
    return r

rows = []
for d in DAYS:
    for g in base.load_day(d):
        for win, t0 in windows(g).items():
            for dt_ in (0, 60, 120):
                t = t0 + dt_; L = g.ladder(t)
                for i in range(len(g.tick)):
                    yb, ya = L[0][i], L[1][i]
                    if not (np.isfinite(yb) and yb > 0 and ya < 1 and ya > yb) or ya - yb > 0.10 + 1e-9: continue
                    nm, nb_ = 1 - (yb + ya) / 2, 1 - ya
                    if not (0.25 <= nm <= 0.75) or nb_ <= 0: continue
                    b = int(round(nb_ * 100)); r = one(g, i, t, b); o = one(g, i, t, b, False); r.update(event=g.event, win=win, nm=nm * 100, bid=b, **{('o_' + k): v for k, v in o.items()}); rows.append(r)
    print(d, len(rows), flush=True)
df = pd.DataFrame(rows); out = {"n_samples": len(df), "n_games": int(df.event.nunique()), "usd": USD, "ttl_s": TTL, "hold_s": HOLD, "span": [DAYS[0], DAYS[-1]], "cells": {}}
for win in ("HT", "2H-TO1", "1H-LAST", "ALL"):
    d0 = df if win == "ALL" else df[df.win == win]
    for lo, hi in BUCKETS:
        x = d0[(d0.nm >= lo) & (d0.nm < hi)]
        if len(x) < 30: continue
        f = x[x.filled]; c = dict(n=len(x), games=int(x.event.nunique()), fill_rate=float(x.filled.mean()), fill_frac_median=float(f.frac.median()) if len(f) else None, fill_frac_mean=float(f.frac.mean()) if len(f) else None, n_filled=len(f))
        for X in XS:
            c[f"hit{X}"] = float(f[f"hit{X}"].mean()) if len(f) else None; c[f"ev{X}_c"] = float(f[f"pnl{X}"].mean()) if len(f) else None
        fo = x[x.o_filled]; c.update(opt_fill_rate=float(x.o_filled.mean()), opt_fill_frac_median=float(fo.o_frac.median()) if len(fo) else None, opt_n_filled=len(fo))
        for X in XS: c[f"opt_hit{X}"] = float(fo[f"o_hit{X}"].mean()) if len(fo) else None; c[f"opt_ev{X}_c"] = float(fo[f"o_pnl{X}"].mean()) if len(fo) else None
        c["maxup_med_c"] = float(f.maxup.median()) if len(f) else None; c["p_maxup_ge8"] = float((f.maxup >= 8).mean()) if len(f) else None
        out["cells"][f"{win}|{lo}-{hi}"] = c
Path(HERE.parents[1] / "momento-ncaab/hist/maker_stats.json").write_text(json.dumps(out, indent=1))
for k, c in out["cells"].items():
    if k.startswith("ALL") or k.startswith("HT"): print(k, {a: (round(b, 2) if isinstance(b, float) else b) for a, b in c.items()})
