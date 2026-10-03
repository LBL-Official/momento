"""Position-sizing simulation for FIRST78_67 trades. Gross model: buy at 78c, stop sells at 67c, hold pays settlement value; no fees/slippage.
Sizing: contracts = floor(alloc * equity / 0.78) where equity = cash + open positions at cost. Max 7 concurrent positions (nba-001 shared slot ceiling).
Capital is held from signal time until stop time or market settlement_time. Start equity $20,000.
alloc_mode 'cost': 6%/4% of equity spent on entry.  alloc_mode 'risk': 6%/4% of equity lost if stopped (11c/contract)."""
import numpy as np, pandas as pd
rng = np.random.default_rng(20261002)
START, SLOTS, ENTRY, STOP = 20000.0, 7, 0.78, 0.67
nb = pd.read_csv("trades.csv"); nc = pd.read_csv("trades_ncaab_all.csv")
mk = pd.concat([pd.read_parquet("/Users/user/Desktop/Momento/Backtesting Suite/Data/NBA/2025-2026/warehouse/normalized/nba/markets/markets.parquet"),
                pd.read_parquet("/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab/markets/markets.parquet")]).set_index("ticker")
t = pd.concat([nb, nc])[["ticker", "signal_ts", "stop_minutes_after", "outcome", "settle_cents", "sample", "game_date"]].drop_duplicates("ticker")
d = pd.read_csv("ev_features_trades.csv"); d = d[d.lead >= 3][["ticker", "S", "seg"]].merge(t, on="ticker")
d["settle_ts"] = pd.to_datetime(mk.loc[d.ticker, "settlement_time"].values, utc=True).astype("int64") // 10**9
d["exit_ts"] = np.where(d.outcome == "STOP", d.signal_ts + d.stop_minutes_after * 60, d.settle_ts)
d["exit_px"] = np.where(d.outcome == "STOP", STOP, d.settle_cents / 100.0)
d["f"] = d.S.between(9, 12); d = d.sort_values("signal_ts").reset_index(drop=True)
d["week"] = pd.to_datetime(d.game_date).dt.to_period("W-SUN").apply(lambda p: p.start_time)

def simulate(df, alloc_f, alloc_o, mode="cost", ts_col="signal_ts", exit_col="exit_ts"):
    cash = START; open_ = []; taken = skipped = 0; eq_path = []; sizes = []; pnl_taken = []
    rows = df[[ts_col, exit_col, "exit_px", "f"]].values
    for ts, ex, px, f in rows:
        still = []
        for o in open_:
            if o[0] <= ts: cash += o[1]
            else: still.append(o)
        open_ = still
        eq = cash + sum(o[2] for o in open_)
        eq_path.append(eq)
        a = alloc_f if f else alloc_o
        if a <= 0: continue
        budget = a * eq if mode == "cost" else a * eq / ((ENTRY - STOP) / ENTRY) if False else None
        if mode == "cost": n = int(np.floor(a * eq / ENTRY))
        else: n = int(np.floor(a * eq / (ENTRY - STOP)))
        n = min(n, int(np.floor(cash / ENTRY)))
        if len(open_) >= SLOTS or n < 1: skipped += 1; continue
        cost = n * ENTRY; cash -= cost; open_.append((ex, n * px, cost)); taken += 1; sizes.append(cost / eq); pnl_taken.append(n * px - cost)
    for o in open_: cash += o[1]
    eq_path.append(cash)
    eq_path = np.array(eq_path); dd = ((np.maximum.accumulate(eq_path) - eq_path) / np.maximum.accumulate(eq_path)).max()
    return dict(final=cash, ret=cash / START - 1, maxdd=dd, taken=taken, skipped=skipped, avg_size=np.mean(sizes) if sizes else 0, avg_pnl=np.mean(pnl_taken) if pnl_taken else 0)

pol = {"6% all": (.06, .06), "5% all (same avg as blend)": (.05, .05), "4% all": (.04, .04),
       "6% B9-12 / 4% other  <-- proposal": (.06, .04), "4% B9-12 / 6% other (inverse)": (.04, .06),
       "6% B9-12 only": (.06, 0.0), "4% B9-12 only": (.04, 0.0)}
