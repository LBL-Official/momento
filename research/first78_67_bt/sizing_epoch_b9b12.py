"""B9-B12 only; stake = 6% of the balance snapshotted at each 10th completed trade (start $20,000); max 7 open; open positions keep entered size.
Gross: buy 78c, win +22c, stop -11c, no fees.  Observed: entry at signal bid close, stop-bar close, 0.0175*p*(1-p) fees."""
import numpy as np, pandas as pd
exec(open("sizing_sim.py").read().split("pol = {")[0])
ob = pd.concat([pd.read_csv("trades.csv"), pd.read_csv("trades_ncaab_all.csv")])[["ticker", "entry_bid", "stop_close"]].drop_duplicates("ticker")
d = d.merge(ob, on="ticker"); d["f"] = d.S.between(9, 12); d = d.sort_values("signal_ts").reset_index(drop=True)
fee = lambda p: 0.0175 * p * (1 - p)
def run(df, alloc=0.06, only_f=True, mode="gross", batch=10, start=START, ts="signal_ts", ex="exit_ts", log=False):
    cash = start; balance = start; open_ = []; done = 0; taken = skipped = 0; eq_pts = []; epochs = [(0, start)]; stakes = []; conc = []
    for r in df.itertuples():
        if only_f and not r.f: continue
        t0 = getattr(r, ts)
        # process completions up to t0 in time order
        due = sorted([o for o in open_ if o[0] <= t0], key=lambda o: o[0]); open_ = [o for o in open_ if o[0] > t0]
        for o in due:
            cash += o[1]; done += 1
            if done % batch == 0:
                balance = cash + sum(p[2] for p in open_) + sum(p[2] for p in due[due.index(o)+1:]) if False else None
                # equity snapshot = cash + cost basis of everything still open (incl. later 'due' not yet processed)
                rest = [p for p in due if p[0] > o[0]] + open_
                balance = cash + sum(p[2] for p in rest); epochs.append((done, balance))
        if mode == "gross": e, x, fi, fo = 0.78, (0.67 if r.outcome == "STOP" else r.settle_cents / 100.0), 0.0, 0.0
        else:
            e = r.entry_bid / 100.0; x = r.stop_close / 100.0 if r.outcome == "STOP" else r.settle_cents / 100.0; fi = fee(e); fo = fee(x) if r.outcome == "STOP" else 0.0
        unit = e + fi; n = int(np.floor(alloc * balance / unit)); n = min(n, int(np.floor(cash / unit)))
        if len(open_) >= SLOTS or n < 1: skipped += 1; continue
        cost = n * unit; cash -= cost; open_.append((getattr(r, ex), n * (x - fo), cost)); taken += 1; stakes.append(cost); conc.append(len(open_))
        eq_pts.append(cash + sum(p[2] for p in open_))
    for o in sorted(open_, key=lambda o: o[0]): cash += o[1]; done += 1
    eq = np.array([start] + eq_pts + [cash]); dd = ((np.maximum.accumulate(eq) - eq) / np.maximum.accumulate(eq)).max()
    return dict(final=cash, ret=cash / start - 1, dd=dd, taken=taken, skipped=skipped, avg_stake=np.mean(stakes), avg_conc=np.mean(conc), max_conc=max(conc), epochs=epochs)
out = []
def P(s=""): out.append(s); print(s)
P("# B9-B12 only, 6% stake, resized every 10 completed trades, max 7 open\n")
P("Reference unit: stake $1,200 (6% of $20,000) = 1,538 contracts at 78c; win +22c = +$338.4 (+1.69% of bankroll), stop -11c = -$169.2 (-0.85% of bankroll), gross. Per the project's own fee model the net win/stop are +$333.7 / -$179.8.\n")
rg = run(d); ro = run(d, mode="obs")
P("| model | final $ | return | max DD | trades taken | skipped (7-slot cap) | avg stake $ | avg / max concurrent |\n|---|---|---|---|---|---|---|---|")
for nm, r in (("Gross (78 in, 67 stop, no fees)", rg), ("Observed candle fills + fees", ro)):
    P(f"| {nm} | {r['final']:,.0f} | {100*r['ret']:+.1f}% | {100*r['dd']:.1f}% | {r['taken']} | {r['skipped']} | {r['avg_stake']:,.0f} | {r['avg_conc']:.1f} / {r['max_conc']} |")
for lab, sub in (("RESEARCH (to 2026-01-31)", d[d["sample"] == "RESEARCH"]), ("OOS (from 2026-02-01)", d[d["sample"] == "OOS"])):
    a, b = run(sub), run(sub, mode="obs"); P(f"- {lab}, restarted at $20,000: gross {100*a['ret']:+.1f}% (max DD {100*a['dd']:.1f}%), observed {100*b['ret']:+.1f}% (max DD {100*b['dd']:.1f}%), trades {a['taken']}")
u = run(d, only_f=False); uo = run(d, only_f=False, mode="obs")
P(f"- Reference, same rule on ALL buckets (no filter): gross {100*u['ret']:+.1f}% (DD {100*u['dd']:.1f}%, skipped {u['skipped']}), observed {100*uo['ret']:+.1f}% (DD {100*uo['dd']:.1f}%, skipped {uo['skipped']})")
P("\n## Balance at each resize (every 10 completed trades), B9-B12 only\n")
P("| completed trades | gross balance $ | next stake $ (6%) | observed-fill balance $ |\n|---|---|---|---|")
eg = dict(rg["epochs"]); eo = dict(ro["epochs"])
for k in sorted(eg):
    P(f"| {k} | {eg[k]:,.0f} | {0.06*eg[k]:,.0f} | {eo.get(k, float('nan')):,.0f} |")
# week-block bootstrap
weeks = sorted(d.week.unique()); wk = {w: d[d.week == w] for w in weeks}
def boot(mode, n=1500):
    fin, dds = [], []
    for _ in range(n):
        parts = []
        for k, w in enumerate(rng.choice(len(weeks), len(weeks))):
            g = wk[weeks[w]].copy(); sh = k * 7 * 86400 - pd.Timestamp(weeks[w]).timestamp()
            g["signal_ts"] += sh; g["exit_ts"] += sh; parts.append(g)
        r = run(pd.concat(parts).sort_values("signal_ts").reset_index(drop=True), mode=mode); fin.append(r["final"]); dds.append(r["dd"])
    return np.array(fin), np.array(dds)
P("\n## Week-block bootstrap (34 weeks resampled with replacement, 1,500 paths)\n")
P("| model | median final $ | 5th pct | 95th pct | P(final < $20,000) | median max DD | 95th pct max DD | P(max DD > 10%) | P(max DD > 15%) |\n|---|---|---|---|---|---|---|---|---|")
for nm, mode in (("Gross", "gross"), ("Observed + fees", "obs")):
    f, dd = boot(mode)
    P(f"| {nm} | {np.median(f):,.0f} | {np.quantile(f,.05):,.0f} | {np.quantile(f,.95):,.0f} | {100*np.mean(f<START):.1f}% | {100*np.median(dd):.1f}% | {100*np.quantile(dd,.95):.1f}% | {100*np.mean(dd>.10):.1f}% | {100*np.mean(dd>.15):.1f}% |")
open("report_sizing_epoch_b9b12.md", "w").write("\n".join(out))
