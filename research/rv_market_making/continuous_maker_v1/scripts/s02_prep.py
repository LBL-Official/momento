"""Per-game quoting panel on a 5 s decision clock (tip .. final), every full-game contract.

For each decision time t_i (collector receipt clock):
  book at t_i (what the policy sees) and at t_i + 0.5 s (what its order meets): bid, ask, sizes, quote age
  prints: every public print of the game with its exact receipt time (the simulator slices them per step)
  state : score, clock, share of game left, score-change flag (by first_seen)
  signal: cross-market location residual of each team's team-total ladder, three estimators, from the 15 s
          distribution panel row at or before t_i  (flexible convolution `dflex`, normal means `dnorm`,
          ladder medians `dmed`), the flexible scale, and each team-total contract's local slope (cents / point)
  controls: 60 s signed taker flow and absolute mid change per contract
Output: ~/MomentoArchive/rv_mm/cm1/prep/<game>.npz     (JD_FORWARD=1 -> the separate forward root)
"""
import argparse, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from jd.common import FORWARD, NS, WORK, build_grid, hours_for, load, load_trades, universe  # noqa: E402
from jd.payoff import Spec  # noqa: E402
from cm.flex import Curve, fit_shift_scale, reference  # noqa: E402

CM = os.path.join(os.path.expanduser("~/MomentoArchive/rv_mm/cm1"), "forward" if FORWARD else "")
STEP = 5.0
LAT = NS // 2
FINE = "--fine" in sys.argv


def ladder_points(specs, bid, ask, var, lo=0.03, hi=0.97):
    k, p, w = [], [], []
    for j, s in enumerate(specs):
        if s.var != var or not (np.isfinite(bid[j]) and np.isfinite(ask[j])):
            continue
        b, a = bid[j] / 100, ask[j] / 100
        if s.sign < 0:
            b, a = 1 - a, 1 - b
        m = (a + b) / 2
        if lo <= m <= hi:
            k.append(s.k); p.append(m); w.append(1.0 / max((a - b) / 2, 0.005) ** 2)
    return np.array(k), np.array(p), np.array(w)


def flex_row(specs, bid, ask, mT, mM, mH, mA):
    """Returns per team (dflex, scale, rmse, dmed) and slope per contract (NaN where not a team total)."""
    out = {"H": (np.nan,) * 4, "A": (np.nan,) * 4}
    slope = np.full(len(specs), np.nan)
    kT, pT, _ = ladder_points(specs, bid, ask, "T"); kM, pM, _ = ladder_points(specs, bid, ask, "M")
    if len(kT) < 4 or len(kM) < 4 or not np.all(np.isfinite([mT[1], mM[1], mM[0], mH[1], mA[1]])):
        return out, slope
    cT, cM = Curve(kT, pT), Curve(kM, pM)
    if not (cT.ok and cM.ok):
        return out, slope
    r = float(np.clip((mH[1] ** 2 - mA[1] ** 2) / (mT[1] * mM[1]), -0.4, 0.4))
    for team in "HA":
        k, p, w = ladder_points(specs, bid, ask, team, 0.06, 0.94)
        if len(k) < 3:
            continue
        cX = Curve(k, p)
        if not cX.ok:
            continue
        gx = np.arange(k.min() - 14, k.max() + 14.01, 0.5)
        ref = reference(cT, cM, team, r, mT[1], mM[1], mM[0], gx)
        if ref is None:
            continue
        d, s, rmse, mu = fit_shift_scale(k, p, w, gx, ref)
        out[team] = (d, s, rmse, cX.median() - mu)
        for j, sp in enumerate(specs):
            if sp.var == team and sp.family == "TEAM_TOTAL":
                slope[j] = cX.slope_c(sp.k)
    return out, slope


