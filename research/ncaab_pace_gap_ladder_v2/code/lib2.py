import sys, glob, json
from pathlib import Path
V1 = Path("/Users/user/Desktop/Momento/research/ncaab_2h_acceleration_v1"); ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(V1 / "code"))
import numpy as np, pandas as pd, panel
from lib import game_means, boot_ci
NETEXIT = panel.NETEXIT; BLK = 5; L = 2160

def load_all():
    df, P = panel.load_entries(include_rec=True); df = panel.add_history(df)
    metas, arrs = [], []
    for f in sorted(glob.glob(str(ROOT / "out/gw/*.parquet"))):
        metas.append(pd.read_parquet(f)); arrs.append(np.load(f.replace(".parquet", ".npz"))["a"])
    M = pd.concat(metas, ignore_index=True); A = np.concatenate(arrs)
    M["gwi"] = np.arange(len(M)); key = {(r.espn_id, r.window): r.gwi for r in M.itertuples()}
    df["gwi"] = [key.get((a, b), -1) for a, b in zip(df.espn_id, df.window)]
    keep = (df.gwi >= 0).values & (df.spread <= 10).values & (df.H1 >= 20).values
    df, P = df[keep].reset_index(drop=True), P[keep]
    m = M.set_index("gwi").loc[df.gwi]
    for c in ("I0", "vol_med", "mkt_sd", "S0", "left0"): df[c] = m[c].values
    e0 = 40 - df.left0
    df["gap"] = ((df.I0 - df.S0) / df.left0) / (df.S0 / e0) - 1             # desk pace gap, as a fraction
    df["gap_h1"] = ((df.I0 - df.S0) / df.left0) / (df.H1 / 20.0) - 1
    df["split"] = np.where(df.date <= "2026-11-17", "DEV", np.where(df.get("src").eq("recorder"), "EVAL2", "EVAL1"))
    # reversion blocks per game-window (live desk gap path) -> first block with gap <= thr
    I, S, left = A[:, 0, :], A[:, 1, :], A[:, 2, :]; e = 40 - left
    with np.errstate(all="ignore"):
        gpath = ((I - S) / left) / (S / e) - 1
    gpath = np.where((e >= 3) & (left >= 0.5) & np.isfinite(gpath), gpath, np.nan)
    def first(cond): return np.where(cond.any(axis=1), cond.argmax(axis=1), L)
    j25 = first(gpath <= 0.25)
    g0 = df.groupby("gwi").gap.first(); jh = np.full(len(M), L)
    thr = (0.5 * g0.reindex(range(len(M)))).values
    jh = first(gpath <= thr[:, None])
    off = np.round((df.t_entry - df.t_anchor) / BLK).clip(0, None).values.astype(int)
    df["jrev25"] = np.maximum(0, j25[df.gwi.values] - off); df["jrevhalf"] = np.maximum(0, jh[df.gwi.values] - off)
    df.loc[j25[df.gwi.values] >= L, "jrev25"] = L; df.loc[jh[df.gwi.values] >= L, "jrevhalf"] = L
    # DEV-learned vol terciles later
    return df, P

def exit_grid():
    ex = []
    for dl in ("15m", "nto", "settle"):
        for tp in (None, 8, 12, 16, 20, 25):
            for sl in (None, 8, 12, 20): ex.append(dict(tp=tp, sl=sl, dl=dl, rev=None))
    for rev in ("25", "half"):
        for sl in (None, 12):
            for tp in (None, 16): ex.append(dict(tp=tp, sl=sl, dl="settle", rev=rev))
    return ex
def exit_name(x): return f"TP{x['tp'] or '-'}|SL{x['sl'] or '-'}|{x['rev'] and 'REV' + x['rev'] + '|' or ''}{x['dl']}"

def simulate(df, P, exits, entry="no_bid"):
    """-> dict name -> net cents per contract (n,), plus common arrays"""
    n = len(df)
    e = (df.no_bid if entry == "no_bid" else df.no_ask if entry == "no_ask" else df.mid).values.astype(float)
    rate = panel.TAKER if entry == "no_ask" else panel.MAKER; c0 = e + panel.fee_c(e, rate)
    settle = np.where(df.no_wins.values, 100.0, 0.0) - c0
    mx, mn, last = P[:, 0, :].astype(np.int16), P[:, 1, :].astype(np.int16), P[:, 2, :].astype(np.int16)
    jj = np.arange(L)[None, :]; endb = np.minimum(L, np.ceil(df.game_end_s.values / BLK).astype(int))
    live = (jj < endb[:, None]) & (mx >= 0)
    lastf = pd.DataFrame(np.where(last >= 0, last, np.nan)).ffill(axis=1).values; lastf = np.where(np.isnan(lastf), 0, lastf).astype(int)
    ar = np.arange(n)
    def firstj(c): return np.where(c.any(axis=1), c.argmax(axis=1), L)
    jtp = {tp: firstj((mx >= (e + tp)[:, None]) & live) for tp in (8, 12, 16, 20, 25)}
    jsl = {sl: firstj((mn >= 0) & (mn <= (e - sl)[:, None]) & (jj < endb[:, None])) for sl in (8, 12, 20)}
    nto = np.where(np.isnan(df.nxt_to_s.values), df.game_end_s.values, df.nxt_to_s.values)
    dlb = {"15m": np.full(n, 180), "nto": np.minimum(L, (nto // BLK).astype(int)), "settle": np.full(n, L)}
    out = {}
    for x in exits:
        cand = {}
        cand["sl"] = jsl[x["sl"]] if x["sl"] else np.full(n, L); cand["tp"] = jtp[x["tp"]] if x["tp"] else np.full(n, L)
        cand["rv"] = (df.jrev25.values if x["rev"] == "25" else df.jrevhalf.values) if x["rev"] else np.full(n, L)
        d = dlb[x["dl"]]; cand["dl"] = np.where(d >= endb, L, np.maximum(d - 1, 0))      # exits at the last full block before the deadline; L = no deadline exit (settlement)
        cand["rv"] = np.where(cand["rv"] >= endb, L, cand["rv"])
        order = ["sl", "tp", "rv", "dl"]; J = np.stack([cand[k] for k in order], axis=1)
        w = J.argmin(axis=1); jw = J[ar, w]                     # argmin returns the first minimum = priority order
        res = settle.copy()                                     # nothing triggered -> settlement
        trig = jw < L; jc = np.clip(jw, 0, L - 1)
        v_sl = NETEXIT[np.clip(mn[ar, jc], 0, 100)] - c0
        v_tp = NETEXIT[np.clip((e + (x["tp"] or 0)).astype(int), 0, 99)] - c0
        v_last = NETEXIT[np.clip(lastf[ar, jc], 0, 100)] - c0
        val = np.where(w == 0, v_sl, np.where(w == 1, v_tp, v_last))
        out[exit_name(x)] = np.where(trig, val, res)
    return out, dict(e=e, c0=c0, settle=settle, jtp=jtp, jsl=jsl, mx=mx, mn=mn, lastf=lastf, endb=endb)
