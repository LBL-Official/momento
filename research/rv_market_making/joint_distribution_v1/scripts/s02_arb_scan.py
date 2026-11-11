"""Exact binary-payoff arbitrage scan over every usable NBA game (research only).

Per game, from 30 min before the scheduled tip to the final:
  * 10 s grid : unit LP at all-taker prices incl. fees (v* < 1 <=> exact arbitrage). Any hit is re-priced after a
                0.5 s placement latency, sized at displayed top-of-book size, classified, and re-checked without
                the score-review buffer.
  * 300 s grid: sub/super-replication bounds [L, U] of the at-the-money strike of each ladder (T, M, H, A)
                from the OTHER contracts at taker prices, (a) all other contracts, (b) other variables only.
                L > bid means a resting bid inside the spread up to L would lock a profit when filled
                ('maker-completable'); L > ask (incl. fee) is a pure taker arbitrage.
  * 300 s grid: unit LP at all-maker join prices (the locked edge IF every leg filled passively).
Feasible states: H >= home score - BUF, A >= away score - BUF, H != A (BUF = 3: a reviewed basket can be taken off
the board; logical feasibility, not plausibility).
Usage: s02_arb_scan.py [--workers 8] [--games k1,k2] [--split all]
"""
import argparse, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.optimize import linprog

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from jd.arb import _dedupe_rows, classify, describe, maker_costs, size_lp, taker_costs, unit_lp  # noqa: E402
from jd.common import NS, WORK, build_grid, have_data, load, universe  # noqa: E402
from jd.payoff import Lattice, contract_specs  # noqa: E402

BUF = 3
MAX_AGE_S = 600.0


def quotes_at(G, specs, i, det):
    n = len(specs)
    bid = np.full(n, np.nan); ask = np.full(n, np.nan); bq = np.zeros(n); aq = np.zeros(n); age = np.full(n, np.nan)
    for j, s in enumerate(specs):
        if s.ticker in G.valid and G.valid[s.ticker][i] and G.t[i] < det.get(s.ticker, 2 ** 62):
            bid[j] = G.bid[s.ticker][i]; ask[j] = G.ask[s.ticker][i]
            bq[j] = np.nan_to_num(G.bq[s.ticker][i]); aq[j] = np.nan_to_num(G.aq[s.ticker][i]); age[j] = G.age_s[s.ticker][i]
    return bid, ask, bq, aq, age


def bound_lp(Pf, pj, cy, cn):
    """max z - c.(x,y) s.t. pj + P x + (1-P) y >= z : the guaranteed value of holding one unit of payoff pj plus the
    best static hedge bought at (cy, cn). pj is a 0/1 vector over the feasible atoms. Exact, by row generation."""
    iy = np.flatnonzero(np.isfinite(cy)); in_ = np.flatnonzero(np.isfinite(cn))
    Amat = _dedupe_rows(np.hstack([Pf[:, iy], 1 - Pf[:, in_], pj[:, None].astype(np.int8)])).astype(float)
    A, p = Amat[:, :-1], Amat[:, -1]
    m, k = A.shape
    c = np.r_[cy[iy], cn[in_], -1.0]
    rows = np.zeros(m, bool); rows[np.linspace(0, m - 1, min(m, 80)).astype(int)] = True
    bounds = [(0, 50.0)] * k + [(None, None)]
    for _ in range(80):
        r = linprog(c, A_ub=np.hstack([-A[rows], np.ones((rows.sum(), 1))]), b_ub=p[rows], bounds=bounds, method="highs")
        if r.status != 0:
            return np.nan
        slack = p + A @ r.x[:-1] - r.x[-1]
        bad = np.flatnonzero(slack < -1e-9)
        if len(bad) == 0:
            return float(-r.fun)
        rows[bad[np.argsort(slack[bad])[:40]]] = True
    r = linprog(c, A_ub=np.hstack([-A, np.ones((m, 1))]), b_ub=p, bounds=bounds, method="highs")
    return float(-r.fun) if r.status == 0 else np.nan


