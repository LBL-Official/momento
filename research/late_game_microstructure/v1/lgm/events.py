"""Event study: late-game price shocks on the composite winner book and what follows them.

Every game is viewed from both teams ("sides"). A side's price is its composite mid in cents; its ask is the cheapest
way to buy that team's win exposure (either winner market), its bid the best way to sell it. A move that is UP for one
side is DOWN for the other, so studying upward shocks on both sides counts every move exactly once.

Signals are evaluated on the 100 ms as-of grid (what was known at grid time t on the receive clock). Executable
outcomes are looked up on the raw book events (exact as-of at t + latency).
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import grid as GR

STEP = 0.1                                   # grid step, seconds
HORIZONS = (0.5, 1, 2, 3, 5, 10, 15, 30)     # forward horizons, seconds
LATENCIES = (0.0, 0.1, 0.25, 0.5, 1.0)       # signal -> order-at-exchange latency, seconds
TAKER, MAKER = 0.07, 0.0175


def fee_c(p_c, rate=TAKER):
    """Kalshi quadratic fee in cents per contract at price p (cents)."""
    p = np.clip(np.asarray(p_c, float), 0, 100)
    return rate * p * (100 - p) / 100.0


def _norm_ppf(p):
    from scipy.stats import norm
    return norm.ppf(p)


def side_frames(gk: str, purpose: str = "dev"):
    """Two oriented frames (home, away) on the 100 ms grid + raw book arrays for execution."""
    g, raw = GR.load(gk, purpose)
    g = g[~g.after_end.to_numpy() | (g.t <= g.t[~g.after_end].max() + 30e9)].reset_index(drop=True)
    w = raw.wall_ns.to_numpy(np.int64)
    out = []
    for side in ("home", "away"):
        s = pd.DataFrame({"t": g.t.to_numpy(np.int64), "game_key": gk, "side": side})
        if side == "home":
            s["bid"], s["ask"], s["bid_q"], s["ask_q"] = g.bid, g.ask, g.bid_q, g.ask_q
            for k in GR.DEPTH_K:
                s[f"bd{k}"], s[f"ad{k}"] = g[f"bd{k}"], g[f"ad{k}"]
            s["flow"], s["ofi"] = g.flow, g.ofi
            s["margin"] = g.margin_home
            s["obs_margin"] = g.obs_margin_home
            s["won"] = g.home_won.astype(bool)
            rb, ra = raw.bid.to_numpy(float), raw.ask.to_numpy(float)
            rbq, raq = raw.bid_q.to_numpy(float), raw.ask_q.to_numpy(float)
            rad = {k: raw[f"ad{k}"].to_numpy(float) for k in GR.DEPTH_K}
            rbd = {k: raw[f"bd{k}"].to_numpy(float) for k in GR.DEPTH_K}
        else:
            s["bid"], s["ask"], s["bid_q"], s["ask_q"] = 100 - g.ask, 100 - g.bid, g.ask_q, g.bid_q
            for k in GR.DEPTH_K:
                s[f"bd{k}"], s[f"ad{k}"] = g[f"ad{k}"], g[f"bd{k}"]
            s["flow"], s["ofi"] = -g.flow, -g.ofi
            s["margin"] = -g.margin_home
            s["obs_margin"] = -g.obs_margin_home
            s["won"] = ~g.home_won.astype(bool)
            rb, ra = 100 - raw.ask.to_numpy(float), 100 - raw.bid.to_numpy(float)
            rbq, raq = raw.ask_q.to_numpy(float), raw.bid_q.to_numpy(float)
            rad = {k: raw[f"bd{k}"].to_numpy(float) for k in GR.DEPTH_K}
            rbd = {k: raw[f"ad{k}"].to_numpy(float) for k in GR.DEPTH_K}
        for c in ("period", "clock_s", "poss_team", "last_action", "last_sub", "last_action_ns", "obs_period",
                  "obs_clock_s", "after_end", "vol", "n_tr", "n_upd", "spread"):
            s[c] = g[c].to_numpy()
        s["mid"] = (s.bid + s.ask) / 2
        s["micro"] = (s.bid * s.ask_q + s.ask * s.bid_q) / (s.bid_q + s.ask_q)
        s.attrs["raw"] = {"w": w, "bid": rb, "ask": ra, "bid_q": rbq, "ask_q": raq, "ad": rad, "bd": rbd}
        out.append(s)
    return out


def add_features(s: pd.DataFrame) -> pd.DataFrame:
    """Lagged changes, trailing volatility, depth imbalance, flow windows, time left."""
    m = s.mid.to_numpy(float)
    n = len(m)

    def lag(a, sec):
        k = int(round(sec / STEP))
        r = np.full(n, np.nan)
        r[k:] = a[:-k] if k else a
        return r

    for L in (0.5, 1, 2, 3, 5, 10):
        s[f"d{L}"] = m - lag(m, L)
        s[f"p0_{L}"] = lag(m, L)
    # trailing realized vol of 1 s mid changes over the prior 300 s (excludes the most recent 10 s)
    d1 = s["d1"].to_numpy()
    sq = pd.Series(np.nan_to_num(d1) ** 2)
    cnt = pd.Series(np.isfinite(d1).astype(float))
    win = int(300 / STEP)
    rms = np.sqrt(sq.rolling(win, min_periods=win // 3).sum() / cnt.rolling(win, min_periods=win // 3).sum())
    s["rv1"] = np.r_[np.full(100, np.nan), rms.to_numpy()[:-100]]       # shift 10 s
    # time left in the game (seconds of game clock), regulation only; OT treated as its own period
    per = s.period.to_numpy(float)
    clk = s.clock_s.to_numpy(float)
    s["tau"] = np.where(per <= 4, (4 - per) * 720 + clk, clk)
    s["late_clock"] = np.where(per >= 4, clk, np.inf)                       # seconds left in Q4/OT
    # depth imbalance within k cents of each touch
    for k in (0, 3, 10):
        b, a = s[f"bd{k}"].to_numpy(float), s[f"ad{k}"].to_numpy(float)
        s[f"imb{k}"] = (b - a) / np.maximum(b + a, 1e-9)
    s["micro_dev"] = s.micro - s.mid
    for L in (1, 2, 5):
        k = int(round(L / STEP))
        s[f"flow{L}"] = s.flow.rolling(k, min_periods=1).sum()
        s[f"ofi{L}"] = s.ofi.rolling(k, min_periods=1).sum()
        s[f"vol{L}"] = s.vol.rolling(k, min_periods=1).sum()
    # ask-side depletion: ask depth within 3c now vs 5 s ago
    s["ask_depl3"] = np.log1p(s.ad3.to_numpy(float)) - np.log1p(lag(s.ad3.to_numpy(float), 5))
    s["bid_build3"] = np.log1p(s.bd3.to_numpy(float)) - np.log1p(lag(s.bd3.to_numpy(float), 5))
    return s


def asof(raw: dict, t_ns: np.ndarray):
    i = np.searchsorted(raw["w"], t_ns, side="right") - 1
    i = np.clip(i, 0, len(raw["w"]) - 1)
    return i


def outcomes(s: pd.DataFrame, idx: np.ndarray, end_ns: int, excursions: bool = True) -> pd.DataFrame:
    """Forward outcomes for grid rows ``idx`` of side frame ``s``."""
    raw = s.attrs["raw"]
    t = s.t.to_numpy(np.int64)[idx]
    m = s.mid.to_numpy(float)
    won = s.won.to_numpy(bool)[idx]
    settle_v = np.where(won, 100.0, 0.0)
    close_ns = end_ns + 2_000_000_000            # positions open past the buzzer are valued at settlement
    res = {"t": t}
    tg = s.t.to_numpy(np.int64)
    for h in HORIZONS:
        j = np.searchsorted(tg, t + int(h * 1e9), side="right") - 1
        fwd = np.where(t + int(h * 1e9) > close_ns, settle_v, m[np.clip(j, 0, len(m) - 1)])
        res[f"fm{h}"] = fwd - m[idx]
    for d in LATENCIES:
        te = t + int(d * 1e9)
        ie = asof(raw, te)
        a_e = raw["ask"][ie]
        aq_e = raw["ask_q"][ie]
        res[f"ask_L{d}"] = a_e
        res[f"askq_L{d}"] = aq_e
        res[f"midL{d}"] = (raw["ask"][ie] + raw["bid"][ie]) / 2
        for h in HORIZONS:
            tx = te + int(h * 1e9)
            ix = asof(raw, tx)
            past = tx > close_ns
            b_x = np.where(past, settle_v, raw["bid"][ix])
            fx = np.where(past, 0.0, fee_c(raw["bid"][ix]))
            res[f"pnl_L{d}_h{h}"] = b_x - a_e - fee_c(a_e) - fx
            res[f"mfm_L{d}_h{h}"] = np.where(past, settle_v, (raw["ask"][ix] + raw["bid"][ix]) / 2) - res[f"midL{d}"]
        res[f"hold_L{d}"] = settle_v - a_e - fee_c(a_e)
    res["settle"] = settle_v
    if not excursions:
        return pd.DataFrame(res)
    # excursions of the exit (bid) price after entry at L=0.25
    d = 0.25
    te = t + int(d * 1e9)
    i0 = asof(raw, te)
    for h in (5, 10, 30):
        i1 = asof(raw, te + int(h * 1e9))
        mfe, mae, tmfe = [], [], []
        for a_, b_, ent in zip(i0, i1, raw["ask"][i0]):
            seg = raw["bid"][a_:b_ + 1]
            if len(seg) == 0 or not np.isfinite(ent):
                mfe.append(np.nan); mae.append(np.nan); tmfe.append(np.nan)
                continue
            k = int(np.nanargmax(seg))
            mfe.append(np.nanmax(seg) - ent); mae.append(np.nanmin(seg) - ent)
            tmfe.append((raw["w"][a_ + k] - raw["w"][a_]) / 1e9)
        res[f"mfe{h}"], res[f"mae{h}"], res[f"tmfe{h}"] = mfe, mae, tmfe
    res["settle"] = settle_v
    return pd.DataFrame(res)


def first_triggers(cond: np.ndarray, cooldown_s: float = 10.0) -> np.ndarray:
    """Indices where cond is true after having been false for at least cooldown_s (a sustained condition does not
    re-trigger): the first observable phase of each move."""
    k = int(round(cooldown_s / STEP))
    idx = np.flatnonzero(cond)
    if len(idx) == 0:
        return idx.astype(np.int64)
    gap = np.diff(np.r_[-10**9, idx])
    return idx[gap > k].astype(np.int64)


def logit(p_c):
    p = np.clip(np.asarray(p_c, float) / 100.0, 0.005, 0.995)
    return np.log(p / (1 - p))


def diffusion_sd(p_c, tau_s, L):
    """sd (cents) of a win-probability change over L seconds for a Brownian score margin with tau seconds left."""
    from scipy.stats import norm
    p = np.clip(np.asarray(p_c, float) / 100.0, 0.005, 0.995)
    return 100 * norm.pdf(norm.ppf(p)) * np.sqrt(L / np.maximum(np.asarray(tau_s, float), 1.0))
