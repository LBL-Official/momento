"""Lead-size-only view of FIRST78_67 trades (no clock slicing). Research vs OOS side by side."""
import math, numpy as np, pandas as pd
d = pd.read_csv("trades.csv"); d["win"] = d.net_assumed_c > 0

def wil(k, n, z=1.96):
    if n == 0: return (np.nan, np.nan)
    p = k/n; den = 1+z*z/n; c = (p+z*z/(2*n))/den
    h = z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/den; return 100*(c-h), 100*(c+h)

def cell(g):
    n = len(g)
    if n == 0: return dict(n=0, W=0, L=0, win=np.nan, lo=np.nan, hi=np.nan, net=np.nan, tot=np.nan, roi=np.nan, net_obs=np.nan)
    w = int(g.win.sum()); lo, hi = wil(w, n)
    return dict(n=n, W=w, L=n-w, win=100*w/n, lo=lo, hi=hi, net=g.net_assumed_c.mean(), tot=g.net_assumed_c.sum(),
                roi=100*g.net_assumed_c.sum()/g.cost_assumed_c.sum(), net_obs=g.net_observed_c.mean())

def side(groups):
    rows = []
    for lab, mask in groups:
        r = {"lead": lab}
        for s, df in (("RES", d[d["sample"] == "RESEARCH"]), ("OOS", d[d["sample"] == "OOS"]), ("ALL", d)):
            c = cell(df[mask(df)])
            for k, v in c.items(): r[f"{s}_{k}"] = v
        rows.append(r)
    return pd.DataFrame(rows)

pts = [("<=5", lambda x: x.diff_at_entry <= 5)] + [(str(i), (lambda i: lambda x: x.diff_at_entry == i)(i)) for i in range(6, 18)] + [(">=18", lambda x: x.diff_at_entry >= 18)]
bands = [("<=5", lambda x: x.diff_at_entry <= 5), ("6-8", lambda x: x.diff_at_entry.between(6, 8)), ("9-11", lambda x: x.diff_at_entry.between(9, 11)),
         ("12-14", lambda x: x.diff_at_entry.between(12, 14)), ("15-17", lambda x: x.diff_at_entry.between(15, 17)), (">=18", lambda x: x.diff_at_entry >= 18)]
ge = [(f">={k}", (lambda k: lambda x: x.diff_at_entry >= k)(k)) for k in (2, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18)]
le = [(f"<={k}", (lambda k: lambda x: x.diff_at_entry <= k)(k)) for k in (5, 6, 7, 8, 9, 10, 11, 12, 14, 16)]
T = {"pts": side(pts), "bands": side(bands), "ge": side(ge), "le": side(le)}
for k, t in T.items(): t.to_csv(f"lead_{k}.csv", index=False)

def md(t, cols):
    t = t[cols].copy()
    for c in t.columns:
        if t[c].dtype.kind == "f": t[c] = t[c].map(lambda v: "" if pd.isna(v) else f"{v:.1f}")
    return "| " + " | ".join(cols) + " |\n|" + "---|"*len(cols) + "\n" + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in t.itertuples(index=False))
cols = ["lead"] + [f"{s}_{k}" for s in ("RES", "OOS", "ALL") for k in ("n", "W", "L", "win", "net", "tot")]
cols2 = ["lead"] + [f"{s}_{k}" for s in ("RES", "OOS", "ALL") for k in ("n", "win", "net", "roi", "net_obs")]
out = ["# FIRST78_67 by lead size at entry (points, entry team ahead)\n",
       "RES = through 2026-01-31, OOS = 2026-02-01+. W/L = wins/losses (win = net>0). net = avg cents/contract, assumed 78->67 fills; tot = total cents; roi %; net_obs = avg cents/contract with observed stop fills.\n"]
for k, title in (("pts", "Each point"), ("bands", "3-point bands"), ("ge", "Cumulative: lead >= N (all trades with at least that lead)"), ("le", "Cumulative: lead <= N")):
    out += [f"## {title}\n", md(T[k], cols), "\n", md(T[k], cols2), "\n"]
# trend: logistic-free slope of win rate on lead, and rank-based
for s, df in (("RESEARCH", d[d["sample"] == "RESEARCH"]), ("OOS", d[d["sample"] == "OOS"]), ("ALL", d)):
    x = df.diff_at_entry.values.astype(float); y = df.win.values.astype(float)
    b = np.polyfit(x, y, 1)[0]; r = np.corrcoef(x, y)[0, 1]; n = len(x)
    se = math.sqrt((1-r*r)/(n-2))*y.std()/x.std()
    out.append(f"- {s}: win-rate slope {100*b:+.2f} pts of win% per +1 lead point (se {100*se:.2f}), r={r:+.3f}, n={n}")
open("report_lead.md", "w").write("\n".join(out)); print("\n".join(out[-5:]))
print(md(T["bands"], cols2)); print(md(T["ge"], cols2)); print(md(T["le"], cols2))
