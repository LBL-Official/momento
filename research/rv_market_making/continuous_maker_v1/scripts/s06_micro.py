"""Microstructure evidence that needs no queue model, plus the simulator's fill-hazard maps.

1. REAL MAKER FILLS. Every public print is a fill of somebody's resting order. For each team-total print inside the
   quoting band the maker's result is measured directly: (mid after h seconds - trade price) for a maker who bought
   YES, the mirror for a maker who sold. No queue assumption is involved. Conditioned on the cross-market residual
   aligned with the MAKER's side, and on alternative divergence variables (Hypothesis F):
     x_flex / x_norm / x_med : -slope * delta (location, three estimators)
     x_var                   : -slope * (k - centre) * (1 - 1/scale)   (width / tail inconsistency, Hypothesis G)
     x_unc                   : x_flex shrunk by fit error and spread    x_flex / (1 + rmse_c + spread/2)
   This is what the best-placed real makers actually earned; it bounds what a new maker could earn at the touch.
2. SIMULATED PROBES (quote both sides all the time, no inventory limit): order-seconds, fills and fill-conditioned
   markouts by residual alignment, queue level, spread, score shock, moneyness, and whether the order was already
   resting before the residual formed.
3. CALIBRATION (Hypothesis G): mean (settlement - mid) by price bucket for each ladder; does the team-total width
   premium show up at settlement?
Output: out/micro.json
"""
import collections, glob, json, os, sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "joint_distribution_v1"))
from jd.common import split_of  # noqa: E402

CM = os.path.expanduser("~/MomentoArchive/rv_mm/cm1")
OUT = os.path.join(HERE, "..", "out")
NS = 1_000_000_000
RNG = np.random.default_rng(9)
HS = (15, 30, 60, 120, 300)
LATE = {f"KXNBAGAME-26NOV10{x}" for x in ("MILNYK", "BOSPHI", "LACPHX", "MIAUTA", "ORLSAC", "OKCPOR")}   # kept out of the simulator tables (133 games)


def cmean(v, w, g):
    """Weighted mean with a game-clustered bootstrap CI."""
    v, w, g = np.asarray(v, float), np.asarray(w, float), np.asarray(g)
    ok = np.isfinite(v) & np.isfinite(w)
    v, w, g = v[ok], w[ok], g[ok]
    if len(v) == 0:
        return None, None, None
    ug, inv = np.unique(g, return_inverse=True)
    s = np.bincount(inv, weights=v * w); c = np.bincount(inv, weights=w)
    if len(ug) < 3:
        return float(s.sum() / c.sum()), None, None
    idx = RNG.integers(0, len(ug), (2000, len(ug)))
    b = s[idx].sum(1) / np.maximum(c[idx].sum(1), 1e-12)
    return float(s.sum() / c.sum()), float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))


