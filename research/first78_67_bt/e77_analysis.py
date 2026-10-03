"""Entry-77 variant of FIRST78_67: signal = quality bid-close up-cross of 77 (stop 67, top-out 85, same windows/filters). Gross EV: win settle-77 (+24c), stop -9c, no fees."""
import glob, json, math, os
from datetime import datetime
import numpy as np, pandas as pd
import backtest_e77 as B
NC = "/Users/user/Desktop/Momento/Backtesting Suite/Data/NCAAB/2025-2026/warehouse/normalized/ncaab"
cf = {}
for root in (B.NORM, NC):
    for f in glob.glob(f"{root}/candles_1m/*/*.parquet"): cf[os.path.basename(f)[:-8]] = f
def tip_nba(g):
    p = B.load_pbp(g); return p.ts.min()
def tip_nc(g):
    ts = [datetime.fromisoformat(p["wallclock"].replace("Z", "+00:00")).timestamp() for p in json.load(open(f"{NC}/pbp/plays/{g}.json"))["plays"] if p.get("wallclock")]; return min(ts)
a = pd.read_csv("trades_e77.csv").assign(sport="NBA", seg=lambda t: "NBA Q" + t.period.astype(str))
b = pd.read_csv("trades_ncaab_e77.csv").assign(sport="NCAAB", seg=lambda t: "NCAAB " + t.window)
t = pd.concat([a, b], ignore_index=True)
st = []
for r in t.itertuples():
    tip = tip_nba(str(r.nba_game_id).zfill(10)) if r.sport == "NBA" else tip_nc(str(r.nba_game_id))
    _, _, q = B.scan_contract(B.prep_bars(cf[r.ticker])); pre = [x for x in q if x[0] <= tip]
    st.append((pre[-1][1] + pre[-1][2]) / 2 if pre else np.nan)
t["start_mid"] = st; t["S"] = np.ceil(t.start_mid / 5)
t["ev"] = np.where(t.outcome == "STOP", -10.0, t.settle_cents - 77.0)
t["win"] = t.ev > 0; t["f"] = t.S.between(9, 12)
t.to_csv("e77_trades_all.csv", index=False)
d = t[t.diff_at_entry >= 3].copy()
# the 78 baseline for comparison
o = pd.concat([pd.read_csv("ev_features_trades.csv")]); o = o[o.lead >= 3]
out = []
def P(s=""): out.append(s); print(s)
def md(x): return "| " + " | ".join(map(str, x.columns)) + " |\n|" + "---|" * len(x.columns) + "\n" + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in x.itertuples(index=False))
def cell(g):
    n = len(g); r = g[g["sample"] == "RESEARCH"]; oo = g[g["sample"] == "OOS"]
    return dict(n=n, win=round(100 * g.win.mean(), 1), EV_c=round(g.ev.mean(), 2), EV_R=round(g.ev.mean() / 10, 3), se=round(g.ev.std(ddof=1) / math.sqrt(n), 2), res=f"{len(r)} / {r.ev.mean():+.2f}", oos=f"{len(oo)} / {oo.ev.mean():+.2f}")
P("# FIRST77_67 variant: entry 77c instead of 78c (stop 67c, top-out 85c, same windows, lead >= 3)\n")
P("Gross EV: entry 77c, stop 67c, no fees, no slippage. Win = settlement - 77c (+23c = +2.3R), stop = -10c (-1R). Breakeven win rate 30.3% (78c version: 33.3%). res/oos = n / EV.\n")
P("## Windows\n")
rows = [dict(window=s, **cell(d[d.seg == s])) for s in ["NBA Q2", "NBA Q3", "NCAAB H1_2", "NCAAB H2_1"]] + [dict(window="POOLED", **cell(d))]
rows[0]["window"] = "NBA 2nd quarter"; rows[1]["window"] = "NBA 3rd quarter"; rows[2]["window"] = "NCAAB 1H last 10 min"; rows[3]["window"] = "NCAAB 2H first 10 min"
P(md(pd.DataFrame(rows)))
P("\n## B9-B12 (start 40-60%) vs other buckets (descriptive; the 78c spec chose B9-B12, not tuned for 77)\n")
rows = [dict(set=k, **cell(g)) for k, g in (("B9-B12", d[d.f]), ("other buckets", d[~d.f]), ("all", d))]
P(md(pd.DataFrame(rows)))
P("\n## Start-price bucket (5%), pooled\n")
rows = [dict(bucket=f"B{int(k)}: start {5*(int(k)-1)}-{5*int(k)}%", **cell(g)) for k, g in d.groupby("S")]
P(md(pd.DataFrame(rows)))
def comp(x, lab, e, stop):
    return dict(version=lab, trades=len(x), win=round(100 * x.win.mean(), 1), EV_c=round(x.ev.mean(), 2), EV_R=round(x.ev.mean() / (e - stop), 3), B9_12_n=int(x.f.sum()), B9_12_EV=round(x[x.f].ev.mean(), 2), other_EV=round(x[~x.f].ev.mean(), 2))
o2 = o.assign(f=o.S.between(9, 12))
P("\n## Side by side with the 78c entry (same windows, lead >= 3, gross)\n")
P(md(pd.DataFrame([comp(o2, "entry 78c (win +22 / stop -11)", 78, 67), comp(d, "entry 77c (win +23 / stop -10)", 77, 67)])))
# observed layer + maker fees per contract, 1538-ish orders
def ofee(C, p): return math.ceil(0.0175 * C * p * (1 - p) * 100 - 1e-9) / 100.0
def obs_ev(x, entry_fixed=None, n=1538):
    v = []
    for r in x.itertuples():
        stop = r.outcome == "STOP"; e = (entry_fixed or r.entry_bid) / 100.0
        xp = (0.67 if entry_fixed else r.stop_close / 100.0) if stop else r.settle_cents / 100.0
        v.append(((xp - e) * n - ofee(n, e) - (ofee(n, xp) if stop else 0.0)) / n * 100)
    return np.mean(v)
P("\n## Per-contract net EV with maker fees on entry and on stop exits (1,538-contract orders)\n")
rows = []
for lab, x in (("B9-B12", d[d.f]), ("other buckets", d[~d.f]), ("all", d)):
    rows.append(dict(set=lab, n=len(x), assumed_fill_net_c=round(obs_ev(x, 77), 2), observed_fill_net_c=round(obs_ev(x), 2)))
P(md(pd.DataFrame(rows)))
d.to_csv("e77_trades_lead3.csv", index=False)
open("report_e77.md", "w").write("\n".join(out))
