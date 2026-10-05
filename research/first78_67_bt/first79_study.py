"""FIRST79_LIVE_V2 historical studies on 1-minute top-of-book candles. EVERYTHING HERE IS PROXY_NOT_EXACT:
the warehouse has no tick or book data, so a real-time midpoint, queue position and the exact order of
events inside a minute cannot be reconstructed. Fills are modelled as a LOWER BOUND (a resting bid at P
fills in a minute only if the ask LOW of that minute reached P, i.e. the market definitely crossed it);
the opponent/stop paths use bar closes after the fill bar. Nothing here is a backtest of the live engine.

Cohorts (same global-first-signal semantics as the fleet; pregame never counts; outside-window consumes):
  F78_OLD_EXEC  : signal mid>=78 (CLOSE bound), ENTRY 78 assumed filled, old B36/15s/60s economics (the
                  frozen midpoint study, read from midpoint_study/midpoint_vs_bidclose.csv)
  F79_OLD_EXEC  : signal mid>=79 (CLOSE bound) evaluated with the SAME old execution proxy (entry 79
                  assumed filled) so the SIGNAL change is isolated from the execution change
  F79_V2        : signal mid>=79 and the FIRST79_LIVE_V2 execution proxy: join-bid maker entry clamped to
                  77-83 with lower-bound fills, signal dead when ask>86 or the final execution window
                  ends (Q2/H1 signals carry to end of Q3 / end of H2 first ten), stop buckets from the
                  ACTUAL fill price (<=78 -> B bid>=34, else >=32), stop hedge joins the B bid (lower-bound
                  fill, followed bar by bar), B bid>=75 before pairing -> A exit at the A bid.
"""
import collections
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import midpoint_vs_bidclose as M  # noqa: E402
import backtest as B  # noqa: E402

OUT = os.path.join(HERE, "first79_study")
os.makedirs(OUT, exist_ok=True)
MAKER, TAKER = 0.0175, 0.07
THR = 79.0
# Sensitivity modes (see first79_stop_economics.py): the 1-minute bars cannot order events inside a minute.
MODES = {
    "conservative": dict(fill="strict", trig="bh", pB="bh", b75="bh", sell="bl"),
    "base": dict(fill="base", trig="bc", pB="bc", b75="bc", sell="bc"),
    "favorable": dict(fill="level", trig="bl", pB="bl", b75="bl", sell="bc"),
}
P = dict(MODES["base"])


def set_mode(name):
    P.clear()
    P.update(MODES[name])


def fee(p, c, rate):
    p = p / 100.0
    return rate * p * (1 - p) * 100.0 * c


def lane_of(sport, period, rem):
    """Signal lane or None (outside every window: the game is consumed)."""
    w = M.window(sport, period, rem)
    return w


def in_final_window(sport, lane, period, rem):
    """True while an alive signal of `lane` may still work its entry."""
    if sport == "NBA":
        return (period == 2 and rem > 0) or (period == 3 and rem > 0) if lane == "Q2" else (period == 3 and rem > 0)
    # NCAAB: H1 second-ten signal carries through the H2 first ten; H2 signal stays in its window
    if lane == "H1_2":
        return (period == 1 and rem > 0) or (period == 2 and rem >= 600)
    return period == 2 and rem >= 600


def entry_proxy(sport, lane, A, Bk, i, pbp, end_ts):
    """Return list of fill dicts (at most one) and the path context for the V2 entry proxy."""
    n = len(A)
    for k in range(i, n - 1):
        row = A.iloc[k]
        st = B.state_at(pbp, int(A.ts.iloc[k + 1]))
        if st is None:
            return None, "NO_STATE"
        r, lag = st
        if lag > 600:
            return None, "STATE_STALE"
        period, rem = int(r.period), float(r.rem)
        if not in_final_window(sport, lane, period, rem):
            return None, "WINDOW_END"
        if row.ac > 86:
            return None, "ASK_GT_86"
        bid = row.bc
        p = int(np.clip(round(bid), 77, 83))
        if p >= row.ac:
            continue  # no legal maker room at the close of this minute
        nxt = A.iloc[k + 1]
        crossed = nxt.al < p if P["fill"] == "strict" else (nxt.al <= p or nxt.bl < p) if P["fill"] == "level" else nxt.al <= p
        if crossed:  # the market definitely crossed our resting bid inside the next minute
            return dict(price=p, k=k + 1, ts=int(nxt.ts), period=period, rem=rem), "FILLED"
    return None, "EXPIRED_UNFILLED"