def prep_fine(gk, step=1.0):
    """1 s decision clock for the simulator: books at t and t + 0.5 s, prints, state; signals are read from the
    5 s panel (itself fed by the 15 s distribution rows) at the latest row at or before each decision."""
    out = f"{CM}/prep1/{gk}.npz"
    src = f"{CM}/prep/{gk}.npz"
    if os.path.exists(out) or not os.path.exists(src):
        return gk, "cached" if os.path.exists(out) else "no 5 s panel"
    t0 = time.time()
    z = np.load(src, allow_pickle=True)
    meta = json.loads(str(z["meta"]))
    specs = [Spec(*s) for s in meta["specs"]]
    n = len(specs)
    g = load(gk)
    G = build_grid(g, meta["live_start_ns"], meta["live_end_ns"], step, 600.0)
    G2 = build_grid(g, meta["live_start_ns"] + LAT, meta["live_end_ns"] + LAT, step, 600.0)
    N = len(G.t)
    P8 = {k: np.full((N, n), 255, np.uint8) for k in ("bid", "ask", "bid2", "ask2")}
    Q = {k: np.zeros((N, n), np.float32) for k in ("bq", "aq", "bq2", "aq2")}
    for j, s in enumerate(specs):
        if s.ticker not in G.valid:
            continue
        det = g.determined.get(s.ticker, 2 ** 62)
        v = G.valid[s.ticker] & (G.t < det); v2 = G2.valid[s.ticker][:N] & (G2.t[:N] < det)
        for k, src_, vv, Gx in (("bid", "bid", v, G), ("ask", "ask", v, G), ("bid2", "bid", v2, G2), ("ask2", "ask", v2, G2)):
            x = getattr(Gx, src_)[s.ticker][:N]
            P8[k][:, j] = np.where(vv & np.isfinite(x), np.nan_to_num(x), 255).astype(np.uint8)
        for k, src_, vv, Gx in (("bq", "bq", v, G), ("aq", "aq", v, G), ("bq2", "bq", v2, G2), ("aq2", "aq", v2, G2)):
            Q[k][:, j] = np.where(vv, np.nan_to_num(getattr(Gx, src_)[s.ticker][:N]), 0)
    i5 = np.clip(np.searchsorted(z["t"], G.t, side="right") - 1, 0, len(z["t"]) - 1)
    si = np.searchsorted(g.state_t, G.t, side="right") - 1
    ss = lambda k: np.where(si >= 0, np.nan_to_num(g.state[k][np.clip(si, 0, None)]), 0.0)
    sh, sa = ss("score_home"), ss("score_away")
    shock = np.r_[False, (np.diff(sh) != 0) | (np.diff(sa) != 0)]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    np.savez_compressed(out + ".part.npz", t=G.t, step=step, **P8, **Q, tt=z["tt"], tj=z["tj"], ty=z["ty"], tn=z["tn"], tk=z["tk"], sh=sh, sa=sa, shock=shock,
                        i5=i5, tau=z["tau"][i5], result=z["result"], meta=str(z["meta"]))
    os.replace(out + ".part.npz", out)
    return gk, f"fine {time.time() - t0:.0f}s N={N}"


