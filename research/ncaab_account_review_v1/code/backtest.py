import glob, sys
from pathlib import Path
import numpy as np, pandas as pd
P = Path("/Users/user/Desktop/Momento/research/ncaab_ga_oos_v1/out/panel")
df = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob(str(P / "archive_*.parquet")))], ignore_index=True)
def fee(p, r): p = np.asarray(p, float) / 100; return np.ceil(r * 100 * p * (1 - p) * 100 - 1e-9) / 100
w = 100 * df.no_wins.astype(float); df["mid"] = (df.no_bid + df.no_ask) / 2
df["ev_bid"] = w - df.no_bid - fee(df.no_bid, .0175); df["ev_mid"] = w - df.mid - fee(df.mid, .0175); df["ev_ask"] = w - df.no_ask - fee(df.no_ask, .07)
df["split"] = np.where(df.date <= "2026-11-17", "DEV", "EVAL"); df["half"] = np.where(df.window.str.startswith("1H") | (df.window == "HALF"), "1H/HALF windows", "2H windows"); df["KmI"] = df.strike - df.I0
rng = np.random.default_rng(0)
def summ(x):
    g = x.groupby("espn_id")[["ev_bid", "ev_mid", "ev_ask", "no_bid", "spread", "no_wins"]].mean(); r = {"games": len(g), "entries": len(x)}
    for c in ("ev_bid", "ev_mid", "ev_ask"):
        v = g[c].values; m = v[rng.integers(0, len(v), (3000, len(v)))].mean(axis=1) if len(v) > 2 else [np.nan, np.nan]; r[c] = v.mean(); r[c + "_ci"] = f"[{np.percentile(m, 2.5):+.1f},{np.percentile(m, 97.5):+.1f}]"
    r["win%"] = 100 * g.no_wins.mean(); r["bid"] = g.no_bid.mean(); r["spread"] = g.spread.mean(); return r
def rule(d, gap=0.15, spr=3, lo=40, hi=75): return d[(d.gap >= gap) & (d.KmI >= 0) & d.no_bid.between(lo, hi) & (d.spread <= spr)]
rows = []
for nm, kw in (("R (gap>=15%, K>=I, bid 40-75, spread<=3)", {}), ("sens: gap>=0", dict(gap=0.0)), ("sens: gap>=30%", dict(gap=0.30)), ("sens: spread<=10", dict(spr=10))):
    for hn, hm in (("all windows", df.half.notna()), ("1H/HALF windows", df.half == "1H/HALF windows"), ("2H windows", df.half == "2H windows")):
        for sp in ("DEV", "EVAL"):
            x = rule(df[hm & (df.split == sp)], **kw)
            if x.espn_id.nunique() >= 5: rows.append(dict(rule=nm, windows=hn, sample=sp, **summ(x)))
R = pd.DataFrame(rows); pd.set_option("display.width", 260, "display.max_columns", 30); print(R.round(2).to_string())
# control: same prices and spread without the pace-gap / K>=I conditions
rows = []
for hn, hm in (("all windows", df.half.notna()),):
    for sp in ("DEV", "EVAL"):
        d = df[hm & (df.split == sp)]; x = d[d.no_bid.between(40, 75) & (d.spread <= 3)]; rows.append(dict(rule="control: bid 40-75, spread<=3, no gap / strike filter", windows=hn, sample=sp, **summ(x)))
print(pd.DataFrame(rows).round(2).to_string()); R.to_csv(Path(__file__).resolve().parents[1] / "out/backtest_rule_R.csv", index=False)
