"""Backtest tables for the deep-ITM rule (SPEC.md). Importable: ev_columns(df), summarize(x, cols), base_mask(...)."""
import numpy as np, pandas as pd
def fee(p, r): p = np.asarray(p, float) / 100; return np.ceil(r * 100 * p * (1 - p) * 100 - 1e-9) / 100
def ev_columns(df):
    d = df.copy(); w = 100.0 * d.no_wins.astype(float)
    d["ev_ask"] = w - d.ask - fee(d.ask, .0700); d["ev_mid"] = w - d.mid - fee(d.mid, .0175)
    for k in (0, 1, 2):
        p = d.bid + k; ok = p < d.ask - 1e-9; a = w - p - fee(p, .0175); d[f"ev_k{k}_assumed"] = np.where(ok, a, np.nan)
        for nm in ("s", "o"):
            for h in ("q300", "qend"):
                q = d.get(f"{h}_{nm}_k{k}"); frac = np.clip(q / 100.0, 0, 1) if q is not None else np.nan
                d[f"ev_k{k}_{nm}_{h[1:]}"] = np.where(ok, frac * a, np.nan); d[f"fill_k{k}_{nm}_{h[1:]}"] = np.where(ok, frac, np.nan)
    return d
def base_mask(d, steps=3, minbid=59, spread=4, exact=False):
    m = (d.bid >= minbid) & (d.age <= 60) & (d.spread <= spread)
    m &= (d.atm_offset == steps) if exact else (d.atm_offset >= steps); return m
def summarize(x, cols, B=2000, seed=0):
    r = np.random.default_rng(seed); g = x.groupby("espn_id")[cols].mean(); out = {"games": len(g), "entries": len(x)}
    for c in cols:
        v = g[c].dropna().values; out[c] = float(v.mean()) if len(v) else np.nan
        if len(v) > 2: m = v[r.integers(0, len(v), (B, len(v)))].mean(axis=1); out[c + "_lo"], out[c + "_hi"] = float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))
    return out