out = []
def P(s=""): out.append(s); print(s)
P("# FIRST78_67 sizing: 6% B9-B12 / 4% other buckets vs alternatives\n")
P(f"Trades {len(d)} (B9-B12 {int(d.f.sum())}, other {int((~d.f).sum())}), 2025-10-21 to 2026-06-13. Gross fixed-fill model (78c entry, 67c stop, hold pays settlement), no fees, start ${START:,.0f}, max {SLOTS} open positions, capital locked until stop or settlement, compounding on equity (cash + open cost).\n")
P(f"Blend average allocation: {(.06*d.f.sum()+.04*(~d.f).sum())/len(d)*100:.2f}% per trade.\n")
P("## A) Percent of equity spent on entry (nba-001 convention, allocation_bps)\n")
P("| policy | final $ | return | max DD | trades taken | skipped (slots/cash) | avg entry size % equity |\n|---|---|---|---|---|---|---|")
res = {}
for k, (a, b) in pol.items():
    r = simulate(d, a, b); res[k] = r
    P(f"| {k} | {r['final']:,.0f} | {100*r['ret']:+.1f}% | {100*r['maxdd']:.1f}% | {r['taken']} | {r['skipped']} | {100*r['avg_size']:.1f}% |")
P("\n## B) Percent of equity at risk at the stop (loss if stopped), same trades\n")
P("| policy | final $ | return | max DD | trades taken | skipped | avg entry size % equity |\n|---|---|---|---|---|---|---|")
for k, (a, b) in pol.items():
    if k in ("5% all (same avg as blend)", "4% B9-12 / 6% other (inverse)", "4% B9-12 only"): continue
    r = simulate(d, a, b, "risk")
    P(f"| {k} | {r['final']:,.0f} | {100*r['ret']:+.1f}% | {100*r['maxdd']:.1f}% | {r['taken']} | {r['skipped']} | {100*r['avg_size']:.1f}% |")
# split by sample
P("\n## Sizing result by sample (restart each from $20,000), convention A\n")
P("| policy | RESEARCH (to 2026-01-31) return / max DD | OOS (from 2026-02-01) return / max DD |\n|---|---|---|")
for k, (a, b) in pol.items():
    r1 = simulate(d[d["sample"] == "RESEARCH"], a, b); r2 = simulate(d[d["sample"] == "OOS"], a, b)
    P(f"| {k} | {100*r1['ret']:+.1f}% / {100*r1['maxdd']:.1f}% | {100*r2['ret']:+.1f}% / {100*r2['maxdd']:.1f}% |")
# week-block bootstrap
weeks = sorted(d.week.unique()); wk = {w: d[d.week == w] for w in weeks}
def boot(a, b, mode="cost", n=1500):
    fin = []; dds = []; wins = 0
    for _ in range(n):
        parts = []
        for k, w in enumerate(rng.choice(len(weeks), len(weeks))):
            g = wk[weeks[w]].copy(); off = k * 7 * 86400 - (pd.Timestamp(weeks[w]).timestamp())
            g["signal_ts"] = g.signal_ts - pd.Timestamp(weeks[w]).timestamp() + k * 7 * 86400; g["exit_ts"] = g.exit_ts - pd.Timestamp(weeks[w]).timestamp() + k * 7 * 86400
            parts.append(g)
        r = simulate(pd.concat(parts).sort_values("signal_ts"), a, b, mode); fin.append(r["final"]); dds.append(r["maxdd"])
    return np.array(fin), np.array(dds)
P("\n## Week-block bootstrap (resample the 34 weeks with replacement, 1,500 paths), convention A\n")
P("| policy | median final $ | 5th pct | 95th pct | P(final < start) | median max DD | 95th pct max DD |\n|---|---|---|---|---|---|---|")
bres = {}
for k in ("6% all", "5% all (same avg as blend)", "4% all", "6% B9-12 / 4% other  <-- proposal", "6% B9-12 only"):
    f, dd = boot(*pol[k]); bres[k] = (f, dd)
    P(f"| {k} | {np.median(f):,.0f} | {np.quantile(f,.05):,.0f} | {np.quantile(f,.95):,.0f} | {100*np.mean(f<START):.1f}% | {100*np.median(dd):.1f}% | {100*np.quantile(dd,.95):.1f}% |")
fp = bres["6% B9-12 / 4% other  <-- proposal"][0]; f5 = bres["5% all (same avg as blend)"][0]
P(f"\nProposal beats flat 5% (same average size) in {100*np.mean(fp>f5):.0f}% of bootstrap paths; mean difference ${np.mean(fp-f5):,.0f}.")
open("report_sizing.md", "w").write("\n".join(out))