def prints_of(f, gi):
    z = np.load(f, allow_pickle=True)
    meta = json.loads(str(z["meta"]))
    specs = meta["specs"]
    t = z["t"]; N = len(t)
    bid, ask = z["bid"].astype(float), z["ask"].astype(float); mid = (bid + ask) / 2
    tt, tj, ty, tn, tk = z["tt"], z["tj"], z["ty"].astype(float), z["tn"].astype(float), z["tk"]
    rows = []
    for j, s in enumerate(specs):
        if s[5] != "TEAM_TOTAL":
            continue
        c = 0 if s[1] == "H" else 1
        a, b = np.searchsorted(tj, [j, j + 1])
        if b <= a:
            continue
        i = np.searchsorted(t, tt[a:b], side="right") - 1          # panel row at or before the print
        ok = (i >= 0) & (i < N - 1)
        i = i[ok]; y = ty[a:b][ok]; n = tn[a:b][ok]; k = tk[a:b][ok]
        m0 = mid[i, j]
        ok = np.isfinite(m0) & (m0 >= 20) & (m0 <= 80) & (z["tau"][i] > 2 / 48)
        i, y, n, k, m0 = i[ok], y[ok], n[ok], k[ok], m0[ok]
        if not len(i):
            continue
        sgn = np.where(k, -1.0, 1.0)                               # taker bought YES -> the maker SOLD YES (sgn -1)
        sl = z["slope"][i, j].astype(float)
        cen = z["C"][i, c]
        sc = z["scale"][i, c]
        xf = -sl * z["dflex"][i, c]; xn = -sl * z["dnorm"][i, c]; xm = -sl * z["dmed"][i, c]
        xv = -sl * (s[2] - cen) * (1 - 1 / sc)
        sp = ask[i, j] - bid[i, j]
        xu = xf / (1 + 100 * z["rmse"][i, c] + sp / 2)
        cols = [np.full(len(i), gi), n, sgn, (m0 - y) * sgn, sp, z["tau"][i], sgn * xf, sgn * xn, sgn * xm, sgn * xv, sgn * xu,
                sgn * (m0 - mid[np.maximum(i - 12, 0), j]), sgn * z["flow"][i, j], np.nan_to_num(z["age"][i, j]), np.nan_to_num(z["vol"][i, j]),
                (100 * z["result"][j] - y) * sgn, np.abs(m0 - 50)]
        for h in HS:
            m1 = mid[np.minimum(i + h // 5, N - 1), j]
            cols.append((m1 - y) * sgn)
        rows.append(np.c_[tuple(cols)])
    return np.vstack(rows) if rows else np.zeros((0, 17 + len(HS)))


def ols_cluster(X, y, g, w=None):
    w = np.ones(len(y)) if w is None else w
    Xw = X * w[:, None]
    XtX = Xw.T @ X
    beta = np.linalg.solve(XtX, Xw.T @ y)
    e = y - X @ beta
    ug, inv = np.unique(g, return_inverse=True)
    S = np.zeros((X.shape[1], len(ug)))
    np.add.at(S.T, inv, Xw * e[:, None])
    Vi = np.linalg.inv(XtX)
    V = Vi @ (S @ S.T) @ Vi * (len(ug) / (len(ug) - 1))
    return beta, np.sqrt(np.diag(V))


def main():
    files = sorted(glob.glob(f"{CM}/prep/*.npz")) + sorted(glob.glob(f"{CM}/forward/prep/*.npz"))
    seen = set(); files = [f for f in files if not (os.path.basename(f) in seen or seen.add(os.path.basename(f)))]
    games = [os.path.basename(f)[:-4] for f in files]
    P = np.vstack([prints_of(f, i) for i, f in enumerate(files)])
    C = dict(g=0, n=1, sgn=2, edge=3, sp=4, tau=5, xf=6, xn=7, xm=8, xv=9, xu=10, mom=11, flow=12, age=13, vol=14, settle=15, otm=16)
    for q, h in enumerate(HS):
        C[f"m{h}"] = 17 + q
    g = P[:, 0].astype(int); w = P[:, C["n"]]
    res = dict(games=len(games), team_total_prints_in_band=int(len(P)), contracts=float(w.sum()), contracts_per_game=float(w.sum() / len(games)),
               prints_per_game=float(len(P) / len(games)))
    # ---- 1. what real makers earned -----------------------------------------------------------------------------
    allm = {}
    for k in ["edge"] + [f"m{h}" for h in HS] + ["settle"]:
        allm[k] = cmean(P[:, C[k]], w, g)
    res["real_maker_fill_cents_per_contract"] = {k: dict(mean=round(v[0], 3), lo=round(v[1], 3), hi=round(v[2], 3)) for k, v in allm.items()}
    tab = {}
    for nm, lo, hi in (("strongly adverse (<= -3c)", -99, -3), ("adverse (-3..-1.5c)", -3, -1.5), ("neutral (|x| < 1.5c)", -1.5, 1.5), ("favourable (1.5..3c)", 1.5, 3),
                       ("strongly favourable (>= 3c)", 3, 99)):
        m = (P[:, C["xf"]] > lo) & (P[:, C["xf"]] <= hi) if lo > -99 else (P[:, C["xf"]] <= hi)
        if lo == -1.5:
            m = np.abs(P[:, C["xf"]]) < 1.5
        row = dict(prints=int(m.sum()), contracts=float(w[m].sum()), share_of_contracts=float(w[m].sum() / w.sum()), contracts_per_game=float(w[m].sum() / len(games)),
                   half_spread_c=float(np.average(P[m, C["sp"]], weights=w[m]) / 2))
        for k in ("edge", "m15", "m60", "m300", "settle"):
            v = cmean(P[m, C[k]], w[m], g[m])
            row[k] = dict(mean=round(v[0], 3), lo=None if v[1] is None else round(v[1], 3), hi=None if v[2] is None else round(v[2], 3))
        row["dollars_per_game_at_300s"] = float((P[m, C["m300"]] * w[m])[np.isfinite(P[m, C["m300"]])].sum() / 100 / len(games))
        tab[nm] = row
    res["real_maker_fills_by_residual_alignment"] = tab
    # a maker one tick inside the touch pays 1c more: the same flow at (markout - 1c), by spread and alignment
    imp = {}
    for nm, m in (("all", np.ones(len(P), bool)), ("spread >= 3c", P[:, C["sp"]] >= 3), ("spread >= 5c", P[:, C["sp"]] >= 5), ("spread >= 7c", P[:, C["sp"]] >= 7),
                  ("spread >= 5c, not adverse (x > -1.5c)", (P[:, C["sp"]] >= 5) & (P[:, C["xf"]] > -1.5)), ("spread >= 5c, favourable (x >= 1.5c)", (P[:, C["sp"]] >= 5) & (P[:, C["xf"]] >= 1.5)),
                  ("spread >= 3c, not adverse", (P[:, C["sp"]] >= 3) & (P[:, C["xf"]] > -1.5)), ("spread >= 3c, favourable", (P[:, C["sp"]] >= 3) & (P[:, C["xf"]] >= 1.5))):
        v60 = cmean(P[m, C["m60"]] - 1, w[m], g[m]); v300 = cmean(P[m, C["m300"]] - 1, w[m], g[m]); vs = cmean(P[m, C["settle"]] - 1, w[m], g[m])
        imp[nm] = dict(contracts_per_game=round(float(w[m].sum() / len(games))), m60_minus_1c=[round(x, 2) for x in v60], m300_minus_1c=[round(x, 2) for x in v300],
                       settle_minus_1c=[round(x, 2) for x in vs], dollars_per_game_if_1pct_of_flow=round(float(0.01 * w[m].sum() / len(games) * v300[0] / 100), 2))
    res["one_tick_inside_the_touch_on_real_flow"] = imp
    # which divergence variable explains fill-conditioned maker returns? (weighted by contracts, game-clustered)
    reg = {}
    for tgt in ("m60", "m300", "settle"):
        y = P[:, C[tgt]]
        fin = np.isfinite(y) & np.all(np.isfinite(P[:, [C[c_] for c_ in ("xf", "xn", "xm", "xv", "xu", "mom", "flow", "sp", "age", "vol", "tau")]]), axis=1)
        ctrl = np.c_[np.ones(fin.sum()), P[fin, C["mom"]], np.clip(P[fin, C["flow"]], -500, 500), P[fin, C["sp"]], np.minimum(P[fin, C["age"]], 120), P[fin, C["vol"]], P[fin, C["tau"]]]
        for v in ("xf", "xn", "xm", "xv", "xu"):
            X = np.c_[ctrl, P[fin, C[v]]]
            b, se = ols_cluster(X, y[fin], g[fin], w[fin])
            sd = np.sqrt(np.average((P[fin, C[v]] - np.average(P[fin, C[v]], weights=w[fin])) ** 2, weights=w[fin]))
            reg[f"{tgt}:{v}"] = dict(coef=round(float(b[-1]), 4), se=round(float(se[-1]), 4), t=round(float(b[-1] / se[-1]), 2), cents_per_sd=round(float(b[-1] * sd), 3))
        X = np.c_[ctrl, P[fin, C["xf"]], P[fin, C["xv"]]]
        b, se = ols_cluster(X, y[fin], g[fin], w[fin])
        reg[f"{tgt}:xf+xv"] = dict(xf=round(float(b[-2]), 4), xf_t=round(float(b[-2] / se[-2]), 2), xv=round(float(b[-1]), 4), xv_t=round(float(b[-1] / se[-1]), 2))
        b0, se0 = ols_cluster(ctrl, y[fin], g[fin], w[fin])
        reg[f"{tgt}:controls_only"] = dict(momentum=round(float(b0[1]), 4), mom_t=round(float(b0[1] / se0[1]), 2), flow=round(float(b0[2]), 5), flow_t=round(float(b0[2] / se0[2]), 2),
                                           spread=round(float(b0[3]), 4), spread_t=round(float(b0[3] / se0[3]), 2), age=round(float(b0[4]), 5), age_t=round(float(b0[4] / se0[4]), 2))
    res["fill_conditioned_regressions_maker_cents"] = reg
    # states: spread, time, moneyness
    states = {}
    for nm, v, cuts in (("spread_c", P[:, C["sp"]], [0, 2.5, 4.5, 6.5, 99]), ("share_of_game_left", P[:, C["tau"]], [0, 0.25, 0.5, 0.75, 1.01]),
                        ("abs(mid - 50)", P[:, C["otm"]], [0, 10, 20, 31]), ("quote_age_s", P[:, C["age"]], [0, 2, 10, 60, 1e9])):
        for a, b in zip(cuts[:-1], cuts[1:]):
            m = (v >= a) & (v < b)
            if m.sum() < 300:
                continue
            for lab, mm in (("all", m), ("favourable >= 1.5c", m & (P[:, C["xf"]] >= 1.5)), ("adverse <= -1.5c", m & (P[:, C["xf"]] <= -1.5))):
                if mm.sum() < 200:
                    continue
                v60 = cmean(P[mm, C["m60"]], w[mm], g[mm]); v300 = cmean(P[mm, C["m300"]], w[mm], g[mm])
                states[f"{nm} [{a:g},{b:g}) · {lab}"] = dict(contracts_per_game=round(float(w[mm].sum() / len(games)), 1), m60=[round(x, 2) if x is not None else None for x in v60],
                                                               m300=[round(x, 2) if x is not None else None for x in v300])
    res["real_maker_fills_by_state"] = states
    # ---- 2. simulated probes -------------------------------------------------------------------------------------
    probe = {}
    for pol in ("PROBE_JOIN", "PROBE_IMP", "PROBE_BACK1", "INV_SHOCK", "FULL", "ONE_SIDED"):
        for mode in ("CONS", "BASE", "SHARE"):
            sec = collections.defaultdict(float); fl = collections.defaultdict(lambda: np.zeros(9)); ng = 0
            for f in glob.glob(f"{CM}/bt_probe/*.jsonl"):
                if os.path.basename(f)[:-6] in LATE:
                    continue
                for line in open(f):
                    if f'"policy": "{pol}", "mode": "{mode}"' not in line:
                        continue
                    r = json.loads(line); ng += 1
                    for k, v in r["sec"].items():
                        sec[tuple(map(int, k.split("|")))] += v
                    for k, v in r["fl"].items():
                        fl[tuple(map(int, k.split("|")))] += np.array(v)
            if not ng:
                continue

            def agg(pred_s, pred_f):
                s = sum(v for k, v in sec.items() if pred_s(k)); a = sum((v for k, v in fl.items() if pred_f(k)), np.zeros(9))
                if s <= 0:
                    return None
                q = max(a[1], 1e-9)
                return dict(order_hours_per_game=round(s / 3600 / ng, 2), fills_per_order_hour=round(a[0] / (s / 3600), 3), contracts_per_order_hour=round(a[1] / (s / 3600), 3),
                            edge_c=round(100 * a[2] / q, 2), m15_c=round(100 * a[3] / q, 2), m60_c=round(100 * a[5] / q, 2), m300_c=round(100 * a[7] / q, 2),
                            net60_c=round(100 * (a[2] + a[5]) / q, 2), net300_c=round(100 * (a[2] + a[7]) / q, 2),
                            ev_cents_per_order_hour_300s=round(100 * (a[2] + a[7]) / (s / 3600), 2), contracts_per_game=round(a[1] / ng, 1),
                            settle_c=round(100 * a[8] / q, 2), ev_cents_per_order_hour_settle=round(100 * a[8] / (s / 3600), 2), dollars_per_game_settle=round(a[8] / ng, 2))
            d = dict(all=agg(lambda k: True, lambda k: True))
            for xb, nm in ((-2, "strongly adverse"), (-1, "adverse"), (0, "neutral"), (1, "favourable"), (2, "strongly favourable")):
                d[f"residual {nm}"] = agg(lambda k, xb=xb: k[0] == xb, lambda k, xb=xb: k[0] == xb)
            d["favourable, order already resting before the residual formed"] = agg(lambda k: k[0] >= 1, lambda k: k[0] >= 1 and k[5] == 1)
            d["favourable, order placed after the residual formed"] = agg(lambda k: k[0] >= 1, lambda k: k[0] >= 1 and k[5] == 0)
            for sb, nm in ((0, "spread <= 2c"), (1, "spread 3-4c"), (2, "spread 5-6c"), (3, "spread >= 7c")):
                d[nm] = agg(lambda k, sb=sb: k[2] == sb, lambda k, sb=sb: k[2] == sb)
            d["within 10 s of a score change"] = agg(lambda k: k[3] == 1, lambda k: k[3] == 1)
            d["no recent score change"] = agg(lambda k: k[3] == 0, lambda k: k[3] == 0)
            d["at the money (35-65c)"] = agg(lambda k: k[4] == 0, lambda k: k[4] == 0)
            d["wings (20-35c, 65-80c)"] = agg(lambda k: k[4] == 1, lambda k: k[4] == 1)
            d["favourable, quiet, at the money"] = agg(lambda k: k[0] >= 1 and k[3] == 0 and k[4] == 0, lambda k: k[0] >= 1 and k[3] == 0 and k[4] == 0)
            probe[f"{pol}:{mode}"] = dict(games=ng, **d)
    res["simulated_probe_hazard_and_markout"] = probe
    # cash attribution: profit locked in completed YES+NO round trips vs settlement of what was never matched
    rows_ = collections.defaultdict(list)
    for f in glob.glob(f"{CM}/bt_probe/*.jsonl"):
        gi_ = os.path.basename(f)
        if gi_[:-6] in LATE:
            continue
        for line in open(f):
            r = json.loads(line)
            if r["pnl"] is not None and "locked_pairs_pnl" in r:
                rows_[(r["policy"], r["mode"])].append((gi_, r["pnl"], r["locked_pairs_pnl"], r["open_inventory_pnl"], r["hedge_pnl"], r["round_trip_pairs"], r["settle_open_contracts"], r["qty"]))
    ca = {}
    for (pol, mode), v in sorted(rows_.items()):
        a = np.array([x[1:] for x in v], float); gg = np.arange(len(v))
        one = np.ones(len(v))
        c3 = lambda k: [round(x, 2) for x in cmean(a[:, k], one, gg)]
        ca[f"{pol}:{mode}"] = dict(games=len(v), net=c3(0), locked_round_trips=c3(1), unmatched_inventory_at_settlement=c3(2), hedges=c3(3),
                                   pairs_per_game=round(float(a[:, 4].mean()), 1), cents_per_pair=round(float(100 * a[:, 1].sum() / max(a[:, 4].sum(), 1e-9)), 2),
                                   open_contracts_per_game=round(float(a[:, 5].mean()), 1), cents_per_open_contract=round(float(100 * a[:, 2].sum() / max(a[:, 5].sum(), 1e-9)), 2),
                                   contracts_per_game=round(float(a[:, 6].mean())))
    res["cash_attribution"] = ca
    # ---- 3. calibration by ladder and price ------------------------------------------------------------------------
    cal = collections.defaultdict(list)
    for gi, f in enumerate(files):
        z = np.load(f, allow_pickle=True)
        meta = json.loads(str(z["meta"]))
        mid = (z["bid"].astype(float) + z["ask"].astype(float)) / 2
        idx = np.arange(0, len(z["t"]), 12)
        idx = idx[z["tau"][idx] > 2 / 48]
        for j, s in enumerate(meta["specs"]):
            r = z["result"][j]
            if not r == r or s[5] == "WINNER":
                continue
            m = mid[idx, j]; ok = np.isfinite(m) & (m >= 3) & (m <= 97)
            fam = "TEAM_TOTAL" if s[5] == "TEAM_TOTAL" else s[5]
            if ok.any():
                # survival terms: price of 'variable above the strike' and whether it happened
                p = m[ok] if s[3] > 0 else 100 - m[ok]; o = 100 * r if s[3] > 0 else 100 - 100 * r
                cal[fam].append(np.c_[np.full(ok.sum(), gi), p, np.full(ok.sum(), o)])
    ct = {}
    for fam, v in cal.items():
        a = np.vstack(v)
        for lo, hi in ((3, 15), (15, 35), (35, 65), (65, 85), (85, 97)):
            m = (a[:, 1] >= lo) & (a[:, 1] < hi)
            mu, l, h = cmean(a[m, 2] - a[m, 1], np.ones(m.sum()), a[m, 0])
            ct[f"{fam}: P(over) priced {lo}-{hi}c"] = dict(n=int(m.sum()), outcome_minus_price_c=round(mu, 2), lo=round(l, 2), hi=round(h, 2))
    res["calibration_outcome_minus_price_by_ladder"] = ct
    json.dump(res, open(f"{OUT}/micro.json", "w"), indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "simulated_probe_hazard_and_markout"}, indent=1))


if __name__ == "__main__":
    main()
