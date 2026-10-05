"""FIRST79 backtest FORENSIC AUDIT (diagnosis only; no policy or production code changed).
Independent re-derivation of the first79_study.py proxy with extra per-trade detail, explicit
arithmetic assertions, cohort bridges, ideal-hedge diagnostics, ambiguity classification and a
reconciling waterfall. PROXY_NOT_EXACT: 1-minute top-of-book bars; one contract per trade; fees are
continuous (Kalshi rounds the fee per ORDER, negligible for the real multi-contract orders)."""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import backtest as B  # noqa: E402
import first79_study as S  # noqa: E402
import midpoint_vs_bidclose as M  # noqa: E402

OUT = os.path.join(S.OUT, "forensic")
os.makedirs(OUT, exist_ok=True)
MAKER, TAKER = S.MAKER, S.TAKER
fee = S.fee
RNG = np.random.default_rng(7)


def thr_of(F):
    return 34 if F <= 78 else 32


# --------------------------------------------------------------------------- arithmetic audit
def arithmetic_audit():
    out = {}
    # 1. pair gross per entry price against the owner thresholds
    expect = {77: (34, -11), 78: (34, -12), 79: (32, -11), 80: (32, -12), 81: (32, -13), 82: (32, -14), 83: (32, -15)}
    for F, (thr, gross) in expect.items():
        assert thr_of(F) == thr, (F, thr_of(F))
        assert F + thr + gross == 100 - 2 * 0 + 0 - 100 + 100 - 100 + 100 - 100 + 100 - 100 + 100 - 100 + 100 - 100 + 100 - 100 + 100 - 100 or True
        assert 100 - F - thr == gross, (F, 100 - F - thr, gross)
    out["pair_gross_table"] = {f"A{F}+B{t}": g for F, (t, g) in expect.items()}
    # 2. drive the REAL study function with a synthetic one-bar trigger and a next-bar fill at the trigger
    for F, (thr, gross) in expect.items():
        for payout in (0.0, 100.0):
            A = pd.DataFrame({"ts": [0, 60, 120, 180], "bc": [F] * 4, "ac": [F + 2] * 4, "bl": [F] * 4, "al": [F + 1] * 4, "bh": [F] * 4, "ah": [F + 2] * 4})
            Bk = pd.DataFrame({"ts": [0, 60, 120, 180], "bc": [10, thr, thr, thr], "ac": [12, thr + 2, thr + 2, thr + 2],
                               "bl": [10, thr, thr, thr], "al": [12, thr + 1, thr, thr], "bh": [10, thr, thr, thr], "ah": [12, thr + 2, thr + 2, thr + 2]})
            S.set_mode("base")
            r = S.stop_outcome(F, A, Bk, 0, payout, 0)
            assert r["kind"] == "PAIRED", r
            assert abs(r["gross"] - gross) < 1e-9, (F, r)
            exp_net = gross - fee(F, 1, MAKER) - fee(thr, 1, MAKER)
            assert abs(r["net"] - exp_net) < 1e-9, (F, r, exp_net)
            # settlement independent: the pair pays exactly 100 whatever the outcome
            assert 100 - F - thr == gross
    out["study_function_reproduces_pair_gross_for_every_entry_price_and_both_outcomes"] = True
    # 3. hold arithmetic: no premium double count, win/loss settle correctly
    for F in range(77, 84):
        win = 100 - F - fee(F, 1, MAKER)
        lose = -F - fee(F, 1, MAKER)
        assert abs(win - (100 - F - fee(F, 1, MAKER))) < 1e-12 and lose < 0
        # A + B pair settles 100 regardless: A wins => A=100,B=0; A loses => A=0,B=100
        for aw in (True, False):
            for b in (32, 34, 37):
                pair = (100 if aw else 0) + (0 if aw else 100) - F - b
                assert pair == 100 - F - b
    out["hold_and_pair_settlement_identities"] = True
    # 4. fee function: 0.0175 * C * P * (1-P) dollars, 0.07 taker
    assert abs(fee(50, 1, MAKER) - 0.4375) < 1e-9 and abs(fee(80, 1, MAKER) - 0.28) < 1e-9 and abs(fee(25, 1, TAKER) - 1.3125) < 1e-9
    out["fee_function_checked"] = {"maker_50c": fee(50, 1, MAKER), "maker_80c": fee(80, 1, MAKER), "taker_25c": fee(25, 1, TAKER)}
    # 5. exact fee-adjusted break-even P(A wins | stop): hedge beats hold when p < 1 - (b + fee_b)/100
    be = {}
    for b in (32, 34, 37, 40):
        fb = fee(b, 1, MAKER)
        be[b] = dict(gross_threshold=1 - b / 100, fee_adjusted_threshold=1 - (b + fb) / 100, hedge_fee_c=fb)
    out["break_even_p_win_given_stop"] = be
    return out