def scan_game(gk):
    out_path = f"{WORK}/arb/{gk}.json"
    if os.path.exists(out_path):
        return gk, "cached"
    t0 = time.time()
    g = load(gk)
    if g.live_start_ns is None or g.live_end_ns is None or not g.quotes or not len(g.state_t):
        json.dump(dict(game=gk, skipped="no live window / state"), open(out_path, "w"))
        return gk, "skipped"
    specs = contract_specs(g.contracts)
    L = Lattice(specs)
    a, b = g.live_start_ns - 1800 * NS, g.live_end_ns
    G = build_grid(g, a, b, 10.0, MAX_AGE_S)
    Glat = build_grid(g, a + NS // 2, b + NS // 2, 10.0, MAX_AGE_S)   # the same grid 0.5 s later (latency check)
    si = np.searchsorted(g.state_t, G.t, side="right") - 1
    sc = lambda k, i: int(np.nan_to_num(g.state[k][si[i]])) if si[i] >= 0 else 0
    dsh = np.diff(np.nan_to_num(g.state["score_home"])); dsa = np.diff(np.nan_to_num(g.state["score_away"]))
    res = dict(game=gk, n_specs=len(specs), n_atoms=int(L.P.shape[0]), grid_s=10, n_grid=int(len(G.t)),
               score_decreases=int((dsh < 0).sum() + (dsa < 0).sum()),
               max_score_decrease=int(max(0, -min(dsh.min(initial=0), dsa.min(initial=0)))),
               unit=[], hits=[], bounds=[], maker=[])
    feas_key = None; Pf = None; seed = None; seed_key = None
    for i in range(len(G.t)):
        sh, sa = sc("score_home", i), sc("score_away", i)
        key = (max(0, sh - BUF), max(0, sa - BUF))
        if key != feas_key:
            feas_key = key; f = L.feasible(*key); Pf = L.P[f]
        bid, ask, bq, aq, age = quotes_at(G, specs, i, g.determined)
        nvalid = int(np.isfinite(bid).sum())
        if nvalid < 4:
            res["unit"].append([int(G.t[i]), None, nvalid]); continue
        live = G.t[i] >= g.live_start_ns
        cy, cn = taker_costs(specs, bid, ask)
        sk = (feas_key, tuple(np.isfinite(cy)), tuple(np.isfinite(cn)))
        v, x, y, tight = unit_lp(Pf, cy, cn, seed if sk == seed_key else None, return_rows=True)
        seed, seed_key = tight, sk
        res["unit"].append([int(G.t[i]), None if not np.isfinite(v) else round(v, 5), nvalid])
        if np.isfinite(v) and v < 1 - 1e-7:
            # latency: same basket priced at the books 0.5 s later
            b2, a2, bq2, aq2, _ = quotes_at(Glat, specs, i, g.determined)
            cy2, cn2 = taker_costs(specs, b2, a2)
            used = (x > 1e-9) | (y > 1e-9)
            c_lat = float(np.nansum(np.where(x > 1e-9, cy2 * x, 0)) + np.nansum(np.where(y > 1e-9, cn2 * y, 0)))
            lat_ok = bool(np.all(np.isfinite(np.where(x > 1e-9, cy2, 0))) and np.all(np.isfinite(np.where(y > 1e-9, cn2, 0))))
            prof, xs, ys, z = size_lp(Pf, cy, cn, aq, bq)
            cyr, cnr = taker_costs(specs, bid, ask, round_cent=True)
            vr, _, _ = unit_lp(Pf, cyr, cnr)
            v0, _, _ = unit_lp(L.P[L.feasible(sh, sa)], cy, cn)
            res["hits"].append(dict(t=int(G.t[i]), live=bool(live), sh=sh, sa=sa, v=round(v, 5), v_no_buffer=round(v0, 5),
                                    v_fee_ceil_cent=None if not np.isfinite(vr) else round(vr, 5),
                                    cost_after_latency=round(c_lat, 5) if lat_ok else None,
                                    cls=classify(specs, x, y), legs=describe(specs, x, y),
                                    max_leg_age_s=float(np.nanmax(age[used])),
                                    size_profit=round(prof, 4), size_legs=describe(specs, xs, ys) if xs is not None else []))
        if i % 30 == 0:   # 300 s: all-maker join prices
            my, mn = maker_costs(specs, bid, ask)
            vm, xm, ym = unit_lp(Pf, my, mn)
            if np.isfinite(vm):
                res["maker"].append([int(G.t[i]), round(vm, 5), classify(specs, xm, ym), len(describe(specs, xm, ym))])
        if i % 30 == 0 and live:   # 300 s: replication bounds of the at-the-money strike
            mid = (bid + ask) / 2
            for var in "TMHA":
                idx = [j for j, s in enumerate(specs) if s.var == var and s.family != "WINNER" and np.isfinite(mid[j])]
                idx = sorted(idx, key=lambda j: abs(mid[j] - 50))[:1]
                for j in idx:
                    if not (5 <= mid[j] <= 95):
                        continue
                    row = dict(t=int(G.t[i]), ticker=specs[j].ticker, var=var, bid=float(bid[j]), ask=float(ask[j]))
                    for tag, mask in (("all", np.arange(len(specs)) != j), ("cross", np.array([s.var != var for s in specs]))):
                        cy_, cn_ = np.where(mask, cy, np.nan), np.where(mask, cn, np.nan)
                        if np.isfinite(cy_).sum() + np.isfinite(cn_).sum() == 0:
                            continue
                        pj = Pf[:, j].astype(float)
                        row["L_" + tag] = round(100 * bound_lp(Pf, pj, cy_, cn_), 3)          # sub-replication (YES)
                        row["U_" + tag] = round(100 * (1 - bound_lp(Pf, 1 - pj, cy_, cn_)), 3)  # super-replication
                    res["bounds"].append(row)
    res["seconds"] = round(time.time() - t0, 1)
    json.dump(res, open(out_path + ".part", "w"))
    os.replace(out_path + ".part", out_path)
    return gk, f"{res['seconds']}s hits={len(res['hits'])}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--games", default="")
    a = ap.parse_args()
    os.makedirs(f"{WORK}/arb", exist_ok=True)
    cs, reg, keys, sp = universe()
    keys = a.games.split(",") if a.games else [k for k in keys if have_data(k, reg)]
    print("games", len(keys), flush=True)
    with ProcessPoolExecutor(a.workers) as ex:
        for n, (gk, msg) in enumerate(ex.map(scan_game, keys)):
            print(n + 1, gk, msg, flush=True)


if __name__ == "__main__":
    main()