def stop_outcome(F, A, Bk, kfill, payout, a_idx_ts):
    """After a fill at price F in A-bar kfill: stop buckets, hedge-follow, B75 exit, or hold."""
    thr = 34 if F <= 78 else 32
    ts0 = int(A.ts.iloc[kfill])
    later = Bk[Bk.ts > ts0].reset_index(drop=True)
    fa = fee(F, 1, MAKER)
    trig = later[later[P["trig"]] >= thr]
    if trig.empty:
        return dict(kind="HOLD", gross=payout - F, net=payout - F - fa, stopped=False, b75=False, bucket="LOW" if F <= 78 else "HIGH")
    j = int(trig.index[0])
    for q in range(j, len(later)):
        r = later.iloc[q]
        if r[P["b75"]] >= 75:
            ab = A[A.ts >= int(r.ts)]
            sell = float(ab.iloc[0][P["sell"]]) if len(ab) else 0.0
            sell = min(sell, 25.0) if sell > 25 else sell
            return dict(kind="B75_EXIT", gross=sell - F, net=sell - F - fa - fee(sell, 1, TAKER), stopped=True, b75=True, bucket="LOW" if F <= 78 else "HIGH", pB=sell)
        pB = float(np.clip(max(r[P["pB"]], thr), thr, 74))
        if q + 1 < len(later) and later.iloc[q + 1].al <= pB:
            return dict(kind="PAIRED", gross=100 - F - pB, net=100 - F - pB - fa - fee(pB, 1, MAKER), stopped=True, b75=False, bucket="LOW" if F <= 78 else "HIGH", pB=pB)
    # never paired and never reached 75: the residual rides to settlement unhedged (proxy)
    return dict(kind="STOPPED_UNPAIRED_HOLD", gross=payout - F, net=payout - F - fa, stopped=True, b75=False, bucket="LOW" if F <= 78 else "HIGH")


def old_exec(F, A, Bk, ts, payout, hedge_mid=36.0, ceiling=50.0):
    fa = fee(F, 1, MAKER)
    later = Bk[Bk.ts > ts]
    trig = later[(later.bc + later.ac) / 2 >= hedge_mid]
    if trig.empty:
        return dict(net=payout - F - fa, gross=payout - F, ht=False)
    t = trig.iloc[0]
    pb = t.ac
    if pb <= ceiling:
        return dict(net=100 - F - pb - fa - fee(pb, 1, MAKER), gross=100 - F - pb, ht=True)
    ab = A[A.ts >= int(t.ts)]
    sell = float(ab.iloc[0].bc) if len(ab) else 0.0
    return dict(net=sell - F - fa - fee(sell, 1, TAKER), gross=sell - F, ht=True)