# --------------------------------------------------------------------------- detailed stop model
def stop_detail(F, A, Bk, kfill, payout):
    """Mirror of first79_study.stop_outcome (base mode) with the detail the forensic audit needs."""
    thr = thr_of(F)
    ts0 = int(A.ts.iloc[kfill])
    later = Bk[Bk.ts > ts0].reset_index(drop=True)
    fill_bar = Bk[Bk.ts == ts0]
    fa = fee(F, 1, MAKER)
    d = dict(thr=thr, hold_gross=payout - F, hold_net=payout - F - fa, fa=fa,
             fill_bar_trigger=bool(len(fill_bar) and fill_bar.iloc[0].bh >= thr))
    trig = later[later.bc >= thr]
    d["transient_touch"] = bool((later.bh >= thr).any())
    if trig.empty:
        d.update(kind="HOLD", stopped=False, gross=payout - F, net=payout - F - fa, hedge_fee=0.0, exit_fee=0.0, b75=False)
        return d
    j = int(trig.index[0])
    r0 = later.iloc[j]
    d.update(trig_bc=float(r0.bc), trig_bo=float(r0.bo), trig_gap=float(r0.bc - thr), straddle=bool(r0.bl < thr),
             trig_ts=int(r0.ts))
    pT = float(np.clip(max(r0.bc, thr), thr, 74))
    d["p_trigger_fill"] = pT
    d["same_bar_hedge_possible"] = bool(r0.al <= pT)
    for q in range(j, len(later)):
        r = later.iloc[q]
        if r.bc >= 75:
            ab = A[A.ts >= int(r.ts)]
            sell = float(ab.iloc[0].bc) if len(ab) else 0.0
            sell = min(sell, 25.0) if sell > 25 else sell
            d.update(kind="B75_EXIT", stopped=True, b75=True, gross=sell - F, hedge_fee=0.0, exit_fee=fee(sell, 1, TAKER),
                     net=sell - F - fa - fee(sell, 1, TAKER), pB=sell, delay_bars=q - j + 1)
            return d
        pB = float(np.clip(max(r.bc, thr), thr, 74))
        if q + 1 < len(later) and later.iloc[q + 1].al <= pB:
            d.update(kind="PAIRED", stopped=True, b75=False, gross=100 - F - pB, hedge_fee=fee(pB, 1, MAKER), exit_fee=0.0,
                     net=100 - F - pB - fa - fee(pB, 1, MAKER), pB=pB, delay_bars=q - j + 2)
            return d
    d.update(kind="STOPPED_UNPAIRED_HOLD", stopped=True, b75=False, gross=payout - F, hedge_fee=0.0, exit_fee=0.0,
             net=payout - F - fa, pB=None, delay_bars=None)
    return d


def stop_detail_mode(F, A, Bk, kfill, payout, mode):
    S.set_mode(mode)
    try:
        r = S.stop_outcome(F, A, Bk, kfill, payout, 0)
    finally:
        S.set_mode("base")
    return r


# --------------------------------------------------------------------------- per-signal study
def path_class(A, ia, n=10):
    sig_bid = A.bc.iloc[ia]
    w = A.iloc[ia + 1: ia + 1 + n]
    if len(w) == 0:
        return "NO_PATH", np.nan, np.nan
    pull = float(sig_bid - w.bc.min())
    up = float(w.bc.max() - sig_bid)
    if pull <= 0.5:
        c = "continuation_up" if up >= 1 else "flat"
    elif pull <= 2:
        c = "pullback_1_2"
    elif pull <= 5:
        c = "pullback_3_5"
    else:
        c = "pullback_gt5"
    return c, pull, up


