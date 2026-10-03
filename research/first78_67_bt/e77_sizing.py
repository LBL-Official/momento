"""Entry-77 sizing: 6% stake (B9-B12) [+ optional 4% others], resized every 10 completions, 7 slots, maker fees on entry and stop exits, start $20,000."""
import math, numpy as np, pandas as pd
rng = np.random.default_rng(20261002); START, SLOTS = 20000.0, 7
d = pd.read_csv("e77_trades_lead3.csv")
mk = pd.concat([pd.read_parquet("/Users/user/Desktop/Momento/Backtesting Suite/Data/NBA/2025-2026/warehouse/normalized/nba/markets/markets.parquet"),
                pd.read_parquet("/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab/markets/markets.parquet")]).set_index("ticker")
d["settle_ts"] = pd.to_datetime(mk.loc[d.ticker, "settlement_time"].values, utc=True).astype("int64") // 10**9
d["exit_ts"] = np.where(d.outcome == "STOP", d.signal_ts + d.stop_minutes_after * 60, d.settle_ts)
d = d.sort_values("signal_ts").reset_index(drop=True); d["win"] = d.ev > 0
def ofee(C, p): return math.ceil(0.0175 * C * p * (1 - p) * 100 - 1e-9) / 100.0
def run(df, af, ao, mode="assumed", batch=10, start=START):
    cash = start; balance = start; open_ = []; done = 0; taken = skipped = 0; eq_pts = []; conc = []; fees = 0.0
    for r in df.itertuples():
        a = af if r.f else ao
        if a <= 0: continue
        due = sorted([o for o in open_ if o[0] <= r.signal_ts], key=lambda o: o[0]); open_ = [o for o in open_ if o[0] > r.signal_ts]
        for i, o in enumerate(due):
            cash += o[1]; done += 1
            if done % batch == 0: balance = cash + sum(p[2] for p in due[i+1:]) + sum(p[2] for p in open_)
        stop = r.outcome == "STOP"
        if mode == "assumed": e = 0.77; x = 0.67 if stop else r.settle_cents / 100.0
        else: e = r.entry_bid / 100.0; x = r.stop_close / 100.0 if stop else r.settle_cents / 100.0
        n = int(np.floor(a * balance / e)); fi = ofee(n, e) if n else 0.0
        while n and n * e + fi > cash: n -= 1; fi = ofee(n, e) if n else 0.0
        if len(open_) >= SLOTS or n < 1: skipped += 1; continue
        fo = ofee(n, x) if stop else 0.0
        cash -= n * e + fi; open_.append((r.exit_ts, n * x - fo, n * e + fi)); taken += 1; conc.append(len(open_)); fees += fi + fo
        eq_pts.append(cash + sum(p[2] for p in open_))
    for o in sorted(open_, key=lambda o: o[0]): cash += o[1]
    eq = np.array([start] + eq_pts + [cash]); dd = ((np.maximum.accumulate(eq) - eq) / np.maximum.accumulate(eq)).max()
    return dict(final=cash, dd=dd, taken=taken, skipped=skipped, maxc=max(conc) if conc else 0)
out = []
def P(s=""): out.append(s); print(s)
P("# Entry 77c: sizing with maker fees (6% stake resized every 10 completions)\n")
C = 1578
P(f"Reference unit: 6% of $20,000 = $1,200 -> {int(1200/.77)} contracts at 77c. Win +23c = +${int(1200/.77)*.23:,.2f} gross, stop -10c = -${int(1200/.77)*.10:,.2f} gross (-0.78% of bankroll). Entry fee ${ofee(int(1200/.77),.77):.2f}, stop-exit fee ${ofee(int(1200/.77),.67):.2f}.\n")
P("## Full season, all in-sample trades taken\n")
P("| portfolio | assumed fills return / max DD | observed fills return / max DD | trades |\n|---|---|---|---|")
for nm, (af, ao) in (("B9-B12 only @6%", (.06, 0)), ("Other buckets only @4%", (0, .04)), ("Combined 6% / 4%", (.06, .04)), ("Unfiltered @6%", (.06, .06))):
    a, o = run(d, af, ao), run(d, af, ao, "obs"); P(f"| {nm} | {100*(a['final']/START-1):+.1f}% / {100*a['dd']:.1f}% | {100*(o['final']/START-1):+.1f}% / {100*o['dd']:.1f}% | {a['taken']} (skipped {a['skipped']}, max concurrent {a['maxc']}) |")
for lab, sub in (("RESEARCH", d[d["sample"] == "RESEARCH"]), ("OOS", d[d["sample"] == "OOS"])):
    a, o = run(sub, .06, 0), run(sub, .06, 0, "obs"); P(f"- B9-B12 @6%, {lab} ({a['taken']} trades): assumed {100*(a['final']/START-1):+.1f}% (DD {100*a['dd']:.1f}%), observed {100*(o['final']/START-1):+.1f}% (DD {100*o['dd']:.1f}%)")
dt = pd.to_datetime(d.game_date); W = d[(dt >= "2025-11-15") & (dt <= "2026-04-01")].copy()
P(f"\n## Nov 15 - Apr 1, ~70% fills (B9-B12 {int(W.f.sum())} trades, others {int((~W.f).sum())} available)\n")
P("Scenarios: random = 70% for every trade; adverse = 60% for eventual winners / 80% for stopped trades; favorable = 80% / 60%. 1,500 draws each.\n")
P("| fills | portfolio | scenario | trades taken | median final $ | 5th - 95th pct | median return | median max DD | 95th pct DD | P(< $20k) |\n|---|---|---|---|---|---|---|---|---|---|")
for mode, mn in (("assumed", "77 in / 67 out"), ("obs", "observed candle")):
    for nm, (af, ao) in (("B9-B12 @6%", (.06, 0)), ("Combined 6% / 4%", (.06, .04))):
        for sn, pw, pl in (("random 70%", .7, .7), ("adverse 60/80", .6, .8), ("favorable 80/60", .8, .6)):
            fin, dd, tk = [], [], []
            for _ in range(1500):
                keep = rng.random(len(W)) < np.where(W.win.values, pw, pl); sub = W[keep].sort_values("signal_ts").reset_index(drop=True)
                r = run(sub, af, ao, mode); fin.append(r["final"]); dd.append(r["dd"]); tk.append(r["taken"])
            fin, dd = np.array(fin), np.array(dd)
            P(f"| {mn} | {nm} | {sn} | {np.median(tk):.0f} | {np.median(fin):,.0f} | {np.quantile(fin,.05):,.0f} - {np.quantile(fin,.95):,.0f} | {100*(np.median(fin)/START-1):+.0f}% | {100*np.median(dd):.1f}% | {100*np.quantile(dd,.95):.1f}% | {100*np.mean(fin<START):.1f}% |")
open("report_e77_sizing.md", "w").write("\n".join(out))
