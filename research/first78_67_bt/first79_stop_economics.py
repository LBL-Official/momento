"""FIRST79 V2: why does the owner B32/B34 stop (-1.03c net per filled trade, proxy) lose to holding
(+0.18c)? Decomposition, stopped-then-won analysis, confidence intervals and conservative / base /
favorable proxy bounds. PROXY_NOT_EXACT: 1-minute bars; nothing here is a backtest of the live engine.
Run with a python that has pandas (e.g. /Users/user/Projects/kalshi-desk/.venv/bin/python3)."""
import json
import os

import numpy as np
import pandas as pd

import first79_study as S

OUT = os.path.join(S.OUT, "stop_economics")
os.makedirs(OUT, exist_ok=True)
RNG = np.random.default_rng(79)


def boot(x, n=4000):
    x = np.asarray(x, dtype=float)
    if len(x) < 2:
        return [None, None], None
    m = np.array([RNG.choice(x, len(x)).mean() for _ in range(n)])
    return [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))], float(x.std(ddof=1) / np.sqrt(len(x)))


def run(mode):
    S.set_mode(mode)
    df = pd.concat([S.study("NBA"), S.study("NCAAB")], ignore_index=True)
    df["mode"] = mode
    return df


def block(f):
    """Economics of one cohort of FILLED trades (frame f)."""
    n = len(f)
    if n == 0:
        return {"N": 0}
    hold_ci, hold_se = boot(f.hold_net)
    stop_ci, stop_se = boot(f.v2_net)
    st = f[f.owner_stop_hit]
    win = f[f.win_if_hold]
    lose = f[~f.win_if_hold]
    fa = f.fill_price.map(lambda p: S.fee(p, 1, S.MAKER))
    out = dict(
        N=int(n),
        entry_price_distribution={int(k): int(v) for k, v in f.fill_price.value_counts().sort_index().items()},
        terminal_win_rate=float(f.win_if_hold.mean()),
        stop_rate=float(f.owner_stop_hit.mean()),
        mean_winner_gross_hold=float(win.hold_net.add(fa[win.index]).mean()) if len(win) else None,
        mean_stopped_trade_gross=float(st.v2_gross.mean()) if len(st) else None,
        mean_nonstopped_gross=float(f[~f.owner_stop_hit].v2_gross.mean()) if (~f.owner_stop_hit).any() else None,
        entry_fee_drag_c=float(fa.mean()),
        total_fee_drag_stop_c=float((f.v2_gross - f.v2_net).mean()),
        hold_gross_ev=float((f.hold_net + fa).mean()),
        hold_net_ev=float(f.hold_net.mean()), hold_ci95=hold_ci, hold_se=hold_se,
        stop_gross_ev=float(f.v2_gross.mean()),
        stop_net_ev=float(f.v2_net.mean()), stop_ci95=stop_ci, stop_se=stop_se,
        ev_difference=float(f.v2_net.mean() - f.hold_net.mean()),
        b75_exits=int(f.b75.sum()),
        catastrophe_assumption="B bid >= 75 before pairing -> exit A at min(A bid, 25) as a taker (7% fee); in the 1-minute proxy "
        "a transient B75 inside a bar is invisible in base mode",
    )
    # paired-difference CI (same trades, stop minus hold)
    d = (f.v2_net - f.hold_net)
    out["ev_difference_ci95"], out["ev_difference_se"] = boot(d)
    return out


def decompose(f):
    """Exact decomposition of mean(v2_net - hold_net) per filled trade."""
    n = len(f)
    st = f[f.owner_stop_hit | f.stopped]
    st = st[st.kind != "HOLD"]
    fa = f.fill_price.map(lambda p: S.fee(p, 1, S.MAKER))
    hold_gross = f.hold_net + fa
    gross_eff = (f.v2_gross - hold_gross)  # per trade (0 where not stopped)
    fee_eff = (f.v2_gross - f.v2_net) - fa  # extra fee vs hold (second leg / taker)
    won = f.win_if_hold
    parts = {}
    parts["winners_stopped_before_recovery"] = float(gross_eff[won].sum() / n)
    parts["losers_saved_by_stop"] = float(gross_eff[~won].sum() / n)
    parts["second_leg_fee_increase"] = float(-fee_eff.sum() / n)
    parts["TOTAL"] = float(sum(parts.values()))
    parts["check_vs_direct"] = float((f.v2_net - f.hold_net).mean())
    # inside the winners-stopped loss: price paid above the trigger, and kinds
    paired = f[f.kind == "PAIRED"]
    if len(paired):
        parts["paired_stops"] = dict(
            N=int(len(paired)), mean_B_price_paid=float(paired.pB.mean()), mean_trigger=float(paired.thr.mean()),
            mean_slippage_above_trigger_c=float((paired.pB - paired.thr).mean()),
            slippage_cost_per_filled_trade_c=float(-(paired.pB - paired.thr).sum() / n),
            of_which_A_winners=int(paired.win_if_hold.sum()), of_which_A_losers=int((~paired.win_if_hold).sum()),
            mean_locked_loss_gross=float(paired.v2_gross.mean()),
        )
    kinds = f[f.owner_stop_hit | f.stopped].kind.value_counts().to_dict()
    parts["stopped_trades_by_kind"] = kinds
    parts["unpaired_hold_after_stop"] = dict(N=int((f.kind == "STOPPED_UNPAIRED_HOLD").sum()))
    return parts


