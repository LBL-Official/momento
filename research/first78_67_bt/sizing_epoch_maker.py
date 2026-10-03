"""B9-B12 only, 6% stake of the balance resized every 10 completions, max 7 open, MAKER fees on entry and on stop exits.
Fee per order = ceil_to_cent(0.0175 * C * p * (1-p)) (Kalshi quadratic_with_maker_fees, KXNBAGAME multiplier 1, research/vital/bots/nba-001/FEES.md).
Sizing: contracts = floor(6% * balance / entry price) (principal); entry fee is extra, as in the project's reference unit (1538 @78: debit $1,204.26).
Win held to settlement: no exit fee. Stop: sold as maker at the stop price (assumed 67c) or at the stop-bar close (observed layer)."""
import math, numpy as np, pandas as pd
exec(open("sizing_sim.py").read().split("pol = {")[0])
ob = pd.concat([pd.read_csv("trades.csv"), pd.read_csv("trades_ncaab_all.csv")])[["ticker", "entry_bid", "stop_close"]].drop_duplicates("ticker")
d = d.merge(ob, on="ticker"); d["f"] = d.S.between(9, 12); d = d.sort_values("signal_ts").reset_index(drop=True)
def ofee(C, p): return math.ceil(0.0175 * C * p * (1 - p) * 100 - 1e-9) / 100.0
def run(df, alloc=0.06, only_f=True, mode="assumed", batch=10, start=START, track=False):
    cash = start; balance = start; open_ = []; done = 0; taken = skipped = 0; eq_pts = []; stakes = []; conc = []; fees = 0.0; epochs = [(0, start)]
    for r in df.itertuples():
        if only_f and not r.f: continue
        t0 = r.signal_ts
        due = sorted([o for o in open_ if o[0] <= t0], key=lambda o: o[0]); open_ = [o for o in open_ if o[0] > t0]
        for i, o in enumerate(due):
            cash += o[1]; done += 1
            if done % batch == 0:
                balance = cash + sum(p[2] for p in due[i+1:]) + sum(p[2] for p in open_); epochs.append((done, balance))
        stop = r.outcome == "STOP"
        if mode == "assumed": e = 0.78; x = 0.67 if stop else r.settle_cents / 100.0
        else: e = r.entry_bid / 100.0; x = r.stop_close / 100.0 if stop else r.settle_cents / 100.0
        n = int(np.floor(alloc * balance / e)); fi = ofee(n, e) if n else 0.0
        while n and n * e + fi > cash: n -= 1; fi = ofee(n, e) if n else 0.0
        if len(open_) >= SLOTS or n < 1: skipped += 1; continue
        fo = ofee(n, x) if stop else 0.0
        cost = n * e + fi; cash -= cost; open_.append((r.exit_ts, n * x - fo, cost)); taken += 1; stakes.append(n * e); conc.append(len(open_)); fees += fi + fo
        eq_pts.append(cash + sum(p[2] for p in open_))
    for o in sorted(open_, key=lambda o: o[0]): cash += o[1]
    eq = np.array([start] + eq_pts + [cash]); dd = ((np.maximum.accumulate(eq) - eq) / np.maximum.accumulate(eq)).max()
    return dict(final=cash, ret=cash / start - 1, dd=dd, taken=taken, skipped=skipped, avg_stake=np.mean(stakes), max_conc=max(conc), fees=fees, epochs=epochs)
out = []
def P(s=""): out.append(s); print(s)
P("# B9-B12, 6% stake, resize every 10 completions, MAKER fees on entry and on stop exits\n")
C = 1538
fi, fo = ofee(C, .78), ofee(C, .67)
P(f"Reference unit {C} contracts (principal ${C*.78:,.2f}): entry maker fee ${fi:.2f}, stop exit maker fee ${fo:.2f}. Win held to settlement = +${C*.22 - fi:,.2f} net (gross +${C*.22:,.2f}); stop = -${C*.11 + fi + fo:,.2f} net (gross -${C*.11:,.2f}). Debit at entry ${C*.78+fi:,.2f}.")
P(f"Per contract at this size: entry fee {100*fi/C:.2f}c, stop exit fee {100*fo/C:.2f}c, so win +{22-100*fi/C:.2f}c / stop -{11+100*(fi+fo)/C:.2f}c.\n")
a = run(d); o = run(d, mode="obs")
P("| fill assumption (maker fees both ways) | final $ | return | max DD | trades | total fees paid $ | avg stake $ | max concurrent |\n|---|---|---|---|---|---|---|---|")
for nm, r in (("Assumed: 78 in, 67 out (no slippage)", a), ("Observed candle: signal bid in, stop-bar close out", o)):
    P(f"| {nm} | {r['final']:,.0f} | {100*r['ret']:+.1f}% | {100*r['dd']:.1f}% | {r['taken']} | {r['fees']:,.0f} | {r['avg_stake']:,.0f} | {r['max_conc']} |")