def study(sport):
    games, xw, pid, load, research, mk, cf = M.sport_ctx(sport)
    rows = []
    for g in games.itertuples():
        x = xw.get(g.event_id)
        if not x or x.get("match_status") != "MATCHED":
            continue
        pbp = load(x[pid])
        if pbp is None:
            continue
        tick = [t for t in g.market_tickers.split(",") if t in cf]
        if len(tick) != 2:
            continue
        bb = {t: M.bars(cf[t]) for t in tick}
        end_ts = float(pbp.ts.max())
        # first signal (CLOSE bound) at the 79 threshold
        cands = []
        for t in tick:
            b = bb[t]
            m = ((b.bc + b.ac) / 2 >= THR)
            for i in np.flatnonzero(m.values):
                ts = int(b.ts.iloc[i])
                st = B.state_at(pbp, ts)
                if st is None:
                    continue
                r, lag = st
                if lag > 600:
                    continue
                cands.append((ts, t, int(r.period), float(r.rem), int(i)))
                break
        if not cands:
            continue
        ts, a, period, rem, i = sorted(cands)[0]
        o = [t for t in tick if t != a][0]
        b = bb[a]
        mid = (b.bc.iloc[i] + b.ac.iloc[i]) / 2
        if mid >= 85 and b.ac.iloc[i] > 86:
            pass
        lane = lane_of(sport, period, rem)

        def q(b_):
            return b_[(b_.ts <= end_ts + 60) & (b_.ac - b_.bc <= 10) & (b_.bc > 0)].reset_index(drop=True)

        A, Bk = q(bb[a]), q(bb[o])
        ia = A.index[A.ts == ts]
        if len(ia) == 0:
            continue
        ia = int(ia[0])
        payout = float(mk.loc[a, "settlement_value_e4"]) / 100.0
        rec = dict(sport=sport, event_id=g.event_id, date=str(g.game_date)[:10], lane=lane, payout=payout, won=payout > 0)
        if lane is None:
            rec["status"] = "OUTSIDE_WINDOW_CONSUMED"
            rows.append(rec)
            continue
        # F79 under the OLD execution proxy (entry 79 assumed filled, B36 / ceiling 50)
        oe = old_exec(79.0, A, Bk, ts, payout)
        rec.update(old_net=oe["net"], old_gross=oe["gross"], old_ht=oe["ht"])
        # OPTIMISTIC entry (every in-window signal fills at the clamped join-bid price right after the
        # signal bar; the ask>86 rule still applies): isolates what the lower-bound fill model costs
        pa = int(np.clip(round(A.bc.iloc[ia]), 77, 83))
        if A.ac.iloc[ia] <= 86 and pa < A.ac.iloc[ia]:
            so_opt = stop_outcome(pa, A, Bk, ia, payout, ts)
            rec.update(opt_price=pa, opt_net=so_opt["net"], opt_stopped=so_opt["stopped"],
                       opt_hold_net=payout - pa - fee(pa, 1, MAKER), opt_oldhedge_net=old_exec(float(pa), A, Bk, ts, payout)["net"])
        fill, why = entry_proxy(sport, lane, A, Bk, ia, pbp, end_ts)
        rec["entry_status"] = why
        if fill is None:
            rec["status"] = why
            rows.append(rec)
            continue
        F = fill["price"]
        so = stop_outcome(F, A, Bk, fill["k"], payout, ts)
        rec.update(status="FILLED", fill_price=F, bucket=so["bucket"], kind=so["kind"], v2_net=so["net"], v2_gross=so["gross"],
                   stopped=so["stopped"], b75=so["b75"], pB=so.get("pB"), thr=thr_owner_ if False else (34 if F <= 78 else 32), fill_delay_s=fill["ts"] - ts,
                   cross_period=bool(fill["period"] != period), win_if_hold=payout > 0)
        # stop economics for the owner's stop and the research-only 50%-of-winner schedule
        thr_owner = 34 if F <= 78 else 32
        thr_half = 150 - 1.5 * F  # B bid at which a paired loss = 50% of the gross winner (100-F)
        later = Bk[Bk.ts > int(A.ts.iloc[fill["k"]])].reset_index(drop=True)
        rec["hold_net"] = payout - F - fee(F, 1, MAKER)
        rec["oldhedge_net"] = old_exec(float(F), A, Bk, int(A.ts.iloc[fill["k"]]), payout)["net"]
        rec["owner_stop_hit"] = bool((later[P["trig"]] >= thr_owner).any())
        rec["half_stop_hit"] = bool((later.bc >= thr_half).any())
        rec["half_thr"] = thr_half
        # alt: if the research-only threshold had been used, what would the outcome be (same machinery)
        def alt(thr):
            tr = later[later.bc >= thr]
            if tr.empty:
                return payout - F - fee(F, 1, MAKER), False
            j = int(tr.index[0])
            for qk in range(j, len(later)):
                r = later.iloc[qk]
                if r.bc >= 75:
                    ab = A[A.ts >= int(r.ts)]
                    sell = float(ab.iloc[0].bc) if len(ab) else 0.0
                    sell = min(sell, 25.0) if sell > 25 else sell
                    return sell - F - fee(F, 1, MAKER) - fee(sell, 1, TAKER), True
                pB = float(np.clip(max(r.bc, thr), thr, 74))
                if qk + 1 < len(later) and later.iloc[qk + 1].al <= pB:
                    return 100 - F - pB - fee(F, 1, MAKER) - fee(pB, 1, MAKER), True
            return payout - F - fee(F, 1, MAKER), True
        rec["alt_half_net"], rec["alt_half_stopped"] = alt(thr_half)
        rows.append(rec)
    return pd.DataFrame(rows)