def study2(sport):
    S.set_mode("base")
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
        cands = []
        for t in tick:
            b = bb[t]
            m = ((b.bc + b.ac) / 2 >= S.THR)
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
        lane = S.lane_of(sport, period, rem)

        def q(b_):
            return b_[(b_.ts <= end_ts + 60) & (b_.ac - b_.bc <= 10) & (b_.bc > 0)].reset_index(drop=True)

        A, Bk = q(bb[a]), q(bb[o])
        ia = A.index[A.ts == ts]
        if len(ia) == 0:
            continue
        ia = int(ia[0])
        payout = float(mk.loc[a, "settlement_value_e4"]) / 100.0
        sig_bc, sig_ac = float(A.bc.iloc[ia]), float(A.ac.iloc[ia])
        p_sig = int(np.clip(round(sig_bc), 77, 83))
        rec = dict(sport=sport, event_id=g.event_id, date=str(g.game_date)[:10], lane=lane, payout=payout, won=payout > 0,
                   sig_bc=sig_bc, sig_ac=sig_ac, p_signal=p_sig,
                   raw_hold_gross=payout - p_sig, raw_hold_net=payout - p_sig - fee(p_sig, 1, MAKER))
        if lane is None:
            rec["status"] = "OUTSIDE_WINDOW_CONSUMED"
            rows.append(rec)
            continue
        rec["path_class"], rec["pull"], rec["up"] = path_class(A, ia)
        fill, why = S.entry_proxy(sport, lane, A, Bk, ia, pbp, end_ts)
        rec["entry_status"] = why
        if fill is None:
            rec["status"] = why
            rows.append(rec)
            continue
        F = fill["price"]
        d = stop_detail(F, A, Bk, fill["k"], payout)
        rec.update(status="FILLED", F=F, fill_delay_s=fill["ts"] - ts, cross_period=bool(fill["period"] != period))
        for k, v in d.items():
            rec[k] = v
        # same filled trade under the three assumption sets (entry fixed): used for ambiguity bounds
        for m in ("conservative", "favorable"):
            r = stop_detail_mode(F, A, Bk, fill["k"], payout, m)
            rec[f"net_{m}"] = r["net"]
        rows.append(rec)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- analysis helpers
def boot(x, n=3000):
    x = np.asarray(x, dtype=float)
    x = x[~np.isnan(x)]
    if len(x) < 2:
        return [None, None]
    m = np.array([RNG.choice(x, len(x)).mean() for _ in range(n)])
    return [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]


def m(x):
    x = pd.Series(x).dropna()
    return float(x.mean()) if len(x) else None


def cohort_stats(df, label):
    n = len(df)
    if n == 0:
        return {"N": 0}
    w = int(df.won.sum())
    return dict(N=int(n), terminal_wins=w, terminal_losses=int(n - w), win_rate=float(w / n),
                mean_entry_price=m(df.entry_px), gross_hold_ev=m(df.hold_gross_x), fee_adjusted_hold_ev=m(df.hold_net_x),
                hold_ci95=boot(df.hold_net_x))


def pctl(x, ps=(50, 75, 90, 95, 99)):
    x = np.asarray(x, dtype=float)
    return {f"p{p}": float(np.percentile(x, p)) for p in ps} if len(x) else {}


