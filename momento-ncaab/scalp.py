"""Short-horizon quote dynamics for the scalp view, in CENTS: target NO midpoint change vs a benchmark built from the OTHER strikes
(neighbor fair, target excluded). Observations come from receipt-time ladder snapshots (2 s). Beta is fit only on earlier observations in
comparable (clock, probability band, spread) conditions and is suppressed when unstable. Research only; fills/queues are NOT modelled here."""
from __future__ import annotations
import math
from collections import deque, defaultdict
import calc

HORIZONS = (15, 30, 60)
SER: dict = defaultdict(lambda: deque(maxlen=900))        # ticker -> (t, bid, ask, bench)
OBS: dict = defaultdict(lambda: deque(maxlen=4000))                             # (h, clock b, prob b, spread b) -> [(t_end, dP_c, dB_c, d_bid_c, d_ask_c)]
MIN_N, MIN_VAR = 50, 0.25                                 # need >=50 earlier obs and benchmark variance >= (0.5c)^2

def _bucket(left, mid, spread):
    return (int(left // 5) if left is not None else -1, min(4, int(mid * 5)) if mid is not None else -1, 0 if spread is None else 1 if spread <= .02 else 2 if spread <= .05 else 3)

def _at(series, t, tol=3.0):
    best = None
    for s in reversed(series):                 # newest first; stop once we are past the target
        if s[0] < t - tol: break
        if abs(s[0] - t) <= tol and (best is None or abs(s[0] - t) < abs(best[0] - t)): best = s
    return best

def observe(t, left, rungs):
    """rungs: list of dicts with ticker, strike, yes_bid, no_bid. Appends the series point and, per horizon, an observation."""
    for r in rungs:
        nb = r.get("no_bid"); na = (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
        if nb is None or na is None or na <= nb: continue
        nf = calc.neighbor_fair(rungs, r["ticker"])["p"]
        if nf is None: continue
        s = SER[r["ticker"]]; s.append((t, nb, na, nf))
        for h in HORIZONS:
            o = _at(s, t - h)
            if o is None or o is s[-1]: continue
            mid = (nb + na) / 2; mid0 = (o[1] + o[2]) / 2
            OBS[(h,) + _bucket(left, mid, na - nb)].append((t, 100 * (mid - mid0), 100 * (nf - o[3]), 100 * (nb - o[1]), 100 * (na - o[2])))

_FITC: dict = {}
def fit(h, left, mid, spread, now):
    k = (h,) + _bucket(left, mid, spread); c = _FITC.get(k)
    if c and now - c[0] < 10: return c[1]
    r = _fit(h, k, now); _FITC[k] = (now, r); return r

def _fit(h, k, now):
    xs = [o for o in OBS.get(k, []) if now - o[0] > 2 * h]   # earlier observations only
    n = len(xs)
    if n < MIN_N: return {"ok": False, "n": n, "reason": f"needs >={MIN_N} earlier observations in comparable conditions"}
    mb = sum(o[2] for o in xs) / n; mp = sum(o[1] for o in xs) / n
    vb = sum((o[2] - mb) ** 2 for o in xs) / (n - 1)
    if vb < MIN_VAR: return {"ok": False, "n": n, "reason": "benchmark variance too small to estimate beta"}
    cov = sum((o[2] - mb) * (o[1] - mp) for o in xs) / (n - 1); beta = cov / vb; alpha = mp - beta * mb
    res = [o[1] - alpha - beta * o[2] for o in xs]; sd = math.sqrt(sum(r * r for r in res) / (n - 2))
    res1 = [o[1] - o[2] for o in xs]; m1 = sum(res1) / n; sd1 = math.sqrt(sum((r - m1) ** 2 for r in res1) / (n - 1))
    return {"ok": True, "n": n, "beta": beta, "alpha": alpha, "resid_sd": sd, "resid_sd_beta1": sd1, "beta1_center": m1,
            "beta_adds_value": sd < 0.95 * sd1}   # beta must cut residual scatter >5% vs the beta=1 benchmark to count

def now_state(ticker, h, left, mid, spread, now):
    s = SER.get(ticker)
    if not s or len(s) < 2: return None
    cur = s[-1]; o = _at(s, cur[0] - h)
    if o is None: return None
    dP = 100 * ((cur[1] + cur[2]) / 2 - (o[1] + o[2]) / 2); dB = 100 * (cur[3] - o[3]); dbid = 100 * (cur[1] - o[1]); dask = 100 * (cur[2] - o[2])
    dsp = 100 * ((cur[2] - cur[1]) - (o[2] - o[1]))
    f = fit(h, left, mid, spread, now); out = {"h": h, "dP_c": dP, "dB_c": dB, "dbid_c": dbid, "dask_c": dask, "dspread_c": dsp, "fit": f}
    out["resid_beta1_c"] = dP - dB
    if f["ok"]:
        out["resid_beta_c"] = dP - f["alpha"] - f["beta"] * dB
        out["z_beta"] = out["resid_beta_c"] / f["resid_sd"] if f["resid_sd"] > 1e-9 else None
        out["z_beta1"] = (dP - dB - f["beta1_center"]) / f["resid_sd_beta1"] if f["resid_sd_beta1"] > 1e-9 else None
    # event class: bid withdrawal vs whole-ladder repricing
    if dbid <= -2 and abs(dask) <= 1 and abs(dB) <= 1 and dsp >= 2: out["event"] = "BID_WITHDRAWAL"
    elif abs(dB) >= 2 and abs(dP) >= 1: out["event"] = "LADDER_REPRICING"
    else: out["event"] = "QUIET"
    return out
