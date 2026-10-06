"""FIRST78->67 V2 EV waterfall on the SAME ex-ante candidate cohort (751 candidates, CONTRACT_WISE_FIRST),
one assumption changed at a time. PROXY_NOT_EXACT (1-minute bars). Sections 26-29 of the mission."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "research/first78_67_portfolio_v1/src"))
sys.path.insert(0, str(REPO / "research/first78_67_bt"))
from first78 import extract as X  # noqa: E402
import midpoint_vs_bidclose as M  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"
MAKER, TAKER = 0.0175, 0.07
RNG = np.random.default_rng(67)
E_PX, S_PX = 78.0, 67.0


def fee(p, rate):
    p = p / 100.0
    return rate * p * (1 - p) * 100.0


def boot(x, n=4000):
    x = np.asarray([v for v in x if v is not None and not np.isnan(v)], float)
    if len(x) < 2:
        return [None, None]
    m = np.array([RNG.choice(x, len(x)).mean() for _ in range(n)])
    return [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]


def lane_alive(sport, lane, bucket):
    """Is the entry window still open at a bar of state `bucket`? (V1: NBA until the end of Q3;
    NCAAB H1_2 signals through the H2 first ten; H2_1 signals inside H2_1)."""
    if sport == "NBA":
        return bucket in ("Q2", "Q3") if lane == "Q2" else bucket == "Q3"
    return bucket in ("H1_2", "H2_1") if lane == "H1_2" else bucket == "H2_1"


def qbars(path):
    b = M.bars(path)
    return b[(b.ac - b.bc <= 10) & (b.bc > 0)].reset_index(drop=True)


def row_at(B, ts):
    i = B.index[B.ts <= ts]
    return B.iloc[int(i[-1])] if len(i) else None


def sim(rec, A, Bk, payout, with_rules, favorable=False):
    sport, lane, event = rec["sport"], rec["lane"], rec["event_id"]
    ia = A.index[A.ts == rec["signal_ts"]]
    if len(ia) == 0:
        return dict(status="NO_SIGNAL_BAR")
    i0 = int(ia[0])
    kf = None
    why = "EXPIRED_END"
    for k in range(i0 + 1, len(A)):
        prev, bar = A.iloc[k - 1], A.iloc[k]
        if with_rules:
            try:
                bucket = X.align(sport, event, int(bar.ts)).get("bucket")
            except Exception:  # noqa: BLE001
                bucket = None
            if not lane_alive(sport, lane, bucket):
                why = "WINDOW_END"
                break
            if (prev.bc + prev.ac) / 2 >= 85:
                why = "MID_GE_85"
                break
        if prev.ac <= E_PX:
            continue  # a post-only 78 bid would cross/lock: nothing legal this minute
        hit = bar.al <= E_PX or (favorable and bar.bl < E_PX)
        if hit:
            kf = k
            why = "FILLED"
            break
    if kf is None:
        return dict(status=why)
    fa = fee(E_PX, MAKER)
    later = A.iloc[kf + 1:]
    trig = later[later.bc <= S_PX]
    hold = payout - E_PX - fa
    d = dict(status="FILLED", fill_ts=int(A.ts.iloc[kf]), fill_delay_s=int(A.ts.iloc[kf] - rec["signal_ts"]), hold=hold, hold_gross=payout - E_PX,
             won=payout > 0, fa=fa)
    if trig.empty:
        d.update(stopped=False, s0=hold, s0g=payout - E_PX, s1=hold, s1g=payout - E_PX, s2=hold, s2g=payout - E_PX, s3=hold, kind="HOLD",
                 f0=fa, f1=fa, f2=fa, stop_close=None)
        return d
    kj = int(trig.index[0])
    sc = float(A.bc.iloc[kj])
    d["stopped"] = True
    d["stop_close"] = sc
    # S0 assumed (baseline): exit at exactly 67, maker fee on the exit leg
    d["s0g"] = S_PX - E_PX
    d["f0"] = fa + fee(S_PX, MAKER)
    d["s0"] = d["s0g"] - d["f0"]
    # S1 direct sale at the stop bar's bid close (gap aware), taker fee
    d["s1g"] = sc - E_PX
    d["f1"] = fa + fee(sc, TAKER)
    d["s1"] = d["s1g"] - d["f1"]
    # S3 ideal complementary hedge at exactly B33 (maker both legs)
    d["s3"] = 100 - E_PX - 33 - fa - fee(33, MAKER)
    # S2 policy: maker B hedge with the economic comparison and a direct-exit fallback (bar proxy)
    res = None
    for q in range(kj, len(A)):
        ts_q = int(A.ts.iloc[q])
        a_bc = float(A.bc.iloc[q])
        r = row_at(Bk, ts_q)
        if r is None:
            continue
        if r.bc >= 75:
            res = ("DIRECT_B75", a_bc - E_PX, fa + fee(a_bc, TAKER))
            break
        pB = float(np.clip(max(r.bc, 33), 33, 74))
        pair_net = 100 - E_PX - pB - fa - fee(pB, MAKER)
        direct_net = a_bc - E_PX - fa - fee(a_bc, TAKER)
        if direct_net > pair_net:
            res = ("DIRECT_BETTER", a_bc - E_PX, fa + fee(a_bc, TAKER))
            break
        nxt = Bk[Bk.ts > ts_q]
        if len(nxt) and nxt.iloc[0].al <= pB:
            res = ("PAIRED", 100 - E_PX - pB, fa + fee(pB, MAKER))
            d["pB"] = pB
            d["trig_B_bc"] = float(r.bc)
            break
    if res is None:
        res = ("UNPAIRED_HOLD", payout - E_PX, fa)
    d["kind"], d["s2g"], d["f2"] = res
    d["s2"] = d["s2g"] - d["f2"]
    return d


def main():
    cands = pd.read_csv(OUT / "candidates_all_matched_games.csv")
    locked = pd.read_csv(OUT / "candidates_locked936.csv")
    ctx = {s: M.sport_ctx(s) for s in ("NBA", "NCAAB")}
    mk_all = {}
    for s, (games, xw, pid, load, research, mk, cf) in ctx.items():
        mk_all[s] = mk
    nba_m = X._markets_by_event(X.NBA_ROOT / "markets" / "markets.parquet")
    ncaab_m = X._markets_by_event(X.NCAAB_ROOT / "markets" / "markets.parquet")
    rows = []
    for rec in cands.to_dict("records"):
        s = rec["sport"]
        cf = ctx[s][6]
        mk = mk_all[s]
        ms = (nba_m if s == "NBA" else ncaab_m)[rec["event_id"]]
        tick = [m["ticker"] for m in ms]
        a = rec["contract"]
        o = [t for t in tick if t != a]
        if a not in cf or not o or o[0] not in cf:
            continue
        A, Bk = qbars(cf[a]), qbars(cf[o[0]])
        payout = float(mk.loc[a, "settlement_value_e4"]) / 100.0
        row = dict(rec)
        row["payout"] = payout
        row["won"] = payout > 0
        # assumed baseline (entry 78 at the signal, stop 67 close)
        ia = A.index[A.ts == rec["signal_ts"]]
        if len(ia):
            later = A.iloc[int(ia[0]) + 1:]
            trig = later[later.bc <= S_PX]
            fa = fee(E_PX, MAKER)
            row["base_net"] = (S_PX - E_PX - fa - fee(S_PX, MAKER)) if len(trig) else payout - E_PX - fa
            row["base_stopped"] = bool(len(trig))
            row["base_stop_close"] = float(trig.bc.iloc[0]) if len(trig) else None
            # CURRENT FIRST78 LIVE V1 proxy (entry 78 assumed, hedge at opponent mid >= 36, ceiling 50, direct exit)
            v1 = M.outcome(s, A, Bk, rec["signal_ts"], payout)  # quality bars only (spread<=10), as in the midpoint study
            row["v1_net"], row["v1_kind"] = v1["net"], v1["kind"]
        for tag, rules, fav in (("norules", False, False), ("rules", True, False), ("rules_fav", True, True)):
            r = sim(rec, A, Bk, payout, rules, fav)
            for k, v in r.items():
                row[f"{tag}_{k}"] = v
        rows.append(row)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "waterfall_trades.csv", index=False)
    print(len(df), "candidates simulated")

    def m(x):
        x = pd.Series(x).dropna()
        return float(x.mean()) if len(x) else None

    res = {"label": "PROXY_NOT_EXACT"}
    lock_ids = set(locked.event_id)
    inl = df[df.event_id.isin(lock_ids)]
    res["BASE_historical_locked936_assumed_78_67"] = dict(N=int(len(inl)), net=m(inl.base_net), ci=boot(inl.base_net))
    res["ex_ante_all_assumed_78_67"] = dict(N=int(len(df)), net=m(df.base_net), ci=boot(df.base_net), win_stop_split=df.base_stopped.value_counts().to_dict())
    # stop gap realism on the assumed set: exit at the actual stop close
    st = df[df.base_stopped == True]
    gap = 67 - st.base_stop_close
    res["stop_gap"] = dict(stops=int(len(st)), mean_gap_c=m(gap), p90=float(np.percentile(gap, 90)), p99=float(np.percentile(gap, 99)),
                           pct_with_gap_gt_0=float((gap > 0).mean()), pct_gap_ge_3=float((gap >= 3).mean()))
    for tag in ("norules", "rules", "rules_fav"):
        f = df[df[f"{tag}_status"] == "FILLED"]
        res[f"fill_{tag}"] = dict(N_signals=int(len(df)), N_filled=int(len(f)), P_fill=float(len(f) / len(df)),
                                  unfilled=df[f"{tag}_status"].value_counts().to_dict(),
                                  win_rate_signals=float(df.won.mean()), win_rate_filled=m(f.won),
                                  hold_net=m(f[f"{tag}_hold"]), assumed_stop_net_s0=m(f[f"{tag}_s0"]), direct_close_s1=m(f[f"{tag}_s1"]),
                                  policy_s2=m(f[f"{tag}_s2"]), ideal_B33_s3=m(f[f"{tag}_s3"]), stop_rate=m(f[f"{tag}_stopped"]),
                                  s2_ci=boot(f[f"{tag}_s2"]), s1_ci=boot(f[f"{tag}_s1"]), s0_ci=boot(f[f"{tag}_s0"]),
                                  s2_per_signal=float(f[f"{tag}_s2"].sum() / len(df)), s0_per_signal=float(f[f"{tag}_s0"].sum() / len(df)),
                                  stop_kinds=f[f"{tag}_kind"].value_counts().to_dict(),
                                  mean_fill_delay_s=m(f[f"{tag}_fill_delay_s"]))
    # waterfall per filled trade (rules = the V1 expiry/window rules)
    fr = df[df.rules_status == "FILLED"]
    fn = df[df.norules_status == "FILLED"]
    base = m(inl.base_net)
    pop = m(df.base_net) - base
    # entry selection (maker fill at <=78, no expiry): per filled trade, assumed stop 67 (S0 ex post fill)
    sel = m(fn.norules_s0) - m(df.base_net)
    win = m(fr.rules_s0) - m(fn.norules_s0)
    # hedge policy at ideal execution (B33 maker both legs) vs assumed (67 maker exit): identical by symmetry
    pol = m(fr.rules_s3) - m(fr.rules_s0)
    # execution: policy S2 gross vs ideal gross; fees separate
    ex_gross = m(fr.rules_s2g) - m(fr.rules_s0g)
    fee_eff = -(m(fr.rules_f2) - m(fr.rules_f0))
    final = m(fr.rules_s2)
    res["waterfall_per_filled_trade_cents"] = dict(
        HISTORICAL_BASE_EV=base, POPULATION_EFFECT=pop, ENTRY_SELECTION_EFFECT=sel, ENTRY_PRICE_EFFECT=0.0, WINDOW_EFFECT=win,
        HEDGE_POLICY_EFFECT=pol, HEDGE_EXECUTION_EFFECT=ex_gross, FEE_EFFECT=fee_eff, FINAL_LIVE_PROXY_EV=final,
        reconciles=bool(abs(base + pop + sel + win + pol + ex_gross + fee_eff - final) < 1e-6),
        notes=dict(ENTRY_PRICE="fills are valued at the 78c limit (price improvement is not credited), so 0 by construction",
                   HEDGE_POLICY="ideal B33 maker pair has the same -11 gross and, by symmetry, the same fees as a 67 exit",
                   HEDGE_EXECUTION="S2: maker B hedge with economic comparison and direct-exit fallback vs the assumed exit at exactly 67 (gross terms)",
                   FEE="difference in total fees between S2 and the assumed S0 (taker fee on direct exits, maker on pairs)"))
    # CURRENT V1 vs V2 on the identical ex-ante candidates
    res["CURRENT_V1_vs_V2_identical_candidates"] = dict(
        N=int(len(df)), CURRENT_FIRST78_V1_PROXY_EV_assumed_fill=m(df.v1_net), v1_ci=boot(df.v1_net), v1_kinds=df.v1_kind.value_counts().to_dict(),
        V2_per_filled_trade=final, V2_per_signal=float(fr.rules_s2.sum() / len(df)),
        V1_on_the_V2_filled_subset=m(fr.v1_net),
        note="V1 proxy assumes the 78c fill (as the repository's midpoint study does); V2 is shown with a maker-fill model. V1 on the V2 filled subset removes the fill-selection difference.")
    lanes = {}
    for (s, l), g in df.groupby(["sport", "lane"]):
        f = g[g.rules_status == "FILLED"]
        lanes[f"{s}/{l}"] = dict(N=int(len(g)), base_assumed=m(g.base_net), filled=int(len(f)), s0=m(f.rules_s0), s1=m(f.rules_s1), s2=m(f.rules_s2), s3=m(f.rules_s3), hold=m(f.rules_hold), v1=m(g.v1_net))
    res["by_lane"] = lanes
    json.dump(res, open(OUT / "waterfall.json", "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