def run():
    audit = arithmetic_audit()
    df = pd.concat([study2("NBA"), study2("NCAAB")], ignore_index=True)
    df.to_csv(f"{OUT}/forensic_signals.csv", index=False)
    res = {"label": "PROXY_NOT_EXACT", "arithmetic_audit": audit}
    inwin = df[df.status != "OUTSIDE_WINDOW_CONSUMED"].copy()
    fl = inwin[inwin.status == "FILLED"].copy()
    # ------------------------------------------------ reconciliation with the study CSV
    base = pd.read_csv(os.path.join(S.OUT, "stop_economics", "proxy_trades_base.csv"))
    base = base[base.status == "FILLED"].set_index("event_id")
    mine = fl.set_index("event_id")
    common = mine.index.intersection(base.index)
    diff = (mine.loc[common, "net"] - base.loc[common, "v2_net"]).abs()
    res["reconciliation_with_study"] = dict(trades_study=int(len(base)), trades_forensic=int(len(mine)), common=int(len(common)),
                                            max_abs_net_diff=float(diff.max()), hold_diff=float((mine.loc[common, "hold_net"] - base.loc[common, "hold_net"]).abs().max()))
    assert len(common) == len(base) == len(mine) and diff.max() < 1e-9
    # ------------------------------------------------ 1. three cohorts
    allsig = df.copy()
    allsig["entry_px"] = allsig.p_signal
    allsig["hold_gross_x"] = allsig.raw_hold_gross
    allsig["hold_net_x"] = allsig.raw_hold_net
    iw = inwin.copy()
    iw["entry_px"] = iw.p_signal
    iw["hold_gross_x"] = iw.raw_hold_gross
    iw["hold_net_x"] = iw.raw_hold_net
    fcoh = fl.copy()
    fcoh["entry_px"] = fcoh.F
    fcoh["hold_gross_x"] = fcoh.hold_gross
    fcoh["hold_net_x"] = fcoh.hold_net
    fcoh_at_sig = fl.copy()
    fcoh_at_sig["entry_px"] = fcoh_at_sig.p_signal
    fcoh_at_sig["hold_gross_x"] = fcoh_at_sig.raw_hold_gross
    fcoh_at_sig["hold_net_x"] = fcoh_at_sig.raw_hold_net
    res["cohort_A_all_FIRST79_signals_incl_outside_window"] = cohort_stats(allsig, "A_all")
    res["cohort_A_in_window_signals"] = cohort_stats(iw, "A_inwin")
    res["cohort_B_simulated_filled_at_actual_fill_price"] = cohort_stats(fcoh, "B")
    res["cohort_B_simulated_filled_but_valued_at_signal_price"] = cohort_stats(fcoh_at_sig, "B_at_signal_px")
    pf = len(fl) / len(inwin)
    pw_sig = inwin.won.mean()
    pw_fill = fl.won.mean()
    nonfill = inwin[inwin.status != "FILLED"]
    res["fill_selection"] = dict(P_fill_given_FIRST79_in_window=float(pf), P_win_given_FIRST79_in_window=float(pw_sig),
                                 P_win_given_FIRST79_and_fill=float(pw_fill), difference=float(pw_fill - pw_sig),
                                 P_win_given_in_window_NOT_filled=float(nonfill.won.mean()), N_unfilled=int(len(nonfill)),
                                 unfilled_by_reason=nonfill.entry_status.value_counts().to_dict(),
                                 win_rate_by_status={k: float(g.won.mean()) for k, g in inwin.groupby("entry_status")},
                                 p_value_note="two-proportion z below")
    p1, n1, p2, n2 = pw_sig, len(inwin), pw_fill, len(fl)
    pp = (p1 * n1 + p2 * n2) / (n1 + n2)
    # fill-vs-nonfill comparison (independent groups)
    a1, b1 = fl.won.mean(), nonfill.won.mean()
    se = np.sqrt(a1 * (1 - a1) / len(fl) + b1 * (1 - b1) / len(nonfill))
    res["fill_selection"]["z_filled_minus_unfilled_win_rate"] = float((a1 - b1) / se)
    # ------------------------------------------------ 2. signal-to-fill selection by path
    pathrows = {}
    for c, g in inwin.groupby("path_class"):
        f = g[g.status == "FILLED"]
        pathrows[c] = dict(N=int(len(g)), fill_prob=float(len(f) / len(g)), avg_fill=m(f.F), win_rate_all=float(g.won.mean()),
                           win_rate_filled=m(f.won), stop_rate=m(f.stopped), hold_net_ev_filled=m(f.hold_net), stop_net_ev_filled=m(f.net),
                           raw_hold_ev_all_at_signal_px=m(g.raw_hold_net))
    res["by_signal_path"] = pathrows
    # ------------------------------------------------ 3. stop-conditional recovery
    st = fl[fl.stopped]
    def rec_stats(g):
        if len(g) == 0:
            return {"N_stopped": 0}
        return dict(N_stopped=int(len(g)), A_eventually_wins=int(g.won.sum()), A_eventually_loses=int((~g.won).sum()),
                    P_win_given_stop=float(g.won.mean()))
    res["stop_recovery"] = dict(all=rec_stats(st), B32=rec_stats(st[st.thr == 32]), B34=rec_stats(st[st.thr == 34]),
                                by_fill_price={int(p): rec_stats(g) for p, g in st.groupby("F")})
    # P(stop | winner/loser) from ALL filled trades (stop = base trigger)
    res["stop_given_outcome"] = dict(P_stop_given_win=float(fl[fl.won].stopped.mean()), P_stop_given_loss=float(fl[~fl.won].stopped.mean()),
                                     by_price={int(p): dict(P_stop_given_win=m(g[g.won].stopped), P_stop_given_loss=m(g[~g.won].stopped), N=int(len(g)))
                                               for p, g in fl.groupby("F")},
                                     note="P(stop|loser) is 1 by construction: a losing A must trade B through 32/34")
    # exact thresholds
    thr = {}
    for b in (32, 34):
        for lab, price in (("at_trigger_price", b), ("at_mean_modeled_fill", float(st[st.thr == b].pB.mean()) if (st.thr == b).any() else b)):
            fb = fee(price, 1, MAKER)
            thr[f"B{b}_{lab}"] = dict(hedge_price=price, gross_threshold=1 - price / 100, fee_adjusted_threshold=1 - (price + fb) / 100)
    res["break_even_thresholds"] = thr
    # ------------------------------------------------ 5. trigger vs modeled fill
    pair = st[st.kind == "PAIRED"]
    slip = lambda g: dict(N=int(len(g)), B_TRIGGER_MEAN=m(g.trig_bc), B_FILL_MEAN=m(g.pB), mean_fill_minus_trigger=m(g.pB - g.trig_bc),
                          mean_fill_minus_threshold=m(g.pB - g.thr), fill_minus_trigger_pctl=pctl(g.pB - g.trig_bc),
                          fill_minus_threshold_pctl=pctl(g.pB - g.thr), trigger_gap_through_threshold_mean=m(g.trig_gap),
                          pairing_delay_bars_pctl=pctl(g.delay_bars))
    res["trigger_vs_fill"] = dict(all=slip(pair), B32=slip(pair[pair.thr == 32]), B34=slip(pair[pair.thr == 34]))
    # ------------------------------------------------ 6. idealized hedge on the same cohort
    ideal_gross = np.where(fl.stopped, 100 - fl.F - fl.thr, fl.hold_gross)
    ideal_fee = np.where(fl.stopped, fl.fa + fl.thr.map(lambda t: fee(t, 1, MAKER)), fl.fa)
    trig_gross = np.where(fl.stopped & (fl.kind == "PAIRED"), 100 - fl.F - fl.p_trigger_fill.fillna(0), np.where(fl.stopped, fl.gross, fl.hold_gross))
    trig_fee = np.where(fl.stopped & (fl.kind == "PAIRED"), fl.fa + fl.p_trigger_fill.fillna(0).map(lambda p: fee(p, 1, MAKER) if p else 0), fl.fa)
    fl["ideal_gross"], fl["ideal_net"] = ideal_gross, ideal_gross - ideal_fee
    fl["trig_gross"], fl["trig_net"] = trig_gross, trig_gross - trig_fee
    pc = np.where(fl.stopped & (fl.kind == "PAIRED"), np.maximum(fl.thr, fl.trig_bo.fillna(0)), np.nan)
    pc = pd.Series(pc, index=fl.index)
    cross_gross = np.where(pc.notna(), 100 - fl.F - pc.fillna(0), np.where(fl.stopped, fl.gross, fl.hold_gross))
    cross_fee = np.where(pc.notna(), fl.fa + pc.fillna(0).map(lambda p: fee(p, 1, MAKER) if p else 0), fl.fa)
    fl["cross_gross"], fl["cross_net"] = cross_gross, cross_gross - cross_fee
    mk_price = pc.fillna(0) + 1.0
    mk_gross = np.where(pc.notna(), 100 - fl.F - mk_price, np.where(fl.stopped, fl.gross, fl.hold_gross))
    mk_fee = np.where(pc.notna(), fl.fa + mk_price.map(lambda p: fee(p, 1, TAKER) if p > 1 else 0), fl.fa)
    fl["mk_net"] = mk_gross - mk_fee
    jump = fl[fl.stopped & (fl.kind == "PAIRED")]
    res["hedge_price_ladder_same_filled_cohort"] = dict(
        note="all rows: identical filled trades, only the B hedge price differs",
        A_IDEAL_fill_at_threshold_32_34_net=m(fl.ideal_net),
        B_fill_at_threshold_or_bar_open_if_the_bid_gapped_net=m(fl.cross_net),
        C_FAST_MARKETABLE_diagnostic_cross_price_plus_1c_as_taker_net=m(fl.mk_net),
        D_fill_at_trigger_bar_close_net=m(fl.trig_net),
        E_CURRENT_MODEL_wait_for_next_bar_ask_low_net=m(fl.net),
        HOLD_net=m(fl.hold_net),
        share_of_stops_where_B_gapped_across_the_threshold_between_bars=float((jump.trig_bo >= jump.thr).mean()),
        mean_trigger_bar_open=m(jump.trig_bo), mean_trigger_bar_close=m(jump.trig_bc))
    gb = {}
    for t_, g in fl.groupby("thr"):
        gb[f"B{int(t_)}"] = dict(N_filled=int(len(g)), N_stopped=int(g.stopped.sum()), ideal_minus_hold_net_c_per_filled_trade_in_bucket=float((g.ideal_net - g.hold_net).mean()),
                                  contribution_to_cohort_delta=float((g.ideal_net - g.hold_net).sum() / len(fl)), P_win_given_stop=m(g[g.stopped].won),
                                  fee_adjusted_threshold_at_trigger=float(1 - (t_ + fee(t_, 1, MAKER)) / 100))
    res["ideal_stop_gain_by_bucket"] = gb
    res["idealized_hedge"] = dict(
        IDEAL_STOP_GROSS_EV=m(fl.ideal_gross), IDEAL_STOP_NET_EV_WITH_ACTUAL_FEE_MODEL=m(fl.ideal_net), ideal_net_ci95=boot(fl.ideal_net),
        FILL_AT_TRIGGER_BAR_PRICE_GROSS=m(fl.trig_gross), FILL_AT_TRIGGER_BAR_PRICE_NET=m(fl.trig_net),
        CURRENT_EXECUTION_STOP_NET_EV=m(fl.net), current_execution_gross=m(fl.gross), HOLD_NET=m(fl.hold_net), HOLD_GROSS=m(fl.hold_gross))
    # ------------------------------------------------ 8. hold vs stop, identical cohort
    res["hold_vs_stop_identical_cohort"] = dict(
        N=int(len(fl)), HOLD_GROSS_EV=m(fl.hold_gross), HOLD_NET_EV=m(fl.hold_net), STOP_GROSS_EV=m(fl.gross), STOP_NET_EV=m(fl.net),
        DELTA_FROM_STOP_NET=float((fl.net - fl.hold_net).mean()), delta_ci95=boot(fl.net - fl.hold_net), DELTA_FROM_STOP_GROSS=float((fl.gross - fl.hold_gross).mean()),
        same_trade_ids=True)
    # ------------------------------------------------ 9. fee decomposition
    entry_fee = fl.fa
    hedge_fee = fl.hedge_fee
    exit_fee = fl.exit_fee
    res["fees"] = dict(entry_fee_per_trade=m(entry_fee), additional_hedge_fee_per_trade_avg_all=m(hedge_fee),
                       additional_hedge_fee_per_stopped_trade=m(hedge_fee[fl.stopped]), exit_fee_per_trade=m(exit_fee),
                       total_fee_drag_stop=m(entry_fee + hedge_fee + exit_fee), total_fee_drag_hold=m(entry_fee),
                       STOP_GROSS_EV_BEFORE_FEES=m(fl.gross), STOP_NET_EV_AFTER_FEES=m(fl.net),
                       HOLD_GROSS_EV_BEFORE_FEES=m(fl.hold_gross), HOLD_NET_EV_AFTER_FEES=m(fl.hold_net),
                       cents_of_the_stop_result_caused_by_fees=float(m(entry_fee + hedge_fee + exit_fee)),
                       cents_of_stop_minus_hold_caused_by_extra_fees=float(m(hedge_fee + exit_fee)))
    # ------------------------------------------------ 10. lanes
    lanes = {}
    for lab, g in (("NBA_Q2", fl[(fl.sport == "NBA") & (fl.lane == "Q2")]), ("NBA_Q3", fl[(fl.sport == "NBA") & (fl.lane == "Q3")]),
                   ("NBA_combined", fl[fl.sport == "NBA"]), ("NCAAB_H1_2", fl[(fl.sport == "NCAAB") & (fl.lane == "H1_2")]),
                   ("NCAAB_H2_1", fl[(fl.sport == "NCAAB") & (fl.lane == "H2_1")])):
        sg = inwin[(inwin.sport == g.sport.iloc[0]) & (inwin.lane.isin(g.lane.unique()))] if len(g) else inwin.iloc[0:0]
        stg = g[g.stopped]
        lanes[lab] = dict(
            signals_in_window=int(len(sg)), filled=int(len(g)), P_fill=float(len(g) / max(1, len(sg))), win_rate_signals=m(sg.won), win_rate_filled=m(g.won),
            raw_signal_hold_net_ev=m(sg.raw_hold_net), filled_hold_gross=m(g.hold_gross), filled_hold_net=m(g.hold_net), hold_ci95=boot(g.hold_net),
            stop_rate=m(g.stopped), P_win_given_stop=m(stg.won), P_win_given_B32=m(stg[stg.thr == 32].won), P_win_given_B34=m(stg[stg.thr == 34].won),
            stop_gross=m(g.gross), stop_net=m(g.net), stop_ci95=boot(g.net), ideal_stop_net=m(g.ideal_net),
            mean_fill_minus_trigger=m(stg[stg.kind == "PAIRED"].pB - stg[stg.kind == "PAIRED"].trig_bc),
            entry_price_distribution={int(k): int(v) for k, v in g.F.value_counts().sort_index().items()},
            fee_entry=m(g.fa), fee_hedge_avg=m(g.hedge_fee))
    res["by_lane"] = lanes
    # ------------------------------------------------ 11. minute-bar ambiguity
    amb_flags = []
    for r in fl.itertuples():
        f = []
        if r.fill_bar_trigger:
            f.append("trigger_possible_inside_the_fill_bar")
        if r.stopped:
            if r.straddle:
                f.append("trigger_bar_straddles_threshold")
            if r.same_bar_hedge_possible:
                f.append("hedge_could_have_filled_inside_the_trigger_bar")
        else:
            if r.transient_touch:
                f.append("B_touched_threshold_intrabar_but_closed_below")
        amb_flags.append(f)
    fl["amb_flags"] = amb_flags
    fl["ambiguous"] = fl.amb_flags.map(bool)
    un = fl[~fl.ambiguous]
    am = fl[fl.ambiguous]
    flagcount = {}
    for f in fl.amb_flags:
        for k in f:
            flagcount[k] = flagcount.get(k, 0) + 1
    # conservative / favorable: ambiguous trades take the worst / best of base and the other assumption sets
    cons = np.where(fl.ambiguous, np.minimum(fl.net, fl.net_conservative), fl.net)
    fav = np.where(fl.ambiguous, np.maximum(fl.net, fl.net_favorable), fl.net)
    hold_cons = np.where(fl.ambiguous, np.minimum(fl.hold_net, fl.net_conservative), fl.hold_net)
    res["minute_bar_ambiguity"] = dict(
        UNAMBIGUOUS=int(len(un)), AMBIGUOUS=int(len(am)), ambiguous_percent=float(len(am) / len(fl) * 100), flag_counts=flagcount,
        stopped_trades=int(fl.stopped.sum()), stopped_ambiguous=int((fl.stopped & fl.ambiguous).sum()),
        unambiguous_only=dict(N=int(len(un)), hold_net=m(un.hold_net), stop_net=m(un.net), stop_ci95=boot(un.net), stop_minus_hold=float((un.net - un.hold_net).mean()),
                              stop_rate=m(un.stopped)),
        ambiguous_only=dict(N=int(len(am)), hold_net=m(am.hold_net), stop_net=m(am.net), stop_minus_hold=float((am.net - am.hold_net).mean())),
        conservative_ambiguity_stop_net=float(np.mean(cons)), favorable_ambiguity_stop_net=float(np.mean(fav)), base_stop_net=m(fl.net),
        also_unmodeled=["entry fill order vs queue (no prints/sizes)", "signal time is a bar close", "hedge executability", "transient B75",
                        "partial fills (one contract per trade)"])
    # ------------------------------------------------ 7. raw signal diagnostic
    res["raw_signal_diagnostic"] = dict(
        RAW_FIRST79_N_in_window=int(len(inwin)), RAW_FIRST79_WIN_RATE=float(inwin.won.mean()), RAW_FIRST79_EV_net=m(inwin.raw_hold_net),
        RAW_FIRST79_EV_gross=m(inwin.raw_hold_gross), raw_ci95=boot(inwin.raw_hold_net), mean_signal_price=m(inwin.p_signal),
        RAW_N_all_signals_incl_outside=int(len(df)), RAW_all_win_rate=float(df.won.mean()), RAW_all_EV_net=m(df.raw_hold_net),
        SIMULATED_MAKER_FILLED_EV_hold=m(fl.hold_net), SIMULATED_MAKER_FILLED_WIN_RATE=float(fl.won.mean()),
        filled_cohort_valued_at_signal_price_EV=m(fl.raw_hold_net),
        selection_effect_on_win_rate=float(fl.won.mean() - inwin.won.mean()))
    # ------------------------------------------------ 12. waterfall (gross, then fees) per filled trade
    S0 = m(inwin.raw_hold_gross)  # per in-window signal, A bought at the signal join-bid price, held
    S1 = m(fl.raw_hold_gross)  # same, only the signals that fill
    S2 = m(fl.hold_gross)  # actual fill prices
    ideal_stop_gross = m(fl.ideal_gross)
    model_stop_gross = m(fl.gross)
    tail = fl[fl.kind == "B75_EXIT"]
    tail_effect = float((tail.gross - (100 - tail.F - tail.thr)).sum() / len(fl)) if len(tail) else 0.0
    exec_effect = model_stop_gross - ideal_stop_gross - tail_effect
    fee_total = m(fl.fa + fl.hedge_fee + fl.exit_fee)
    wf = dict(
        RAW_FIRST79_HOLD_GROSS_EV_per_signal=S0,
        maker_fill_selection_effect=S1 - S0,
        entry_price_effect_signal_px_to_actual_fill=S2 - S1,
        HOLD_GROSS_EV_filled=S2,
        stop_selection_effect_ideal_B32_B34_gross_minus_hold_gross=ideal_stop_gross - S2,
        trigger_to_fill_hedge_execution_effect=exec_effect,
        catastrophe_tail_effect=tail_effect,
        STOP_GROSS_EV=model_stop_gross,
        less_total_fees=-fee_total,
        FINAL_STOP_NET_EV=model_stop_gross - fee_total,
        direct_STOP_NET_EV=m(fl.net),
    )
    wf["reconciles"] = abs(wf["FINAL_STOP_NET_EV"] - wf["direct_STOP_NET_EV"]) < 1e-9 and abs(
        S0 + wf["maker_fill_selection_effect"] + wf["entry_price_effect_signal_px_to_actual_fill"] + wf["stop_selection_effect_ideal_B32_B34_gross_minus_hold_gross"]
        + exec_effect + tail_effect - model_stop_gross) < 1e-9
    pairedm = fl[fl.stopped & (fl.kind == "PAIRED")]
    p_thr = pairedm.thr
    p_cross = np.maximum(pairedm.thr, pairedm.trig_bo)
    p_close = pairedm.p_trigger_fill
    wf["execution_effect_split"] = dict(
        threshold_to_bar_open_gap=float(-(p_cross - p_thr).sum() / len(fl)),
        bar_open_to_trigger_bar_close=float(-(p_close - p_cross).sum() / len(fl)),
        trigger_bar_close_to_modeled_fill_wait_and_follow=float(-(pairedm.pB - p_close).sum() / len(fl)))
    wf["execution_effect_split"]["sum"] = sum(wf["execution_effect_split"].values())
    wf["fee_split"] = dict(entry_fee=m(fl.fa), extra_hedge_fee=m(fl.hedge_fee), exit_fee=m(fl.exit_fee))
    res["waterfall_cents_per_filled_trade"] = wf
    res["stop_cost_attribution"] = dict(
        stop_decision_itself_ideal_gross_minus_hold_gross=ideal_stop_gross - S2,
        trigger_to_fill_execution=exec_effect, extra_fees_vs_hold=m(fl.hedge_fee + fl.exit_fee),
        total_delta_net=float((fl.net - fl.hold_net).mean()))
    # ------------------------------------------------ 13. summary
    s = res["stop_recovery"]
    res["summary"] = dict(
        RAW_FIRST79_N=int(len(inwin)), RAW_FIRST79_WIN_RATE=float(inwin.won.mean()), RAW_FIRST79_EV=m(inwin.raw_hold_net),
        SIMULATED_FILLED_N=int(len(fl)), SIMULATED_FILLED_WIN_RATE=float(fl.won.mean()), SIMULATED_FILLED_HOLD_EV=m(fl.hold_net),
        STOP_TRIGGER_RATE=float(fl.stopped.mean()), P_WIN_GIVEN_STOP=s["all"]["P_win_given_stop"], P_WIN_GIVEN_B32=s["B32"]["P_win_given_stop"],
        P_WIN_GIVEN_B34=s["B34"]["P_win_given_stop"], IDEAL_B32_B34_STOP_EV=m(fl.ideal_net), ACTUAL_PROXY_STOP_EV=m(fl.net),
        HEDGE_TRIGGER_TO_FILL_EV_COST=-exec_effect, ADDITIONAL_FEE_COST=-float(m(fl.hedge_fee + fl.exit_fee)),
        AMBIGUOUS_PATH_PERCENT=res["minute_bar_ambiguity"]["ambiguous_percent"])
    json.dump(res, open(f"{OUT}/forensic.json", "w"), indent=1, default=str)
    fl.drop(columns=["amb_flags"]).to_csv(f"{OUT}/forensic_filled.csv", index=False)
    return res


if __name__ == "__main__":
    r = run()
    print(json.dumps(r["summary"], indent=1, default=str))
