import math, numpy as np, pandas as pd
rng = np.random.default_rng(20261002)
d = pd.read_csv("combined_trades_volmeasures.csv")
y = d.net_obs.values; res = (d["sample"] == "RESEARCH").values; oos = ~res
meas = [c for c in d.columns if c[:2] in ("P1","P2","P3","P4","P5","P6","P7","P8","P9","G1","G2","G3","G4")]
hind = "H_fullgame_mad_HINDSIGHT"
out = []
def P(s=""): out.append(s); print(s)
def md(t): return "| " + " | ".join(map(str, t.columns)) + " |\n|" + "---|" * len(t.columns) + "\n" + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in t.itertuples(index=False))
def terc(col):
    c1, c2 = np.nanquantile(d.loc[res, col], [1/3, 2/3])
    return np.where(d[col] <= c1, 1, np.where(d[col] <= c2, 2, 3)), (c1, c2)
def spear(a, b):
    ra, rb = pd.Series(a).rank().values, pd.Series(b).rank().values
    return np.corrcoef(ra, rb)[0, 1]
RULES = {"skipTop(T1+T2)": (1, 2), "skipBottom(T2+T3)": (2, 3), "midOnly(T2)": (2,), "lowOnly(T1)": (1,)}
T = {}; cuts = {}
for m in meas + [hind]:
    T[m], cuts[m] = terc(m)
base_r, base_o = y[res].mean(), y[oos].mean()
rows = []
for m in meas + [hind]:
    t = T[m]
    r = dict(measure=m, IC_res=round(spear(d.loc[res, m], y[res]), 3), IC_oos=round(spear(d.loc[oos, m], y[oos]), 3))
    for k in (1, 2, 3):
        r[f"T{k}_res"] = round(y[res & (t == k)].mean(), 2); r[f"T{k}_oos"] = round(y[oos & (t == k)].mean(), 2)
    rows.append(r)
P("# Game-level volatility measures: terciles (cut on RESEARCH), net_obs cents/contract\n")
P(f"n={len(d)} (RESEARCH {res.sum()}, OOS {oos.sum()}); baseline research {base_r:.2f}c, OOS {base_o:.2f}c. All measures are game-to-date (tip-off to signal bar, bar excluded) = causal, except the HINDSIGHT row, which uses the whole game and cannot be traded.\n")
P(md(pd.DataFrame(rows)))
# selection pipeline
def pipeline(yv):
    best = None; table = []
    for m in meas:
        t = T[m]
        for rn, lv in RULES.items():
            keep = np.isin(t, lv)
            kr = keep & res
            if kr.sum() < 40: continue
            gain_r = yv[kr].mean() - yv[res].mean()
            ko = keep & oos
            gain_o = yv[ko].mean() - yv[oos].mean()
            table.append((m, rn, gain_r, gain_o, kr.sum(), ko.sum()))
            if best is None or gain_r > best[2]: best = (m, rn, gain_r, gain_o, kr.sum(), ko.sum())
    return best, table
best, table = pipeline(y)
tb = pd.DataFrame(table, columns=["measure", "rule", "res_gain", "oos_gain", "res_n", "oos_n"]).round(2)
P("\n## Every measure x rule: gain vs baseline (cents/contract), fit on RESEARCH, scored on OOS (rule kept n>=40 in research)\n")
P(md(tb.sort_values("res_gain", ascending=False)))
P(f"\n**Selected on research only:** {best[0]} / {best[1]}: research gain {best[2]:+.2f}c (n={best[4]}), OOS gain {best[3]:+.2f}c (n={best[5]}).")
# permutation test of the whole selection pipeline
NP = 2000; pb_r = []; pb_o = []
for _ in range(NP):
    yp = rng.permutation(y); b, _t = pipeline(yp); pb_r.append(b[2]); pb_o.append(b[3])
pb_r = np.array(pb_r); pb_o = np.array(pb_o)
P(f"\nPermutation test of the *whole* pipeline ({NP} shuffles of outcomes; picks best of {len(meas)} measures x {len(RULES)} rules each time):")
P(f"- research best gain: observed {best[2]:+.2f}c vs shuffled mean {pb_r.mean():+.2f}c (95th pct {np.quantile(pb_r,.95):+.2f}c); selection-adjusted p = {np.mean(pb_r>=best[2]):.3f}")
P(f"- OOS gain of the selected rule: observed {best[3]:+.2f}c vs shuffled mean {pb_o.mean():+.2f}c (95th pct {np.quantile(pb_o,.95):+.2f}c); p = {np.mean(pb_o>=best[3]):.3f}")
# also: how many measures pass OOS positive among those with res gain>0
pos = tb[tb.res_gain > 0]
P(f"- of {len(pos)} measure-rules with positive research gain, {int((pos.oos_gain>0).sum())} have positive OOS gain; shuffled expectation ~50%")
# winner detail
m = best[0]; t = T[m]; c1, c2 = cuts[m]
P(f"\n## Detail for selected measure {m} (research tercile cuts {c1:.3g} / {c2:.3g})\n")
rows = []
for seg, mask in (("ALL", np.ones(len(d), bool)), ("NBA", (d.sport == "NBA").values), ("NCAAB", (d.sport == "NCAAB").values)):
    for k in (1, 2, 3):
        for s, sm in (("RESEARCH", res), ("OOS", oos)):
            g = mask & sm & (t == k)
            rows.append(dict(seg=seg, tercile=f"T{k}", sample=s, n=int(g.sum()), win=round(100 * d.win[g].mean(), 1) if g.sum() else "", net_asm=round(d.net_asm[g].mean(), 2) if g.sum() else "", net_obs=round(y[g].mean(), 2) if g.sum() else ""))
P(md(pd.DataFrame(rows)))
d["_t"] = t; d.to_csv("combined_trades_volmeasures_scored.csv", index=False)
open("report_vol_measures.md", "w").write("\n".join(out))