def stop_then_win(f):
    st = f[f.stopped]
    res = {}

    def one(g):
        if len(g) == 0:
            return {"N_filled": 0}
        s = g[g.stopped]
        w = g[g.win_if_hold]
        l = g[~g.win_if_hold]
        return dict(N_filled=int(len(g)), N_stopped=int(len(s)), stop_rate=float(g.stopped.mean()),
                    P_win_given_stop=float(s.win_if_hold.mean()) if len(s) else None,
                    P_stop_given_win=float(w.stopped.mean()) if len(w) else None,
                    P_stop_given_loss=float(l.stopped.mean()) if len(l) else None,
                    base_win_rate=float(g.win_if_hold.mean()))

    res["all"] = one(f)
    res["by_lane"] = {f"{k[0]}/{k[1]}": one(g) for k, g in f.groupby(["sport", "lane"])}
    res["by_entry_price"] = {int(k): one(g) for k, g in f.groupby("fill_price")}
    res["by_bucket"] = {("B34(LOW 77-78)" if k == "LOW" else "B32(HIGH 79-83)"): one(g) for k, g in f.groupby("bucket")}
    return res


def main():
    full = {m: run(m) for m in ("conservative", "base", "favorable")}
    for m, d in full.items():
        d.to_csv(f"{OUT}/proxy_trades_{m}.csv", index=False)
    base = full["base"]
    inwin = base[base.status != "OUTSIDE_WINDOW_CONSUMED"]
    fl = inwin[inwin.status == "FILLED"].copy()
    fl["owner_stop_hit"] = fl.owner_stop_hit.astype(bool)
    fl["stopped"] = fl.stopped.astype(bool)
    fl["win_if_hold"] = fl.win_if_hold.astype(bool)
    res = {
        "label": "PROXY_NOT_EXACT",
        "sample_period": [str(base.date.min()), str(base.date.max())],
        "total_signals_incl_outside_window": int(len(base)),
        "total_signals_in_window": int(len(inwin)),
        "total_filled_proxy_trades": int(len(fl)),
    }
    cohorts = {"combined_NBA_NCAAB": fl, "NBA_combined": fl[fl.sport == "NBA"], "NBA_Q2": fl[(fl.sport == "NBA") & (fl.lane == "Q2")],
               "NBA_Q3": fl[(fl.sport == "NBA") & (fl.lane == "Q3")], "NCAAB_combined": fl[fl.sport == "NCAAB"]}
    for k in sorted(fl[fl.sport == "NCAAB"].lane.dropna().unique()):
        cohorts[f"NCAAB_{k}"] = fl[(fl.sport == "NCAAB") & (fl.lane == k)]
    res["cohorts"] = {k: block(v) for k, v in cohorts.items()}
    res["decomposition_hold_to_stop"] = {k: decompose(v) for k, v in cohorts.items() if len(v)}
    res["stopped_then_won"] = stop_then_win(fl)
    # per-signal EV (fills are a lower bound): unfilled signals earn 0
    res["per_signal_ev"] = {"hold": float(fl.hold_net.sum() / len(inwin)), "stop": float(fl.v2_net.sum() / len(inwin))}
    # sensitivity
    sens = {}
    for m, d in full.items():
        iw = d[d.status != "OUTSIDE_WINDOW_CONSUMED"]
        f = iw[iw.status == "FILLED"]
        ci_s, _ = boot(f.v2_net)
        ci_h, _ = boot(f.hold_net)
        dci, dse = boot(f.v2_net - f.hold_net)
        sens[m] = dict(ev_difference=float((f.v2_net - f.hold_net).mean()), ev_difference_ci95=dci, ev_difference_se=dse,
                       transient_trigger_share=float(f.stopped.astype(bool).mean()), N_signals=int(len(iw)), N_filled=int(len(f)), stop_rate=float(f.stopped.astype(bool).mean()),
                       hold_net_ev=float(f.hold_net.mean()), hold_ci95=ci_h, stop_net_ev=float(f.v2_net.mean()), stop_ci95=ci_s,
                       b75=int(f.b75.astype(bool).sum()), P_win_given_stop=float(f[f.stopped.astype(bool)].win_if_hold.mean()),
                       per_signal_stop=float(f.v2_net.sum() / len(iw)))
    res["sensitivity"] = sens
    res["sensitivity_definitions"] = {
        "conservative": "fill only if the ask LOW is strictly below our bid; a stop triggers on the bar's B bid HIGH (a transient touch counts); hedge price chases the B bid HIGH; B75 on the bar's B bid HIGH; exit sells at the A bid LOW",
        "base": "as the study: fill if ask LOW <= bid; triggers/hedge/B75 on closes; exit at the A bid close",
        "favorable": "also fills when the bid LOW dips under our price (level consumed); a stop needs the bar's B bid LOW >= trigger (sustained); hedge joins the B bid LOW; B75 on the B bid LOW",
    }
    json.dump(res, open(f"{OUT}/stop_economics.json", "w"), indent=1, default=str)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
