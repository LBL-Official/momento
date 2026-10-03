"""Nov 15 - Apr 1: B9-B12 at 6% + other buckets at 4%, each filled at ~70% (random / adverse / favorable), alone and combined on one bankroll.
Maker fees both ways (ceil to cent per order), stake resized every 10 completions, 7 slots, start $20,000."""
import math, numpy as np, pandas as pd
src = open("sizing_epoch_maker.py").read().split("def run(")[0]
exec(src)
def run2(df, af, ao, mode="assumed", batch=10, start=START):
    cash = start; balance = start; open_ = []; done = 0; taken = skipped = 0; eq_pts = []; conc = []; fees = 0.0; tk = {True: 0, False: 0}
    for r in df.itertuples():
        a = af if r.f else ao
        if a <= 0: continue
        t0 = r.signal_ts
        due = sorted([o for o in open_ if o[0] <= t0], key=lambda o: o[0]); open_ = [o for o in open_ if o[0] > t0]
        for i, o in enumerate(due):
            cash += o[1]; done += 1
            if done % batch == 0: balance = cash + sum(p[2] for p in due[i+1:]) + sum(p[2] for p in open_)
        stop = r.outcome == "STOP"
        if mode == "assumed": e = 0.78; x = 0.67 if stop else r.settle_cents / 100.0
        else: e = r.entry_bid / 100.0; x = r.stop_close / 100.0 if stop else r.settle_cents / 100.0
        n = int(np.floor(a * balance / e)); fi = ofee(n, e) if n else 0.0
        while n and n * e + fi > cash: n -= 1; fi = ofee(n, e) if n else 0.0
        if len(open_) >= SLOTS or n < 1: skipped += 1; continue
        fo = ofee(n, x) if stop else 0.0
        cash -= n * e + fi; open_.append((r.exit_ts, n * x - fo, n * e + fi)); taken += 1; conc.append(len(open_)); fees += fi + fo; tk[bool(r.f)] += 1
        eq_pts.append(cash + sum(p[2] for p in open_))
    for o in sorted(open_, key=lambda o: o[0]): cash += o[1]
    eq = np.array([start] + eq_pts + [cash]); dd = ((np.maximum.accumulate(eq) - eq) / np.maximum.accumulate(eq)).max()
    return dict(final=cash, dd=dd, taken=taken, skipped=skipped, maxc=max(conc) if conc else 0, avgc=np.mean(conc) if conc else 0, tf=tk[True], to=tk[False])
dt = pd.to_datetime(d.game_date)
W = d[(dt >= "2025-11-15") & (dt <= "2026-04-01")].copy()
W["win"] = (W.outcome != "STOP") & (W.settle_cents > 78)
out = []
def P(s=""): out.append(s); print(s)
nf, no = int(W.f.sum()), int((~W.f).sum())
P("# Nov 15 - Apr 1: B9-B12 at 6% + other buckets at 4%, ~70% fills\n")
P(f"Window trades: B9-B12 {nf}, other buckets {no}, total {nf+no}. At 70%: about {0.7*nf:.0f} + {0.7*no:.0f} = {0.7*(nf+no):.0f} trades taken.\n")
P("Per-contract net EV with maker fees if every in-window trade were taken (1,538-contract orders):")
def evc(sub, mode):
    v = []
    for r in sub.itertuples():
        stop = r.outcome == "STOP"
        if mode == "assumed": e = .78; x = .67 if stop else r.settle_cents / 100
        else: e = r.entry_bid / 100; x = r.stop_close / 100 if stop else r.settle_cents / 100
        n = 1538; v.append(((x - e) * n - ofee(n, e) - (ofee(n, x) if stop else 0)) / n * 100)
    return np.mean(v)
for lab, sub in (("B9-B12", W[W.f]), ("other buckets", W[~W.f]), ("all", W)):
    P(f"- {lab}: n={len(sub)}, win {100*sub.win.mean():.1f}%, EV assumed {evc(sub,'assumed'):+.2f}c, observed {evc(sub,'obs'):+.2f}c")
P("")
cfg = {"B9-B12 only @6%": (.06, 0.0), "Other buckets only @4%": (0.0, .04), "COMBINED 6% / 4%": (.06, .04)}
scen = (("random 70%", .7, .7), ("adverse 60/80", .6, .8), ("favorable 80/60", .8, .6))
res = {}
for mode, mn in (("assumed", "78 in / 67 out (assumed)"), ("obs", "observed candle fills")):
    P(f"## {mn}, maker fees\n")
    P("| portfolio | fill scenario | trades taken (median) | median final $ | 5th - 95th pct | median return | median max DD | 95th pct max DD | P(finish < $20k) | skipped by slot cap (median) |\n|---|---|---|---|---|---|---|---|---|---|")
    for pn, (af, ao) in cfg.items():
        for sn, pw, pl in scen:
            fin, dd, tk, sk = [], [], [], []
            for _ in range(1500):
                keep = rng.random(len(W)) < np.where(W.win.values, pw, pl)
                sub = W[keep].sort_values("signal_ts").reset_index(drop=True)
                r = run2(sub, af, ao, mode); fin.append(r["final"]); dd.append(r["dd"]); tk.append(r["taken"]); sk.append(r["skipped"])
            fin, dd = np.array(fin), np.array(dd); res[(mode, pn, sn)] = fin
            P(f"| {pn} | {sn} | {np.median(tk):.0f} | {np.median(fin):,.0f} | {np.quantile(fin,.05):,.0f} - {np.quantile(fin,.95):,.0f} | {100*(np.median(fin)/START-1):+.0f}% | {100*np.median(dd):.1f}% | {100*np.quantile(dd,.95):.1f}% | {100*np.mean(fin<START):.1f}% | {np.median(sk):.0f} |")
    P("")
P("## All in-window trades taken (100%), same sizing\n")
P("| portfolio | assumed return / max DD | observed return / max DD | trades | skipped |\n|---|---|---|---|---|")
for pn, (af, ao) in cfg.items():
    a = run2(W.sort_values("signal_ts").reset_index(drop=True), af, ao, "assumed"); o = run2(W.sort_values("signal_ts").reset_index(drop=True), af, ao, "obs")
    P(f"| {pn} | {100*(a['final']/START-1):+.1f}% / {100*a['dd']:.1f}% | {100*(o['final']/START-1):+.1f}% / {100*o['dd']:.1f}% | {a['taken']} (B9-12 {a['tf']}, other {a['to']}) | {a['skipped']} |")
P("\n## Does adding the 4% 'other' sleeve help? (same random draws not paired; difference of medians, observed fills)\n")
for sn, _, _ in scen:
    c = np.median(res[("obs", "COMBINED 6% / 4%", sn)]); b = np.median(res[("obs", "B9-B12 only @6%", sn)]); P(f"- {sn}: combined ${c:,.0f} vs B9-B12 only ${b:,.0f}  (diff {c-b:+,.0f})")
open("report_window_fill_combined.md", "w").write("\n".join(out))
