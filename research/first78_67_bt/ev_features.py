"""Gross-EV feature grid for FIRST78_67 (NBA Q2/Q3, NCAAB H1_2/H2_1).
EV model (as requested): entry exactly 78c, stop exits exactly 67c, no fees, no slippage.
  STOP trade      = -11c  (-1R)
  held to settle  = settle - 78  (+22c = +2R for a normal win)
Features (all causal):
  S = starting-price bucket: ceil(mid at tip-off / 5), (0,5]=1 ... (20,25]=5 ...
  L = lead at entry: 3,4,...,9,10+
  V = volatility scalar in [0,1]: percentile (ECDF fixed on RESEARCH trades) of the mean |1-min bid-close change|/sqrt(gap min)
      over ALL in-game 1-min candles from tip-off up to, not including, the signal candle.
V bins: 0-.2,.2-.4,.4-.6,.6-.8,.8-1."""
import math, numpy as np, pandas as pd
d = pd.read_csv("combined_trades_volmeasures.csv").drop(columns=["seg","outcome","settle_cents"], errors="ignore")
nb = pd.read_csv("trades.csv")[["ticker", "period", "outcome", "settle_cents"]].assign(seg=lambda t: "NBA Q" + t.period.astype(str))
nc = pd.read_csv("trades_ncaab_all.csv")[["ticker", "window", "outcome", "settle_cents"]].assign(seg=lambda t: "NCAAB " + t.window)
d = d.merge(pd.concat([nb[["ticker", "seg", "outcome", "settle_cents"]], nc[["ticker", "seg", "outcome", "settle_cents"]]]), on="ticker")
d["ev"] = np.where(d.outcome == "STOP", -11.0, d.settle_cents - 78.0)
d["R"] = d.ev / 11.0
res = d["sample"] == "RESEARCH"
ref = np.sort(d.loc[res, "P1_mad"].values)
d["V"] = np.searchsorted(ref, d.P1_mad.values, side="right") / len(ref)       # ECDF fixed on research, in [0,1]
d["V"] = d.V.clip(0, 1)
d["Vbin"] = pd.cut(d.V, [-.001, .2, .4, .6, .8, 1.001], labels=["0-.2", ".2-.4", ".4-.6", ".6-.8", ".8-1"]).astype(str)
d["S"] = d.bucket.astype(int)
d["L"] = d.lead.clip(upper=10).astype(int).map(lambda v: "10+" if v == 10 else str(v))
d["win"] = d.ev > 0
d.to_csv("ev_features_trades.csv", index=False)
out = []
def P(s=""): out.append(s)
def md(t): return "| " + " | ".join(map(str, t.columns)) + " |\n|" + "---|" * len(t.columns) + "\n" + "\n".join("| " + " | ".join(map(str, r)) + " |" for r in t.itertuples(index=False))
def cell(g):
    n = len(g)
    if n == 0: return dict(n=0, win="", EV_c="", EV_R="", res_n="", res_EV="", oos_n="", oos_EV="")
    r = g[g["sample"] == "RESEARCH"]; o = g[g["sample"] == "OOS"]
    return dict(n=n, win=round(100 * g.win.mean(), 1), EV_c=round(g.ev.mean(), 2), EV_R=round(g.R.mean(), 3),
                res_n=len(r), res_EV=round(r.ev.mean(), 2) if len(r) else "", oos_n=len(o), oos_EV=round(o.ev.mean(), 2) if len(o) else "")
def iso(df, col, order=None):
    rows = [dict(**{col: k}, **cell(g)) for k, g in df.groupby(col, sort=False)]
    t = pd.DataFrame(rows)
    if order: t[col] = pd.Categorical(t[col], order, ordered=True); t = t.sort_values(col)
    return t
def matrix(df, a, b, oa, ob):
    rows = []
    for av in oa:
        r = {a: av}
        for bv in ob:
            g = df[(df[a] == av) & (df[b] == bv)]
            r[bv] = "" if not len(g) else f"{len(g)}/{g.ev.mean():+.1f}"
        rows.append(r)
    return pd.DataFrame(rows)
oL = [str(i) for i in range(3, 10)] + ["10+"]; oV = ["0-.2", ".2-.4", ".4-.6", ".6-.8", ".8-1"]
d = d[d.lead >= 3]
SEGS = ["NBA Q2", "NBA Q3", "NCAAB H1_2", "NCAAB H2_1"]
P("# FIRST78_67 gross-EV feature grid\n")
P("EV = gross cents per contract, entry fixed at 78c, stop fixed at 67c, no fees, no slippage (win +22c = +2R, stop -11c = -1R; breakeven win rate 33.3%). "
  "n/EV cells show trades/EV in cents. res/oos = RESEARCH (through 2026-01-31) / OOS (2026-02-01+) split of the same trades. Leads below 3 excluded.\n")
P("V = volatility scalar in [0,1]: percentile (fixed on research trades) of the mean absolute 1-min bid move per sqrt-minute over all in-game 1-min candles from tip-off up to, not including, the signal candle. No look-forward.\n")
P("## Windows (baseline EV)\n")
rows = [dict(window=s, **cell(d[d.seg == s])) for s in SEGS] + [dict(window="POOLED", **cell(d))]
P(md(pd.DataFrame(rows)))
for name, df in [("POOLED (all 4 windows)", d)] + [(s, d[d.seg == s]) for s in SEGS]:
    P(f"\n# {name}  (n={len(df)})\n")
    P("## S isolated: start-price bucket (5%)\n"); P(md(iso(df, "S").sort_values("S")))
    P("\n## L isolated: lead at entry\n"); P(md(iso(df, "L", oL)))
    P("\n## V isolated: volatility scalar bins\n"); P(md(iso(df, "Vbin", oV)))
    if name.startswith("POOLED"):
        P("\n## V isolated, finer: deciles of the scalar\n")
        df2 = df.assign(Vdec=pd.cut(df.V, np.linspace(-.001, 1.001, 11)).astype(str)); tt = iso(df2, "Vdec"); tt["_k"] = tt.Vdec.str.extract(r"\((-?[\d.]+)")[0].astype(float); P(md(tt.sort_values("_k").drop(columns="_k")))
        Sg = sorted(df.S.unique())
        P("\n## S x L (n/EV)\n"); P(md(matrix(df, "S", "L", Sg, oL)))
        P("\n## S x V (n/EV)\n"); P(md(matrix(df, "S", "Vbin", Sg, oV)))
        P("\n## L x V (n/EV)\n"); P(md(matrix(df, "L", "Vbin", oL, oV)))
        rows = []
        for (s, l, v), g in df.groupby(["S", "L", "Vbin"]):
            rows.append(dict(S=s, L=l, V=v, **cell(g)))
        t3 = pd.DataFrame(rows); t3.to_csv("ev_features_3way_cells.csv", index=False)
        P(f"\n## S x L x V cells, n>=8 (all {len(t3)} populated cells in ev_features_3way_cells.csv), sorted by EV\n")
        P(md(t3[t3.n >= 8].sort_values("EV_c", ascending=False)))
    else:
        P("\n## S x V (n/EV)\n"); Sg = sorted(df.S.unique()); P(md(matrix(df, "S", "Vbin", Sg, oV)))
        P("\n## L x V (n/EV)\n"); P(md(matrix(df, "L", "Vbin", oL, oV)))
open("report_ev_features.md", "w").write("\n".join(out))
print("\n".join(out)[:200]); print(len(out))