P("\nBy sample (restarted at $20,000):")
for lab, sub in (("RESEARCH (to 2026-01-31)", d[d['sample'] == 'RESEARCH']), ("OOS (from 2026-02-01)", d[d['sample'] == 'OOS'])):
    x, y = run(sub), run(sub, mode="obs"); P(f"- {lab}, {x['taken']} trades: assumed {100*x['ret']:+.1f}% (DD {100*x['dd']:.1f}%), observed {100*y['ret']:+.1f}% (DD {100*y['dd']:.1f}%)")
u = run(d, only_f=False); uo = run(d, only_f=False, mode="obs")
P(f"- Reference, no bucket filter ({u['taken']} trades): assumed {100*u['ret']:+.1f}% (DD {100*u['dd']:.1f}%), observed {100*uo['ret']:+.1f}% (DD {100*uo['dd']:.1f}%)")
# per-contract EV
for lab, mode in (("assumed", "assumed"), ("observed", "obs")):
    ev = []
    for r in d[d.f].itertuples():
        stop = r.outcome == "STOP"
        if mode == "assumed": e = .78; x = .67 if stop else r.settle_cents / 100
        else: e = r.entry_bid / 100; x = r.stop_close / 100 if stop else r.settle_cents / 100
        n = 1538; ev.append(((x - e) * n - ofee(n, e) - (ofee(n, x) if stop else 0)) / n * 100)
    P(f"- Per-contract net EV, B9-B12, 1,538-contract orders, {lab} fills with maker fees: {np.mean(ev):+.2f}c (gross assumed {np.mean([(-11.0 if r.outcome=='STOP' else r.settle_cents-78.0) for r in d[d.f].itertuples()]):+.2f}c)")
P("\n## Balance at each resize, maker fees\n"); P("| completed trades | assumed-fill balance $ | next stake $ | observed-fill balance $ |\n|---|---|---|---|")
ea, eo = dict(a["epochs"]), dict(o["epochs"])
for k in sorted(ea):
    if k % 50 == 0 or k in (10, 310): P(f"| {k} | {ea[k]:,.0f} | {0.06*ea[k]:,.0f} | {eo.get(k, float('nan')):,.0f} |")
weeks = sorted(d.week.unique()); wk = {w: d[d.week == w] for w in weeks}
def boot(mode, n=1500):
    fin, dds = [], []
    for _ in range(n):
        parts = []
        for k, w in enumerate(rng.choice(len(weeks), len(weeks))):
            g = wk[weeks[w]].copy(); sh = k * 7 * 86400 - pd.Timestamp(weeks[w]).timestamp(); g["signal_ts"] += sh; g["exit_ts"] += sh; parts.append(g)
        r = run(pd.concat(parts).sort_values("signal_ts").reset_index(drop=True), mode=mode); fin.append(r["final"]); dds.append(r["dd"])
    return np.array(fin), np.array(dds)
P("\n## Week-block bootstrap (1,500 paths)\n"); P("| fills | median final $ | 5th - 95th pct | P(final < $20,000) | median max DD | 95th pct max DD | P(DD > 10%) | P(DD > 15%) |\n|---|---|---|---|---|---|---|---|")
for nm, mode in (("Assumed", "assumed"), ("Observed", "obs")):
    f, dd = boot(mode); P(f"| {nm} | {np.median(f):,.0f} | {np.quantile(f,.05):,.0f} - {np.quantile(f,.95):,.0f} | {100*np.mean(f<START):.1f}% | {100*np.median(dd):.1f}% | {100*np.quantile(dd,.95):.1f}% | {100*np.mean(dd>.10):.1f}% | {100*np.mean(dd>.15):.1f}% |")
open("report_sizing_epoch_maker.md", "w").write("\n".join(out))
