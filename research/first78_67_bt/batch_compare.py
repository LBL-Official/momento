"""B9-B12 vs full sample: batches of 10 consecutive trades (chronological by signal time), gross EV (78 entry, 67 stop, no fees)."""
import math, numpy as np, pandas as pd
rng = np.random.default_rng(20261002)
d = pd.read_csv("ev_features_trades.csv"); d = d[d.lead >= 3]
t = pd.concat([pd.read_csv("trades.csv")[["ticker","signal_ts"]], pd.read_csv("trades_ncaab_all.csv")[["ticker","signal_ts"]]]).drop_duplicates("ticker")
d = d.merge(t, on="ticker").sort_values("signal_ts").reset_index(drop=True)
d["f"] = d.S.between(9, 12)
sets = {"B9-B12": d[d.f], "Full sample": d, "Other buckets": d[~d.f]}
out = []
def P(s=""): out.append(s); print(s)
def batches(x):
    x = x.reset_index(drop=True); nb = len(x) // 10
    ev = np.array([x.ev.iloc[i*10:(i+1)*10].mean() for i in range(nb)]); w = np.array([(x.ev.iloc[i*10:(i+1)*10] > 0).sum() for i in range(nb)])
    return ev, w
B = {k: batches(v) for k, v in sets.items()}
P("# B9-B12 vs full sample: batches of 10 trades (gross EV c/trade; 78c entry, 67c stop, no fees)\n")
P("A batch = 10 consecutive trades in signal-time order, no overlap, remainder dropped. A batch of k wins has EV 3.3k - 11 (k=4 is the break-even step: 4 wins = +2.2c).\n")
rows = []
for k, (ev, w) in B.items():
    q = np.quantile(ev, [.1, .25, .5, .75, .9])
    sk = ((ev - ev.mean()) ** 3).mean() / ev.std() ** 3
    rows.append(dict(set=k, trades=len(sets[k]), batches=len(ev), mean=round(ev.mean(), 2), sd=round(ev.std(ddof=1), 2), min=round(ev.min(), 1), p10=round(q[0], 1), p25=round(q[1], 1), median=round(q[2], 1), p75=round(q[3], 1), p90=round(q[4], 1), max=round(ev.max(), 1),
                     pos_pct=round(100 * (ev > 0).mean(), 1), ge_5_5=round(100 * (ev >= 5.5).mean(), 1), le_m1_1=round(100 * (ev <= -1.1).mean(), 1), skew=round(sk, 2)))
t0 = pd.DataFrame(rows)
P("## Summary of batch EVs\n"); P("| " + " | ".join(t0.columns) + " |\n|" + "---|" * len(t0.columns) + "\n" + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in t0.itertuples(index=False)))
P("\n## Distribution of wins per batch of 10 (count of batches; % in brackets)\n")
P("| wins | EV c | B9-B12 | Full sample | Other buckets | Binomial(10, p=B9-12 win rate) | Binomial(10, p=full win rate) |")
P("|---|---|---|---|---|---|---|")
pf = sets["B9-B12"].win.mean(); pa = d.win.mean()
for k in range(0, 11):
    cells = []
    for s in ("B9-B12", "Full sample", "Other buckets"):
        w = B[s][1]; cells.append(f"{int((w == k).sum())} ({100 * (w == k).mean():.0f}%)")
    b1 = math.comb(10, k) * pf ** k * (1 - pf) ** (10 - k); b2 = math.comb(10, k) * pa ** k * (1 - pa) ** (10 - k)
    P(f"| {k} | {3.3 * k - 11:+.1f} | " + " | ".join(cells) + f" | {100 * b1:.0f}% | {100 * b2:.0f}% |")
P("\n## Histogram of batch EV (each # = one batch)\n")
for s in ("B9-B12", "Full sample", "Other buckets"):
    w = B[s][1]; P(f"{s} ({len(w)} batches)")
    for k in range(0, 11):
        n = int((w == k).sum()); P(f"  {k:2d} wins ({3.3*k-11:+5.1f}c) | {'#' * n}{' ' if n else ''}{n if n else ''}")
    P()
