"""Shared builder for the deep-ITM study (archive + recorder). Entries at 8 clock windows with bid/ask/mid/spread, ladder steps above ATM, market-implied total I0, and print-based fills for a
resting NO bid at b, b+1, b+2 (strict = prints strictly through, opt = at or through). READ-ONLY."""
import sys, math
from pathlib import Path
V2 = Path("/Users/user/Desktop/Momento/research/ncaab_pace_gap_ladder_v2/code"); sys.path.insert(0, str(V2))
import numpy as np, pandas as pd
from build_gw import curve, quant
WIN = {"1H12": (1, 720), "1H6": (1, 360), "HALF": (1, 0.5), "2H16": (2, 960), "2H12": (2, 720), "2H8": (2, 480), "2H5": (2, 300), "2H3": (2, 180)}
LAT, SCAN, FRESH = 1.0, 120, 60.0; HOR = (300, "end"); MO = (60, 180)

def anchors_from_sb(ts, per, clk, home, away):
    S = home + away; out = {}
    for w, (p, thr) in WIN.items():
        idx = np.nonzero((per == p) & (clk <= thr))[0]
        if not len(idx): continue
        i = int(idx[0])
        if w != "HALF" and clk[i] < thr - 150: continue
        i1 = np.nonzero(per == 1)[0]; h1 = float(S[i]) if w == "HALF" else (float(S[i1[-1]]) if p == 2 and len(i1) else np.nan)
        out[w] = dict(t=float(ts[i]), S=float(S[i]), clk=float(clk[i]), per=p, margin=float(abs(home[i] - away[i])), H1=h1)
    return out

def fill_info(tr, t0, price, horizon_end):
    """tr = (wall_s, no_price_c, qty) of YES-taker prints. price in cents (resting NO bid)."""
    out = {}
    if tr is None: tr = (np.array([]), np.array([]), np.array([]))
    ts, pr, q = tr; lo, hi = np.searchsorted(ts, t0 + LAT, side="left"), np.searchsorted(ts, t0 + horizon_end, side="right"); ts, pr, q = ts[lo:hi], pr[lo:hi], q[lo:hi]
    for nm, m in (("s", pr < price - 1e-9), ("o", pr <= price + 1e-9)):
        tt, qq = ts[m], q[m]; out[f"t_{nm}"] = float(tt[0] - t0) if len(tt) else np.nan
        out[f"q300_{nm}"] = float(qq[tt - t0 <= 300].sum()); out[f"qend_{nm}"] = float(qq.sum())
    return out

def entries(g, Sg, anchors, trades, meta, bid_sz=None, ask_sz=None):
    """g: tickers, strike, nb, na (NO bid/ask, dollars; NaN = no quote), age, T0, n, no_wins. Sg: score per grid second. meta: dict(date, id, src, pre_total, final, ot)."""
    rows = []
    for w, a in anchors.items():
        ka = int(math.ceil(a["t"] - g.T0))
        if ka < 0 or ka >= g.n - 60: continue
        left0 = (20 + a["clk"] / 60) if a["per"] == 1 else a["clk"] / 60; e0 = 40 - left0
        if e0 < 3 or a["S"] <= 0 or left0 <= 0.5: continue
        kk = min(g.n, ka + SCAN + 1)
        valid = (~np.isnan(g.nb[:, ka:kk])) & (~np.isnan(g.na[:, ka:kk])) & (g.na[:, ka:kk] > g.nb[:, ka:kk]) & (g.age[:, ka:kk] <= FRESH)
        ents = []
        for si in range(len(g.tickers)):
            if not valid[si].any(): continue
            ks = ka + int(np.argmax(valid[si]))
            if math.floor(g.strike[si]) + 1 - a["S"] < 1: continue
            ents.append((si, ks))
        if len(ents) < 3: continue
        I0 = quant(curve(g, ka), 0.5)
        mids = {si: 100 * (g.nb[si, ks] + g.na[si, ks]) / 2 for si, ks in ents}; atm = min(mids, key=lambda i: abs(mids[i] - 50)); order = sorted(mids, key=lambda i: g.strike[i]); rank = {si: j for j, si in enumerate(order)}
        for si, ks in ents:
            off = rank[si] - rank[atm]; bid, ask = round(100 * g.nb[si, ks], 2), round(100 * g.na[si, ks], 2)
            if off < 1 or bid < 40: continue
            t0 = g.T0 + ks; rec = dict(date=meta["date"], espn_id=meta["id"], src=meta["src"], window=w, ticker=g.tickers[si], strike=float(g.strike[si]), t0=t0, S=a["S"], left0=left0, e0=e0, margin=a["margin"], H1=a["H1"], I0=I0,
                                      pre_total=meta.get("pre_total", np.nan), bid=bid, ask=ask, mid=(bid + ask) / 2, spread=ask - bid, age=float(g.age[si, ks]), atm_offset=int(off), nrung=len(ents), no_wins=bool(g.no_wins[si]),
                                      final_total=meta["final"], ot=bool(meta["ot"]), game_end_s=float(g.n - ks))
            if bid_sz is not None: rec["bid_sz"] = float(bid_sz[si, ks]); rec["ask_sz"] = float(ask_sz[si, ks])
            for k in (0, 1, 2):
                p = bid + k
                if p >= ask - 1e-9: continue
                fi = fill_info(trades.get(g.tickers[si]), t0, p, g.n - ks)
                for nm, v in fi.items(): rec[f"{nm}_k{k}"] = v
                for nm in ("s", "o"):
                    tf = fi[f"t_{nm}"]
                    if tf == tf:
                        kf = min(g.n - 1, int(round(ks + LAT + tf)))
                        for m in MO:
                            b = g.nb[si, min(g.n - 1, kf + m)]; rec[f"mo{m}_{nm}_k{k}"] = np.nan if np.isnan(b) else 100 * b - p
            rows.append(rec)
    return rows
