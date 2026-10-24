"""Shared machinery for the hypothesis families: load sides with features, detect shocks, attach outcomes, and
game-clustered inference."""

from __future__ import annotations

from functools import lru_cache

import numpy as np
import pandas as pd

from . import data as D
from . import events as E


@lru_cache(maxsize=64)
def sides(gk: str, purpose: str = "dev"):
    out = []
    for s in E.side_frames(gk, purpose):
        raw = s.attrs["raw"]
        s = E.add_features(s)
        s.attrs["raw"] = raw
        out.append(s)
    return tuple(out)


def end_ns(gk: str) -> int:
    return int(D.games().loc[gk, "end_ns"])


# ----------------------------------------------------------------------------- signal definitions

def lk(L) -> str:
    return str(int(L)) if float(L).is_integer() else str(L)


def shock_mask(s: pd.DataFrame, kind: str, L, thr: float) -> np.ndarray:
    if isinstance(L, (list, tuple)):              # OR over several lookbacks ("within L <= ...")
        m = np.zeros(len(s), bool)
        for x in L:
            m |= shock_mask(s, kind, x, thr)
        return m
    d = s[f"d{lk(L)}"].to_numpy(float)
    p0 = s[f"p0_{lk(L)}"].to_numpy(float)
    if kind == "abs":                       # cents (= probability points on a $1 binary)
        x = d
    elif kind == "rel":                     # fraction of the pre-shock price
        x = d / np.maximum(p0, 0.5)
    elif kind == "logit":
        x = E.logit(s.mid.to_numpy(float)) - E.logit(p0)
    elif kind == "volz":                    # vs trailing realized vol (1 s rms scaled by sqrt(L))
        x = d / np.maximum(s.rv1.to_numpy(float) * np.sqrt(L), 0.25)
    elif kind == "diffz":                   # vs the Brownian-margin sd implied by price and game time left
        x = d / np.maximum(E.diffusion_sd(p0, s.tau.to_numpy(float), L), 0.25)
    elif kind == "accel":                   # second half of the window moved more than the first, total >= thr c
        h = s[f"d{lk(L / 2)}"].to_numpy(float) if f"d{lk(L / 2)}" in s else np.full(len(s), np.nan)
        x = np.where(h > (d - h), d, -np.inf)
    else:
        raise ValueError(kind)
    with np.errstate(invalid="ignore"):
        return np.nan_to_num(x, nan=-np.inf) >= thr


def base_mask(s: pd.DataFrame, end: int) -> np.ndarray:
    """Tradeable grid points: two-sided book, before the final buzzer, not in the first 10 s of a window."""
    ok = s.bid.notna().to_numpy() & s.ask.notna().to_numpy() & (s.t.to_numpy() < end)
    ok &= s.period.notna().to_numpy()
    return ok


def regime_mask(s: pd.DataFrame, regime: dict) -> np.ndarray:
    m = np.ones(len(s), bool)
    p0 = s["p0_2"].to_numpy(float)
    if "p_max" in regime:
        m &= p0 < regime["p_max"]
    if "p_min" in regime:
        m &= p0 >= regime["p_min"]
    if "late_max" in regime:
        m &= s.late_clock.to_numpy(float) <= regime["late_max"]
    if "late_min" in regime:
        m &= s.late_clock.to_numpy(float) > regime["late_min"]
    if "period_max" in regime:
        m &= s.period.to_numpy(float) <= regime["period_max"]
    if "margin_abs_max" in regime:
        m &= np.abs(s.margin.to_numpy(float)) <= regime["margin_abs_max"]
    if "margin_in" in regime:
        lo, hi = regime["margin_in"]
        mg = s.margin.to_numpy(float)
        m &= (mg >= lo) & (mg <= hi)
    if "spread_max" in regime:
        m &= (s.ask - s.bid).to_numpy(float) <= regime["spread_max"]
    return m


def triggers(spec: dict, games: list[str], purpose: str = "dev", cooldown: float = 10.0,
             extra=None, excursions: bool = True) -> pd.DataFrame:
    """All first-trigger events of ``spec`` over ``games`` with features and outcomes."""
    rows = []
    for gk in games:
        end = end_ns(gk)
        for s in sides(gk, purpose):
            cond = shock_mask(s, spec["kind"], spec["L"], spec["thr"])
            cond &= base_mask(s, end) & regime_mask(s, spec.get("regime", {}))
            if extra is not None:
                cond &= extra(s)
            idx = E.first_triggers(cond, cooldown)
            if len(idx) == 0:
                continue
            o = E.outcomes(s, idx, end, excursions)
            f = s.iloc[idx][["t", "side", "mid", "bid", "ask", "bid_q", "ask_q", "spread", "period", "clock_s",
                             "late_clock", "tau", "margin", "poss_team", "last_action", "last_sub", "rv1",
                             "d0.5", "d1", "d2", "d5", "d10", "p0_2", "imb0", "imb3", "imb10", "micro_dev",
                             "flow1", "flow2", "flow5", "ofi1", "ofi2", "ofi5", "vol2", "ask_depl3", "bid_build3",
                             "ad0", "ad3", "ad10", "bd0", "bd3", "bd10", "obs_clock_s", "obs_margin"]].reset_index(drop=True)
            f["game_key"] = gk
            f["grid_i"] = idx
            rows.append(pd.concat([f, o.drop(columns=["t"])], axis=1))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