# tests
def diff_tests(a, b, na, nb):
    obs = a.mean() - b.mean()
    pool = np.concatenate([a, b]); perm = []
    for _ in range(20000):
        rng.shuffle(pool); perm.append(pool[:len(a)].mean() - pool[len(a):].mean())
    p = np.mean(np.abs(perm) >= abs(obs))
    bs = [rng.choice(a, len(a)).mean() - rng.choice(b, len(b)).mean() for _ in range(20000)]
    ks = max(abs(np.mean(a <= v) - np.mean(b <= v)) for v in np.concatenate([a, b]))
    ra = pd.Series(np.concatenate([a, b])).rank().values; u = ra[:len(a)].sum() - len(a) * (len(a) + 1) / 2
    return obs, np.quantile(bs, [.05, .95]), p, ks, u / (len(a) * len(b))
P("## Tests on batch means (batches are the unit; B9-B12 batches overlap in time and trades with the full sample batches)\n")
P("| comparison | diff of batch means c | 90% bootstrap CI | permutation p (two-sided) | KS D | P(random B9-12 batch > random other batch) |\n|---|---|---|---|---|---|")
for nm, o in (("B9-B12 vs Full sample", "Full sample"), ("B9-B12 vs Other buckets", "Other buckets")):
    obs, ci, p, ks, auc = diff_tests(B["B9-B12"][0], B[o][0], 0, 0)
    P(f"| {nm} | {obs:+.2f} | [{ci[0]:+.2f}, {ci[1]:+.2f}] | {p:.3f} | {ks:.2f} | {auc:.2f} |")
# trade-level
P("\n## Trade-level (unit = trade)\n")
a = sets["B9-B12"].ev.values; f = d.ev.values; o = sets["Other buckets"].ev.values
for nm, b in (("B9-B12 vs Full sample", f), ("B9-B12 vs Other buckets", o)):
    bs = [rng.choice(a, len(a)).mean() - rng.choice(b, len(b)).mean() for _ in range(20000)]
    pool = np.concatenate([a, b]); perm = []
    for _ in range(20000):
        rng.shuffle(pool); perm.append(pool[:len(a)].mean() - pool[len(a):].mean())
    P(f"- {nm}: diff {a.mean() - b.mean():+.2f}c, 90% bootstrap CI [{np.quantile(bs, .05):+.2f}, {np.quantile(bs, .95):+.2f}], permutation p {np.mean(np.abs(perm) >= abs(a.mean() - b.mean())):.3f}")
P(f"- trade outcome mix: B9-B12 win {100*sets['B9-B12'].win.mean():.1f}% (n={len(a)}), full {100*d.win.mean():.1f}% (n={len(f)}), other {100*sets['Other buckets'].win.mean():.1f}% (n={len(o)}); SD per trade {a.std():.1f} / {f.std():.1f} / {o.std():.1f}c")
# equity paths
P("\n## Cumulative gross EV (c) by trade count, each set in its own time order\n")
P("| trades | B9-B12 | Full sample | Other buckets |\n|---|---|---|---|")
cs = {k: np.cumsum(v.ev.values) for k, v in sets.items()}
for n in (50, 100, 150, 200, 250, 300, 350, 400, 500, 600, 695):
    P(f"| {n} | " + " | ".join(f"{int(cs[k][n-1])}" if n <= len(cs[k]) else "-" for k in ("B9-B12", "Full sample", "Other buckets")) + " |")
# drawdown
for k, c in cs.items():
    dd = (np.maximum.accumulate(c) - c).max(); P(f"- {k}: max drawdown {dd:.0f}c ({dd/11:.1f}R), end {c[-1]:+.0f}c, per-trade {c[-1]/len(c):+.2f}c")
open("report_batch_compare.md", "w").write("\n".join(out))