def prep(gk):
    if FINE:
        return prep_fine(gk)
    out = f"{CM}/prep/{gk}.npz"
    if os.path.exists(out):
        return gk, "cached"
    t0 = time.time()
    pz = np.load(f"{WORK}/panel/{gk}.npz", allow_pickle=True)
    meta = json.loads(str(pz["meta"]))
    specs = [Spec(*s) for s in meta["specs"]]
    n = len(specs)
    cs, reg, _, _ = universe()
    g = load(gk)
    tr = load_trades(gk, hours_for(reg[gk]))
    G = build_grid(g, meta["live_start_ns"], meta["live_end_ns"], STEP, 600.0)
    G2 = build_grid(g, meta["live_start_ns"] + LAT, meta["live_end_ns"] + LAT, STEP, 600.0)
    N = len(G.t)
    A = {k: np.full((N, n), np.nan, np.float32) for k in ("bid", "ask", "bq", "aq", "age", "bid2", "ask2", "bq2", "aq2")}
    for j, s in enumerate(specs):
        if s.ticker not in G.valid:
            continue
        det = g.determined.get(s.ticker, 2 ** 62)
        v = G.valid[s.ticker] & (G.t < det); v2 = G2.valid[s.ticker][:N] & (G2.t[:N] < det)
        for k, src, vv, Gx in (("bid", "bid", v, G), ("ask", "ask", v, G), ("bq", "bq", v, G), ("aq", "aq", v, G), ("age", "age_s", v, G),
                               ("bid2", "bid", v2, G2), ("ask2", "ask", v2, G2), ("bq2", "bq", v2, G2), ("aq2", "aq", v2, G2)):
            A[k][:, j] = np.where(vv, getattr(Gx, src)[s.ticker][:N], np.nan)
    # prints
    tt, tj, ty, tn, tk = [], [], [], [], []
    for j, s in enumerate(specs):
        x = tr.get(s.ticker)
        if x is None:
            continue
        tt.append(x.t); tj.append(np.full(len(x.t), j)); ty.append(x.y); tn.append(x.n); tk.append(x.taker_yes)
    if tt:
        tt, tj, ty, tn, tk = (np.concatenate(a) for a in (tt, tj, ty, tn, tk))
        o = np.lexsort((tt, tj)); tt, tj, ty, tn, tk = tt[o], tj[o], ty[o], tn[o], tk[o]
    else:
        tt = np.zeros(0, np.int64); tj = np.zeros(0, int); ty = tn = np.zeros(0); tk = np.zeros(0, bool)
    # state
    si = np.searchsorted(g.state_t, G.t, side="right") - 1
    ss = lambda k: np.where(si >= 0, np.nan_to_num(g.state[k][np.clip(si, 0, None)]), 0.0)
    sh, sa, per, clk = ss("score_home"), ss("score_away"), ss("period"), ss("clock_ms")
    shock = np.r_[False, (np.diff(sh) != 0) | (np.diff(sa) != 0)]
    # signals from the 15 s panel row at or before t_i
    pi = np.clip(np.searchsorted(pz["t"], G.t, side="right") - 1, 0, len(pz["t"]) - 1)
    P = len(pz["t"])
    sig = {k: np.full((P, 2), np.nan) for k in ("dflex", "scale", "rmse", "dmed")}
    slope = np.full((P, n), np.nan, np.float32)
    mm = {v: pz["m" + v] for v in "TMHA"}
    pb, pa = pz["bid"].astype(float), pz["ask"].astype(float)
    used = np.unique(pi)
    for i in used:
        o_, sl = flex_row(specs, pb[i], pa[i], mm["T"][i], mm["M"][i], mm["H"][i], mm["A"][i])
        for c, team in enumerate("HA"):
            sig["dflex"][i, c], sig["scale"][i, c], sig["rmse"][i, c], sig["dmed"][i, c] = o_[team]
        slope[i] = sl
    dnorm = np.c_[mm["H"][:, 0] - (mm["T"][:, 0] + mm["M"][:, 0]) / 2, mm["A"][:, 0] - (mm["T"][:, 0] - mm["M"][:, 0]) / 2]
    # controls: 60 s signed taker flow (contracts, + = taker bought YES) and abs mid change
    flow = np.zeros((N, n), np.float32)
    for j in range(n):
        a, b = np.searchsorted(tj, [j, j + 1])
        if b > a:
            cs_ = np.r_[0.0, np.cumsum(np.where(tk[a:b], tn[a:b], -tn[a:b]))]
            hi = np.searchsorted(tt[a:b], G.t, side="right"); lo = np.searchsorted(tt[a:b], G.t - 60 * NS, side="right")
            flow[:, j] = cs_[hi] - cs_[lo]
    mid = (A["bid"] + A["ask"]) / 2
    vol = np.full((N, n), np.nan, np.float32); vol[12:] = np.abs(mid[12:] - mid[:-12])
    res = np.array([1.0 if meta["results"].get(s.ticker) == "yes" else 0.0 if meta["results"].get(s.ticker) == "no" else np.nan for s in specs])
    os.makedirs(os.path.dirname(out), exist_ok=True)
    np.savez_compressed(out + ".part.npz", t=G.t, **A, tt=tt, tj=tj, ty=ty.astype(np.float32), tn=tn.astype(np.float32), tk=tk,
                        sh=sh, sa=sa, period=per, clock_ms=clk, tau=pz["tau"][pi], shock=shock, pi=pi,
                        dflex=sig["dflex"][pi], scale=sig["scale"][pi], rmse=sig["rmse"][pi], dmed=sig["dmed"][pi], dnorm=dnorm[pi],
                        slope=slope[pi], flow=flow, vol=vol, result=res, C=pz["C"][pi], meta=json.dumps(meta))
    os.replace(out + ".part.npz", out)
    return gk, f"{time.time() - t0:.0f}s N={N} prints={len(tt)} flex_valid={np.isfinite(sig['dflex'][used]).mean():.2f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--games", default="")
    ap.add_argument("--fine", action="store_true")
    a = ap.parse_args()
    keys = a.games.split(",") if a.games else sorted(f[:-4] for f in os.listdir(f"{WORK}/panel") if f.endswith(".npz"))
    os.makedirs(f"{CM}/prep", exist_ok=True)
    with ProcessPoolExecutor(a.workers) as ex:
        for i, (gk, msg) in enumerate(ex.map(prep, keys)):
            print(i + 1, gk, msg, flush=True)


if __name__ == "__main__":
    main()
