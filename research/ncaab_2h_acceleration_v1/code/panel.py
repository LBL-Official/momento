"""Assemble the entry panel: history-based expectations (expanding, earlier dates only), entry economics, exit policies. Pure functions."""
from __future__ import annotations
import math, glob
from pathlib import Path
import numpy as np, pandas as pd
ROOT = Path(__file__).resolve().parents[1]; ARCH = Path.home() / "MomentoArchive/ncaab/h2pace"
TAKER, MAKER = 0.07, 0.0175
BLK = 5
DEV_END = "2026-11-17"          # chronological split (frozen in SPEC.md before any evaluation date was read)

def fee_c(p_c, rate):
    """Kalshi quadratic fee, cents per contract for a 100-contract order, ceil to the cent (the dollars-per-100 figure equals cents per contract)."""
    p = np.asarray(p_c, float) / 100.0
    return np.ceil(rate * 100 * p * (1 - p) * 100 - 1e-9) / 100.0
NETEXIT = np.array([b - float(fee_c(b, TAKER)) for b in range(0, 101)])     # cents received per contract selling at NO bid b (taker)

def load_entries(dates=None, include_rec=False):
    fs = sorted(glob.glob(str(ROOT / "out/entries/2026-*.parquet")))
    if include_rec: fs += sorted(glob.glob(str(ROOT / "out/entries/rec_2026-*.parquet")))
    dfs, ps = [], []
    for f in fs:
        d = Path(f).stem.replace("rec_", "")
        if dates and d not in dates: continue
        x = pd.read_parquet(f)
        if not len(x): continue
        dfs.append(x); ps.append(np.load(f.replace(".parquet", "_paths.npz"))["p"])
    df = pd.concat(dfs, ignore_index=True); P = np.concatenate(ps)
    assert len(df) == len(P)
    return df, P

def games_table():
    g = pd.read_parquet(ARCH / "panel/games.parquet")
    g["ot_points"] = g.ot_points.fillna(0)
    return g[["sched_date", "espn_id", "F", "S2", "reg_total", "pre_total", "final_total"]]

def accel_cols(df):
    """The requested definitions: points_needed = max(0, floor(K)+1-S); first_half_rate = H1/20; required_rate = needed/T; acceleration = required/first_half_rate - 1 (percent)."""
    df = df.copy()
    df["needed"] = np.maximum(0, np.floor(df.strike) + 1 - df.S)
    df["h1_rate"] = df.H1 / 20.0
    df["req_rate"] = df.needed / df["T"]
    df["accel"] = (df.req_rate / df.h1_rate - 1) * 100            # percent
    return df

def add_history(df):
    """Expanding, earlier-dates-only context. exp_H1 = OLS of first-half points on the pregame total (Kalshi-derived close, panel/games.pre_total);
    abs percentile of H1; usual remaining-scoring rate at the same window (mean of earlier games' (regulation total - S)/T)."""
    g = games_table(); gm = g.set_index("espn_id")
    df = df.copy(); df["pre_total"] = df.espn_id.map(gm.pre_total)
    df["reg_total"] = df.espn_id.map(gm.reg_total)
    if "pre_total_rec" in df:
        r = df.pre_total_rec.notna() & df.pre_total.isna(); df.loc[r, "pre_total"] = df.pre_total_rec[r]
        r = df.reg_total.isna() & (df.get("src") == "recorder") & ~df.ot.astype(bool); df.loc[r, "reg_total"] = df.final_total[r]
    dates = sorted(df.date.unique())
    exp_h1, pct, usual = {}, {}, {}
    gw = df.drop_duplicates(["espn_id", "window"])[["date", "espn_id", "window", "S", "T", "reg_total"]].copy()
    for d in dates:
        prior = g[g.sched_date < d]
        pp = prior.dropna(subset=["pre_total", "F"])
        coef = np.polyfit(pp.pre_total, pp.F, 1) if len(pp) >= 40 else None
        exp_h1[d] = coef
        pct[d] = np.sort(prior.F.dropna().values) if len(prior) >= 40 else None
        for w in ("HALF", "TO1"):
            pw = gw[(gw.date < d) & (gw.window == w)]
            usual[(d, w)] = float(((pw.reg_total - pw.S) / pw["T"]).mean()) if len(pw) >= 40 else np.nan
    df["exp_H1"] = [np.polyval(exp_h1[d], p) if exp_h1[d] is not None and p == p else np.nan for d, p in zip(df.date, df.pre_total)]
    df["surprise"] = df.H1 - df.exp_H1
    df["H1_pct"] = [np.searchsorted(pct[d], h) / len(pct[d]) * 100 if pct[d] is not None else np.nan for d, h in zip(df.date, df.H1)]
    df["usual_rate"] = [usual[(d, w)] for d, w in zip(df.date, df.window)]
    # acceleration (the requested definitions)
    df = accel_cols(df)
    df["gap_usual"] = df.req_rate - df.usual_rate                  # pts/min above the usual remaining rate
    df["accel_usual"] = (df.req_rate / df.usual_rate - 1) * 100
    df["spread"] = df.no_ask - df.no_bid
    df["mid"] = (df.no_ask + df.no_bid) / 2
    df["dist_med"] = df.strike - df.median0
    df["money"] = pd.cut(df.atm_offset, [-99, -3, -1, 0, 2, 99], labels=["OTM3+", "OTM1-2", "ATM", "ITM1-2", "ITM3+"])
    df["h1_pace"] = df.h1_poss / 20.0 * 1.0
    df["h1_ppp"] = df.H1 / df.h1_poss
    df["h1_fta_rate"] = df.h1_fta / df.h1_fga
    return df

