import itertools, math, numpy as np, pandas as pd
e = pd.read_csv("combined_trades_vol.csv")
e["lc"] = e.lead.clip(upper=10).astype(int).map(lambda v: "10+" if v == 10 else str(v))
e["S5"] = e.bucket.astype(int)
e["S"] = pd.cut(e.start_mid, [0, 30, 40, 50, 60, 70, 100], labels=["<=30", "30-40", "40-50", "50-60", "60-70", ">70"]).astype(str)
e["L"] = pd.cut(e.lead, [0, 6, 9, 12, 100], labels=["3-6", "7-9", "10-12", "13+"]).astype(str)
e["V"] = e.vreg
R, O = e[e["sample"] == "RESEARCH"], e[e["sample"] == "OOS"]
y = "net_obs"
out = []
def P(s=""): out.append(s); print(s)
def md(t): return "| " + " | ".join(map(str, t.columns)) + " |\n|" + "---|" * len(t.columns) + "\n" + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in t.itertuples(index=False))
def t_(g):
    return g[y].mean() / (g[y].std(ddof=1) / math.sqrt(len(g))) if len(g) > 2 and g[y].std() > 0 else np.nan
def adj_eta(df, keys):
    g = df.groupby(keys); k = g.ngroups; n = len(df)
    ssb = sum(len(x) * (x[y].mean() - df[y].mean()) ** 2 for _, x in g); sst = ((df[y] - df[y].mean()) ** 2).sum()
    eta = ssb / sst
    return 1 - (1 - eta) * (n - 1) / max(n - k, 1)
P("# Feature selection: start-price bucket (S), lead (L), volatility regime (V) on the combined universe")
P(f"\nTrades with lead>=3: {len(e)} (RESEARCH {len(R)}, OOS {len(O)}). Metric = net cents/contract on observed stop fills. Vol terciles cut on RESEARCH only (V1 low, V2 mid, V3 high).\n")
# ---- isolated tables
def one(keys, label):
    rows = []
    for k, g in e.groupby(keys, sort=False):
        r = g[g["sample"] == "RESEARCH"]; o = g[g["sample"] == "OOS"]
        rows.append({label: k, "n": len(g), "win": round(100 * g.win.mean(), 1), "net_asm": round(g.net_asm.mean(), 2), "net_obs": round(g[y].mean(), 2), "t": round(t_(g), 2),
                     "res_n": len(r), "res_obs": round(r[y].mean(), 2) if len(r) else "", "oos_n": len(o), "oos_obs": round(o[y].mean(), 2) if len(o) else ""})
    return pd.DataFrame(rows)
P("## Feature V (volatility regime) isolated"); tv = one("V", "V").sort_values("V"); P(md(tv))
e["vq"] = pd.qcut(e.vol, 5, labels=["Q1","Q2","Q3","Q4","Q5"]).astype(str)
P("\n(V quintiles, all-sample cuts, display only)"); P(md(one("vq", "vq").sort_values("vq")))
P("\n## Feature S (start price, 5% buckets) isolated"); P(md(one("S5", "bucket").sort_values("bucket")))
e["lcs"] = e.lc
P("\n## Feature L (lead) isolated"); P(md(one("lc", "lead").assign(k=lambda t: t.lead.map(lambda v: 10 if v == "10+" else int(v))).sort_values("k").drop(columns="k")))
# ---- pair matrices
def matrix(a, b, orderA, orderB):
    rows = []
    for av in orderA:
        r = {a: av}
        for bv in orderB:
            g = e[(e[a] == av) & (e[b] == bv)]
            r[bv] = "" if not len(g) else f"{len(g)}/{g[y].mean():.1f}"
        rows.append(r)
    return pd.DataFrame(rows)
oS = ["<=30", "30-40", "40-50", "50-60", "60-70", ">70"]; oL = ["3-6", "7-9", "10-12", "13+"]; oV = ["V1_low", "V2_mid", "V3_high"]
P("\n## Pairs, coarse (cells n/net_obs): S x V"); P(md(matrix("S", "V", oS, oV)))
P("\n## L x V"); P(md(matrix("L", "V", oL, oV)))
P("\n## S x L"); P(md(matrix("S", "L", oS, oL)))
# ---- 3-way cells
rows = []
for (s, l, v), g in e.groupby(["S", "L", "V"]):
    r = g[g["sample"] == "RESEARCH"]; o = g[g["sample"] == "OOS"]
    rows.append(dict(S=s, L=l, V=v, n=len(g), win=round(100 * g.win.mean(), 1), net_obs=round(g[y].mean(), 2), net_asm=round(g.net_asm.mean(), 2), res_n=len(r), res_obs=round(r[y].mean(), 2) if len(r) else np.nan, oos_n=len(o), oos_obs=round(o[y].mean(), 2) if len(o) else np.nan))