# ----------------------------------------------------------------------------- inference

def cluster_boot(df: pd.DataFrame, col: str, n: int = 10_000, seed: int = 7, stat: str = "mean"):
    """Game-clustered bootstrap of the event-weighted mean: resample games with replacement."""
    d = df[["game_key", col]].dropna()
    if d.empty:
        return np.nan, np.nan, np.nan, 0, 0
    gsum = d.groupby("game_key")[col].agg(["sum", "count"])
    s, c = gsum["sum"].to_numpy(), gsum["count"].to_numpy()
    rng = np.random.default_rng(seed)
    k = len(s)
    ix = rng.integers(0, k, size=(n, k))
    num, den = s[ix].sum(1), c[ix].sum(1)
    with np.errstate(invalid="ignore", divide="ignore"):
        bs = num / den
    est = s.sum() / c.sum()
    lo, hi = np.nanpercentile(bs, [2.5, 97.5])
    p_le0 = float(np.mean(bs <= 0))                 # one-sided bootstrap p for mean > 0
    return est, lo, hi, p_le0, int(c.sum())


def summarize(ev: pd.DataFrame, cols: list[str], n_boot: int = 4000) -> pd.DataFrame:
    rows = []
    for c in cols:
        est, lo, hi, p, n = cluster_boot(ev, c, n_boot)
        rows.append({"outcome": c, "n": n, "games": ev.game_key.nunique() if len(ev) else 0, "mean": est,
                     "lo95": lo, "hi95": hi, "p_mean_le_0": p,
                     "hit_rate": float((ev[c] > 0).mean()) if len(ev) else np.nan})
    return pd.DataFrame(rows)


def matched_controls(ev: pd.DataFrame, regime_fn, L: float = 1.0, quiet_c: float = 0.5, per_trigger: int = 20,
                     purpose: str = "dev", seed: int = 11, cooldown_s: float = 10.0) -> pd.DataFrame:
    """Control grid points from the same game and side, in the same regime, with no shock (|d_L| < quiet_c) and
    nowhere within ``cooldown_s`` of a trigger; same outcome columns as the triggers."""
    rng = np.random.default_rng(seed)
    rows = []
    for (gk, side), x in ev.groupby(["game_key", "side"]):
        end = end_ns(gk)
        s = [f for f in sides(gk, purpose) if f.side.iloc[0] == side][0]
        ok = base_mask(s, end) & np.asarray(regime_fn(s), bool)
        ok &= np.abs(s[f"d{lk(L)}"].to_numpy(float)) < quiet_c
        trig = x.grid_i.to_numpy()
        k = int(cooldown_s / E.STEP)
        near = np.zeros(len(s), bool)
        for i in trig:
            near[max(i - k, 0):i + k + 1] = True
        cand = np.flatnonzero(ok & ~near)
        if len(cand) == 0:
            continue
        pick = np.sort(rng.choice(cand, size=min(len(cand), per_trigger * len(trig)), replace=False))
        o = E.outcomes(s, pick, end, excursions=False)
        f = s.iloc[pick][["side", "mid", "late_clock", "margin", "p0_2"]].reset_index(drop=True)
        f["game_key"] = gk
        rows.append(pd.concat([f, o], axis=1))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()


def diff_boot(ev: pd.DataFrame, ctl: pd.DataFrame, col: str, n: int = 4000, seed: int = 5):
    """Trigger mean minus control mean, game-clustered bootstrap (games resampled jointly)."""
    a = ev[["game_key", col]].dropna().groupby("game_key")[col].agg(["sum", "count"])
    b = ctl[["game_key", col]].dropna().groupby("game_key")[col].agg(["sum", "count"])
    gk = a.index.intersection(b.index)
    a, b = a.loc[gk], b.loc[gk]
    if len(gk) == 0:
        return np.nan, np.nan, np.nan, np.nan, 0
    rng = np.random.default_rng(seed)
    ix = rng.integers(0, len(gk), size=(n, len(gk)))
    A = a["sum"].to_numpy()[ix].sum(1) / a["count"].to_numpy()[ix].sum(1)
    B = b["sum"].to_numpy()[ix].sum(1) / b["count"].to_numpy()[ix].sum(1)
    d = A - B
    est = a["sum"].sum() / a["count"].sum() - b["sum"].sum() / b["count"].sum()
    return est, np.percentile(d, 2.5), np.percentile(d, 97.5), float(np.mean(d <= 0)), len(gk)
