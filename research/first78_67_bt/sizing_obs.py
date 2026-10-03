"""Same sizing sim on observed-candle fills + fees (entry at signal bid close, stop at stop-bar close, 0.0175*p*(1-p) per contract per matched order)."""
import numpy as np, pandas as pd
exec(open("sizing_sim.py").read().split("pol = {")[0])   # reuse data prep (d, START, SLOTS)
ob = pd.concat([pd.read_csv("trades.csv"), pd.read_csv("trades_ncaab_all.csv")])[["ticker", "entry_bid", "stop_close"]].drop_duplicates("ticker")
d = d.merge(ob, on="ticker"); d["f"] = d.S.between(9, 12)
fee = lambda p: 0.0175 * p * (1 - p)
d["e"] = d.entry_bid / 100.0; d["x"] = np.where(d.outcome == "STOP", d.stop_close / 100.0, d.settle_cents / 100.0)
d["fin"] = fee(d.e); d["fout"] = np.where(d.outcome == "STOP", fee(d.x), 0.0)
def sim(df, af, ao, mode="cost"):
    cash = START; open_ = []; taken = 0; eqp = []
    for r in df.itertuples():
        keep = []
        for o in open_:
            if o[0] <= r.signal_ts: cash += o[1]
            else: keep.append(o)
        open_ = keep; eq = cash + sum(o[2] for o in open_); eqp.append(eq)
        a = af if r.f else ao
        if a <= 0: continue
        unit = r.e + r.fin
        n = int(np.floor(a * eq / unit)) if mode == "cost" else int(np.floor(a * eq / (unit - (r.x - r.fout))))
        n = min(n, int(np.floor(cash / unit)))
        if len(open_) >= SLOTS or n < 1: continue
        cost = n * unit; cash -= cost; open_.append((r.exit_ts, n * (r.x - r.fout), cost)); taken += 1
    for o in open_: cash += o[1]
    eqp = np.array(eqp + [cash]); dd = ((np.maximum.accumulate(eqp) - eqp) / np.maximum.accumulate(eqp)).max()
    return cash, dd, taken
pol = {"6% all": (.06, .06), "5% all": (.05, .05), "4% all": (.04, .04), "6% B9-12 / 4% other (proposal)": (.06, .04), "6% B9-12 only": (.06, 0.0), "unfiltered 0.5%": (.005, .005)}
print("Observed-candle fills + fees, convention A (percent of equity spent on entry), start $20,000, 7 slots\n")
print("| policy | final $ | return | max DD | RESEARCH ret | OOS ret |\n|---|---|---|---|---|---|")
for k, (a, b) in pol.items():
    c, dd, n = sim(d, a, b); c1, _, _ = sim(d[d["sample"] == "RESEARCH"], a, b); c2, _, _ = sim(d[d["sample"] == "OOS"], a, b)
    print(f"| {k} | {c:,.0f} | {100*(c/START-1):+.1f}% | {100*dd:.1f}% | {100*(c1/START-1):+.1f}% | {100*(c2/START-1):+.1f}% |")
x = d.assign(net=(d.x - d.fout) - (d.e + d.fin))
print("\nper-contract net (c): B9-12 %.2f (n=%d), other %.2f (n=%d), all %.2f" % (100*x[x.f].net.mean(), x.f.sum(), 100*x[~x.f].net.mean(), (~x.f).sum(), 100*x.net.mean()))