c3 = pd.DataFrame(rows); c3.to_csv("feature_cells_3way_coarse.csv", index=False)
P(f"\n## S x L x V cells with n>=12 (all {len(c3)} cells in feature_cells_3way_coarse.csv)"); P(md(c3[c3.n >= 12].sort_values("net_obs", ascending=False)))
# fine 3-way (5% x lead x V) csv
rows = []
for (s, l, v), g in e.groupby(["S5", "lc", "V"]):
    rows.append(dict(bucket5=s, lead=l, V=v, n=len(g), win=round(100 * g.win.mean(), 1), net_obs=round(g[y].mean(), 2), net_asm=round(g.net_asm.mean(), 2)))
pd.DataFrame(rows).to_csv("feature_cells_3way_fine.csv", index=False)
# ---- selection harness
subsets = {"S": ["S"], "L": ["L"], "V": ["V"], "S+L": ["S", "L"], "S+V": ["S", "V"], "L+V": ["L", "V"], "S+L+V": ["S", "L", "V"]}
base_o = O[y].mean(); base_r = R[y].mean(); se_o = O[y].std(ddof=1) / math.sqrt(len(O))
rows = []
for name, keys in subsets.items():
    gr = R.groupby(keys)[y].agg(["mean", "size"]); go = O.groupby(keys)[y].agg(["mean", "size"])
    both = gr.join(go, lsuffix="_r", rsuffix="_o", how="inner"); bb = both[(both.size_r >= 5) & (both.size_o >= 5)]
    corr = np.nan
    if len(bb) >= 4:
        w = np.minimum(bb.size_r, bb.size_o).values.astype(float); a = bb.mean_r.values; b = bb.mean_o.values
        ma, mb = np.average(a, weights=w), np.average(b, weights=w)
        corr = np.sum(w * (a - ma) * (b - mb)) / math.sqrt(np.sum(w * (a - ma) ** 2) * np.sum(w * (b - mb) ** 2))
    keep = gr[(gr["size"] >= 8) & (gr["mean"] > 0)].index
    idx = O.set_index(keys).index
    sel = O[idx.isin(keep)] if len(keys) > 1 else O[O[keys[0]].isin(keep)]
    selr = R.set_index(keys).index.isin(keep) if len(keys) > 1 else R[keys[0]].isin(keep).values
    rows.append(dict(features=name, cells=gr.shape[0], cells_n5=len(bb), adj_eta2_res=round(adj_eta(R, keys), 3), adj_eta2_oos=round(adj_eta(O, keys), 3),
                     persist_corr=round(corr, 2) if corr == corr else "", rule_cells=len(keep), res_kept_n=int(np.sum(selr)), res_kept_obs=round(R[selr][y].mean(), 2),
                     oos_kept_n=len(sel), oos_kept_obs=round(sel[y].mean(), 2) if len(sel) else "", oos_vs_base=round(sel[y].mean() - base_o, 2) if len(sel) else "",
                     z=round((sel[y].mean() - base_o) / (sel[y].std(ddof=1) / math.sqrt(len(sel))), 2) if len(sel) > 2 else ""))
fs = pd.DataFrame(rows)
P(f"\n## Selection harness (fit on RESEARCH, score on OOS). Baseline: research {base_r:.2f}c, OOS {base_o:.2f}c (n={len(O)}, se {se_o:.2f}).")
P("adj_eta2 = variance share of net explained by the feature (adjusted, can be negative = no info). persist_corr = weighted corr of research vs OOS cell means (cells with n>=5 in both). Rule = trade only cells with research n>=8 and research mean>0.\n")
P(md(fs)); fs.to_csv("feature_selection_summary.csv", index=False)
# ---- vol regime by sample & window
P("\n## V regime by sample, sport and window")
rows = []
for seg, g0 in (("NBA", e[e.sport == "NBA"]), ("NCAAB", e[e.sport == "NCAAB"]), ("ALL", e)):
    for v in oV:
        for s in ("RESEARCH", "OOS"):
            g = g0[(g0.V == v) & (g0["sample"] == s)]
            rows.append(dict(seg=seg, V=v, sample=s, n=len(g), win=round(100 * g.win.mean(), 1) if len(g) else "", net_obs=round(g[y].mean(), 2) if len(g) else "", net_asm=round(g.net_asm.mean(), 2) if len(g) else ""))
P(md(pd.DataFrame(rows)))
open("report_features.md", "w").write("\n".join(out))