def summarize(df, label):
    d = df[df.status == "FILLED"] if "status" in df else df
    out = {"label": label, "signals": int(len(df)), "filled": int(len(d))}
    if len(d) == 0:
        return out
    n = len(d)
    out.update(fill_rate=len(d) / max(1, len(df[df.get("status") != "OUTSIDE_WINDOW_CONSUMED"])) if "status" in df else None,
               win_rate_if_hold=float(d.win_if_hold.mean()), stop_rate=float(d.stopped.mean()), b75_rate=float(d.b75.mean()),
               gross_ev=float(d.v2_gross.mean()), net_ev=float(d.v2_net.mean()),
               ci95=[float(np.percentile([d.v2_net.sample(n, replace=True, random_state=s).mean() for s in range(500)], p)) for p in (2.5, 97.5)])
    return out


def main():
    allrows = []
    for sport in ("NBA", "NCAAB"):
        df = study(sport)
        df.to_csv(f"{OUT}/{sport.lower()}_signals.csv", index=False)
        allrows.append(df)
    df = pd.concat(allrows, ignore_index=True)
    res = {"label": "PROXY_NOT_EXACT"}
    in_win = df[df.status != "OUTSIDE_WINDOW_CONSUMED"]
    res["signals_total"] = int(len(df))
    res["signals_in_window"] = int(len(in_win))
    old = in_win.dropna(subset=["old_net"])
    res["F79_OLD_EXEC"] = dict(N=int(len(old)), net_ev=float(old.old_net.mean()), gross_ev=float(old.old_gross.mean()),
                               win_rate=float(old.won.mean()), hedge_trigger_rate=float(old.old_ht.mean()))
    fl = in_win[in_win.status == "FILLED"]
    res["F79_V2"] = dict(N_signals=int(len(in_win)), N_filled=int(len(fl)), fill_rate_lower_bound=float(len(fl) / max(1, len(in_win))),
                         net_ev=float(fl.v2_net.mean()) if len(fl) else None, gross_ev=float(fl.v2_gross.mean()) if len(fl) else None,
                         stop_rate=float(fl.stopped.mean()) if len(fl) else None, b75_rate=float(fl.b75.mean()) if len(fl) else None,
                         win_if_hold=float(fl.win_if_hold.mean()) if len(fl) else None,
                         expected_net_per_SIGNAL=float((fl.v2_net.sum()) / max(1, len(in_win))) if len(fl) else None)
    if len(fl):
        res["decomposition_per_FILLED_trade_net_c"] = dict(
            V2_entry_owner_stop=float(fl.v2_net.mean()), V2_entry_no_stop_hold=float(fl.hold_net.mean()),
            V2_entry_old_B36_hedge=float(fl.oldhedge_net.mean()), V2_entry_half_schedule_stop=float(fl.alt_half_net.mean()))
    opt = in_win.dropna(subset=["opt_net"]) if "opt_net" in in_win else in_win.iloc[0:0]
    if len(opt):
        res["optimistic_entry_every_signal_fills"] = dict(
            N=int(len(opt)), owner_stop_net=float(opt.opt_net.mean()), hold_net=float(opt.opt_hold_net.mean()),
            old_B36_hedge_net=float(opt.opt_oldhedge_net.mean()), stop_rate=float(opt.opt_stopped.mean()))
    res["entry_status_counts"] = in_win.entry_status.value_counts().to_dict() if "entry_status" in in_win else {}
    # by lane
    lane = {}
    for k, g in in_win.groupby(["sport", "lane"]):
        f = g[g.status == "FILLED"]
        lane["/".join(k)] = dict(signals=int(len(g)), filled=int(len(f)), net_ev=float(f.v2_net.mean()) if len(f) else None,
                                 stop_rate=float(f.stopped.mean()) if len(f) else None, b75=float(f.b75.mean()) if len(f) else None,
                                 old_exec_net=float(g.old_net.mean()) if g.old_net.notna().any() else None, cross_period_fills=int(f.cross_period.sum()) if len(f) else 0)
    res["by_lane"] = lane
    # entry price aptitude
    ap = {}
    for p, g in fl.groupby("fill_price"):
        ap[int(p)] = dict(N=int(len(g)), win_if_hold=float(g.win_if_hold.mean()), stop_rate=float(g.stopped.mean()), b75=float(g.b75.mean()),
                          gross_ev=float(g.v2_gross.mean()), net_ev=float(g.v2_net.mean()), mean_fill_delay_s=float(g.fill_delay_s.mean()),
                          cross_period=int(g.cross_period.sum()))
    res["entry_price_aptitude"] = ap
    # delay strata
    strata = {}
    bins = [(-1, 60, "<=60s"), (60, 300, "1-5m"), (300, 900, "5-15m"), (900, 10**9, ">15m")]
    for lo, hi, name in bins:
        g = fl[(fl.fill_delay_s > lo) & (fl.fill_delay_s <= hi)]
        if len(g):
            strata[name] = dict(N=int(len(g)), net_ev=float(g.v2_net.mean()), stop_rate=float(g.stopped.mean()))
    res["fill_delay_strata"] = strata
    # stop policy: owner B34/B32 vs research-only 50%-of-winner schedule
    if len(fl):
        res["stop_policy"] = dict(
            N=int(len(fl)), owner_stop_rate=float(fl.owner_stop_hit.mean()), half_schedule_stop_rate=float(fl.half_stop_hit.mean()),
            owner_net_ev=float(fl.v2_net.mean()), half_schedule_net_ev=float(fl.alt_half_net.mean()),
            owner_by_bucket={b: dict(N=int(len(g)), net_ev=float(g.v2_net.mean()), stop_rate=float(g.stopped.mean())) for b, g in fl.groupby("bucket")},
            half_thresholds_by_fill={int(p): float(150 - 1.5 * p) for p in range(77, 84)},
        )
        # terminal outcome after a stop (what the stopped trades would have done if held)
        st = fl[fl.stopped]
        res["after_stop"] = dict(N=int(len(st)), would_have_won_if_held=float(st.win_if_hold.mean()) if len(st) else None)
        res["tail_b75"] = dict(P_b75_given_stop=float(st.b75.mean()) if len(st) else None, stops=int(len(st)), b75=int(st.b75.sum()),
                               paired_before_75=int((st.kind == "PAIRED").sum()), stopped_unpaired_hold=int((st.kind == "STOPPED_UNPAIRED_HOLD").sum()),
                               b75_exit_mean_net=float(st[st.kind == "B75_EXIT"].v2_net.mean()) if (st.kind == "B75_EXIT").any() else None)
    json.dump(res, open(f"{OUT}/first79_study.json", "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