def policies(df, P, entry="no_bid", targets=(5, 10, 15, 20)):
    """Per-entry outcomes for one entry-price variant. cents per contract, net of entry fee and (for exits) taker exit fee.
    Returns dict of arrays: e (entry price), c0 (all-in cost), settle (net), and for each target t: reach_t (ever, to game end), time_t (s), exit nets for NTO and 5 min deadlines."""
    n = len(df)
    e = (df.no_bid if entry == "no_bid" else df.no_ask if entry == "no_ask" else df.mid).values.astype(float)
    rate = TAKER if entry == "no_ask" else MAKER
    c0 = e + fee_c(e, rate); out = {"e": e, "c0": c0}
    out["settle"] = np.where(df.no_wins.values, 100.0, 0.0) - c0
    mx, mn, last = P[:, 0, :].astype(np.int16), P[:, 1, :].astype(np.int16), P[:, 2, :].astype(np.int16)
    L = P.shape[2]; jj = np.arange(L)[None, :]
    endblk = np.minimum(L, np.ceil(df.game_end_s.values / BLK).astype(int))[:, None]
    live = (jj < endblk) & (mx >= 0)
    lastf = pd.DataFrame(np.where(last >= 0, last, np.nan)).ffill(axis=1).values       # last valid bid carried forward
    lastf = np.where(np.isnan(lastf), 0, lastf).astype(int)
    D = {"nto": np.where(np.isnan(df.nxt_to_s.values), df.game_end_s.values, np.minimum(df.nxt_to_s.values, df.game_end_s.values)),
         "5m": np.minimum(300.0, df.game_end_s.values)}
    for name, d in D.items():
        out[f"D_{name}"] = d
    ends_before = {k: d >= df.game_end_s.values - 1 for k, d in D.items()}
    for t in targets:
        need = c0 + t
        ok = NETEXIT[None, :] >= need[:, None] - 1e-9; reachable = ok[:, :100].any(axis=1) if False else ok[:, 1:100].any(axis=1)
        bstar = np.where(reachable, ok[:, 1:100].argmax(axis=1) + 1, 999)
        hit = (mx >= bstar[:, None]) & live
        anyhit = hit.any(axis=1); first = np.where(anyhit, hit.argmax(axis=1), L)
        out[f"reachable_{t}"] = reachable; out[f"reach_{t}"] = anyhit
        out[f"time_{t}"] = np.where(anyhit, (first + 1) * BLK, np.nan)
        net_hit = np.where(reachable, NETEXIT[np.clip(bstar, 0, 100)] - c0, np.nan)
        for name, d in D.items():
            by = anyhit & ((first + 1) * BLK <= d)
            jd = np.clip((d // BLK).astype(int) - 1, 0, L - 1)
            fb = lastf[np.arange(n), jd]
            fall = np.where(ends_before[name], out["settle"], NETEXIT[fb] - c0)
            out[f"scalp_{t}_{name}"] = np.where(by, net_hit, fall)
            out[f"hit_{t}_{name}"] = by
            out[f"fallback_{t}_{name}"] = ~by
        # drawdown (gross cents of the NO bid vs entry) before first target hit (or whole path to the deadline if never)
        lim = np.where(anyhit, first, np.minimum(endblk[:, 0], 60) - 1)
        mnm = np.where((mn >= 0) & (jj <= lim[:, None]), mn, 999).min(axis=1)
        out[f"dd_{t}"] = np.where(mnm < 999, mnm - e, np.nan)
    # excursions over spans (gross cents of the bid vs entry)
    for name, d in list(D.items()) + [("settle", df.game_end_s.values.astype(float))]:
        lim = np.maximum(1, np.ceil(d / BLK)).astype(int)[:, None]
        m = (jj < np.minimum(lim, endblk)) & (mx >= 0)
        hi = np.where(m, mx, -999); lo = np.where(m & (mn >= 0), mn, 999)
        out[f"mfe_{name}"] = hi.max(axis=1) - e; out[f"mae_{name}"] = lo.min(axis=1) - e
        out[f"t_mfe_{name}"] = hi.argmax(axis=1) * BLK; out[f"t_mae_{name}"] = lo.argmin(axis=1) * BLK
        net_below = m & (lastf - c0[:, None] < 0) if False else m & (NETEXIT[np.clip(lastf, 0, 100)] < c0[:, None])
        out[f"underwater_{name}"] = net_below.sum(axis=1) * BLK / np.maximum(1, m.sum(axis=1) * BLK)
    return out
