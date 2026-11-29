"""Generate pace_gap_1h.ipynb (cells below), then execute it with nbconvert so outputs are stored in the file."""
import sys, nbformat as nbf
from pathlib import Path
nb = nbf.v4.new_notebook(); C = []
def md(s): C.append(nbf.v4.new_markdown_cell(s.strip()))
def code(s): C.append(nbf.v4.new_code_cell(s.strip()))
CONCL = Path(__file__).with_name("conclusions.md")

md("""
# NCAAB: the end of the 1st half, and a pace gap of 50% or more
**Question.** When the market's implied scoring pace for the 2nd half is 50%+ above what the game has actually scored, does the over keep getting priced too high (so the under / NO is underpriced)? Every game this season we have a halftime ladder for.

**Definition (same as the desk).** `gap = [(I - S) / left] / [S / e] - 1`, with `I` = market-implied final total (the 50% crossing of the over curve through fresh two-sided strikes, spread <= 15c), `S` = score at the half, `e = left = 20` minutes. At the half this is `I / S - 2`. The bid-ask **spread (c)** is a separate field and is never mixed with the gap (%).

**Not a trade list.** Entries assume the NO bid fills. Earlier studies in this repo (`ncaab_2h_acceleration_v1`, `ncaab_pace_gap_ladder_v2`, `ncaab_ga_oos_v1`) found no stable edge; this notebook looks at the same moment with more features and every game, so you can see the data rather than a verdict.
""")
code("""
import numpy as np, pandas as pd, plotly.graph_objects as go, plotly.express as px, plotly.io as pio
from scipy import stats
pio.renderers.default = "notebook_connected"; pd.options.display.float_format = "{:,.2f}".format
pd.options.display.max_columns = 40; pd.options.display.width = 200
NAVY, WHITE, GREEN, RED, AMBER, BLUE = "#0b142a", "#f5f7fc", "#2fd27a", "#ff5c5c", "#ffb938", "#6b9bff"
LAYOUT = dict(template="plotly_dark", paper_bgcolor=NAVY, plot_bgcolor=NAVY, font=dict(family="Inter, system-ui, sans-serif", color=WHITE), margin=dict(l=60, r=20, t=50, b=50))
G = pd.read_parquet("data/games_1h.parquet"); E = pd.read_parquet("data/entries_1h.parquet")
rng = np.random.default_rng(7)
def boot_mean(x, n=4000):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    if len(x) < 3: return (np.nan, np.nan)
    m = rng.choice(x, (n, len(x))).mean(1); return tuple(np.percentile(m, [2.5, 97.5]))
print(f"{len(G)} games with a halftime ladder, {G.date.min()} .. {G.date.max()}; {len(E):,} strike-level entries")
print(G.groupby('split').size().to_string())
G.head(3).T
""")
md("## 1. How big is the gap, and how often is it 50%+?")
code("""
fig = go.Figure(go.Histogram(x=100 * G.gap, xbins=dict(size=5), marker_color=BLUE))
for t in (30, 50): fig.add_vline(x=t, line_dash="dash", line_color=AMBER if t == 50 else WHITE, annotation_text=f"{t}%")
fig.update_layout(**LAYOUT, title="Pace gap at the end of the 1st half (all games)", xaxis_title="gap, % (market-implied 2nd-half pace vs the game's pace so far)", yaxis_title="games", height=380)
fig.show()
tab = pd.DataFrame({"gap >=": [0, 15, 30, 40, 50, 60]}); tab["games"] = [(G.gap >= t / 100).sum() for t in tab["gap >="]]; tab["share of games, %"] = 100 * tab.games / len(G)
tab
""")
md("## 2. Does the market overshoot? Implied remaining points vs what was scored")
code("""
G["label"] = G.event.str.replace("KXNCAAMBTOTAL-", "") + "  H1 " + G.H1.astype(int).astype(str) + "  I " + G.I.round(1).astype(str) + "  final " + G.final_total.astype(int).astype(str)
fig = px.scatter(G, x="rem_implied", y="rem_actual", color=100 * G.gap, color_continuous_scale="Turbo", range_color=(0, 60), hover_name="label",
                 hover_data={"rem_implied": ":.1f", "rem_actual": ":.0f"}, labels={"color": "gap %"})
lo, hi = G.rem_implied.min() - 5, G.rem_implied.max() + 5
fig.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", line=dict(color=WHITE, dash="dash"), name="market median = actual"))
fig.update_layout(**LAYOUT, title="2nd-half points: market-implied (x) vs actual (y)", xaxis_title="implied 2nd-half points (I - H1)", yaxis_title="actual 2nd-half points (final - H1)", height=520)
fig.show()
""")
md("### Gap bands (10 points), game-clustered 95% intervals. `miss = final - I`: positive means MORE scoring than the market's 50% line.")
code("""
order = ["<0", "0-10", "10-20", "20-30", "30-40", "40-50", "50+"]
rows = []
for b in order:
    g = G[G.band == b]; lo_, hi_ = boot_mean(g.miss)
    rows.append(dict(band=b, games=len(g), mean_miss=g.miss.mean(), ci_lo=lo_, ci_hi=hi_, under_share=g.under_I.mean(), mean_2H_rate=g.h2_rate.mean(), mean_implied_rate=g.implied_rate.mean(), mean_H1_rate=g.h1_rate.mean()))
B = pd.DataFrame(rows)
fig = go.Figure(go.Bar(x=B.band, y=B.mean_miss, error_y=dict(type="data", symmetric=False, array=B.ci_hi - B.mean_miss, arrayminus=B.mean_miss - B.ci_lo), marker_color=[GREEN if v > 0 else RED for v in B.mean_miss], text=B.games, textposition="outside"))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, title="Actual final total minus the market's median, by pace-gap band (label = games)", xaxis_title="pace gap at the half", yaxis_title="points (final - I)", height=420)
fig.show(); B
""")
md("## 3. The games with a gap of 50% or more (every one of them)")
code("""
X = G[G.gap >= .5].sort_values("gap", ascending=False)
show = X[["date", "event", "H1", "I", "gap", "final_total", "miss", "margin", "pace40", "ppp", "ppa", "xpa", "luck_pts", "tp_pct", "fta_rate", "fouls", "surprise", "vol_med", "mkt_sd", "spread_med"]].copy()
show["event"] = show.event.str.replace("KXNCAAMBTOTAL-", ""); show["gap"] = 100 * show.gap
show.rename(columns={"gap": "gap %", "H1": "H1 pts", "I": "mkt total", "final_total": "final", "spread_med": "spread c (median)"}).round(2)
""")
code("""
fig = go.Figure()
fig.add_trace(go.Scatter(x=X.gap * 100, y=X.miss, mode="markers+text", text=X.event.str.replace("KXNCAAMBTOTAL-26NOV", ""), textposition="top center", marker=dict(size=12, color=[GREEN if v > 0 else RED for v in X.miss]),
                         hovertext=X.label, name="games >= 50%"))
fig.add_hline(y=0, line_color=WHITE); fig.add_hline(y=X.miss.mean(), line_dash="dash", line_color=AMBER, annotation_text=f"mean {X.miss.mean():+.1f}")
fig.update_layout(**LAYOUT, title=f"The {len(X)} games with gap >= 50%: how far the final landed from the market's line", xaxis_title="gap, %", yaxis_title="final - I (points)", height=460)
fig.show()
print(f"under the market line: {int(X.under_I.sum())} of {len(X)} ({100*X.under_I.mean():.0f}%); mean miss {X.miss.mean():+.2f} pts (95% {boot_mean(X.miss)[0]:+.1f}..{boot_mean(X.miss)[1]:+.1f}); median {X.miss.median():+.1f}")
""")
md("## 4. Features: what is different about 50%+ halves, and what explains the miss?")
code("""
FEATS = ["H1", "pace40", "ppp", "ppa", "xpa", "luck_ppa", "luck_pts", "tp_pct", "p2_pct", "fta_rate", "fouls", "abs_margin", "surprise", "pre_total", "vol_med", "mkt_sd", "spread_med", "n_strikes"]
hi_, lo_ = G[G.gap >= .5], G[G.gap < .5]
rows = []
for f in FEATS:
    a, b = hi_[f].dropna(), lo_[f].dropna()
    p = stats.mannwhitneyu(a, b).pvalue if len(a) > 2 and len(b) > 2 else np.nan
    rows.append(dict(feature=f, mean_gap50=a.mean(), mean_rest=b.mean(), diff=a.mean() - b.mean(), z=(a.mean() - b.mean()) / (b.std() / np.sqrt(len(a))) if len(a) else np.nan, mannwhitney_p=p, n_gap50=len(a)))
F = pd.DataFrame(rows); F
""")
code("""
fig = go.Figure()
for f, nm in (("pace40", "possessions per 40 (H1 x 2)"), ("ppp", "points per possession"), ("tp_pct", "3P% (1st half)"), ("fta_rate", "FTA per FGA")):
    fig.add_trace(go.Box(y=lo_[f], name=nm + " | rest", marker_color=BLUE, boxpoints=False, legendgroup=f))
    fig.add_trace(go.Box(y=hi_[f], name=nm + " | gap>=50", marker_color=AMBER, boxpoints="all", jitter=.4, legendgroup=f))
fig.update_layout(**LAYOUT, title="Slow tempo or cold shooting? 1st-half features, gap >= 50% (amber) vs the rest (blue)", height=480, showlegend=False)
fig.show()
""")
code("""
# What explains `miss` (final - market median)? Spearman rank correlations, all games and the high-gap subset, with game-bootstrap intervals.
def spear(df, f):
    d = df[[f, "miss"]].dropna()
    if len(d) < 15: return (np.nan, np.nan, np.nan, len(d))
    r = stats.spearmanr(d[f], d.miss)[0]; bs = []
    for _ in range(1500):
        s = d.sample(len(d), replace=True, random_state=int(rng.integers(1e9))); bs.append(stats.spearmanr(s[f], s.miss)[0])
    return (r, *np.nanpercentile(bs, [2.5, 97.5]), len(d))
rows = []
for f in ["gap", *FEATS]:
    for nm, df in (("all games", G), ("gap >= 30%", G[G.gap >= .3])):
        r, lo, hi, n = spear(df, f); rows.append(dict(feature=f, subset=nm, rho=r, ci_lo=lo, ci_hi=hi, n=n, ci_excludes_0=bool(lo > 0 or hi < 0)))
R = pd.DataFrame(rows).pivot(index="feature", columns="subset", values=["rho", "ci_lo", "ci_hi", "n"]); R
""")
md("## 5. Trade view: buying NO (the under) at the half, in 50%+ games vs the rest. Entry = NO bid assumed filled, maker fee in, hold to settlement")
code("""
E["money"] = pd.cut(E.atm_offset, [-99, -2, -1, 0, 1, 99], labels=["OTM2+", "OTM1", "ATM", "ITM1", "ITM2+"]).astype(str)
E["px_bin"] = pd.cut(E.entry_c, [0, 25, 35, 45, 55, 65, 75, 90, 100], right=False).astype(str)
E["hi_gap"] = E.gap >= .5
def cell(df, label):
    gm = df.groupby("espn_id").pnl_settle_c.mean()                              # one outcome per game: average over that game's strikes in the cell
    lo, hi = boot_mean(gm)
    return dict(cell=label, games=gm.size, entries=len(df), win_rate=df.no_wins.mean(), mean_entry_c=df.entry_c.mean(), net_settle_c=gm.mean(), ci_lo=lo, ci_hi=hi)
rows = []
for m in ["OTM2+", "OTM1", "ATM", "ITM1", "ITM2+"]:
    for hg, nm in ((True, "gap >= 50%"), (False, "gap < 50%")):
        d = E[(E.money == m) & (E.hi_gap == hg)]
        if len(d): rows.append(dict(money=m, group=nm, **cell(d, m)))
T1 = pd.DataFrame(rows).drop(columns="cell"); T1
""")
code("""
# Price-matched view: the same NO entry-price bins, high gap vs everything else.
rows = []
for pb in ["[25, 35)", "[35, 45)", "[45, 55)", "[55, 65)", "[65, 75)", "[75, 90)"]:
    for hg, nm in ((True, "gap >= 50%"), (False, "gap < 50%")):
        d = E[(E.px_bin == pb) & (E.hi_gap == hg)]
        if len(d) >= 5: rows.append(dict(px_bin=pb, group=nm, **cell(d, pb)))
T2 = pd.DataFrame(rows).drop(columns="cell")
fig = go.Figure()
for nm, col in (("gap >= 50%", AMBER), ("gap < 50%", BLUE)):
    t = T2[T2.group == nm]; fig.add_trace(go.Bar(x=t.px_bin, y=t.net_settle_c, name=nm, marker_color=col, error_y=dict(type="data", symmetric=False, array=t.ci_hi - t.net_settle_c, arrayminus=t.net_settle_c - t.ci_lo), text=t.games, textposition="outside"))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, barmode="group", title="Net settlement P&L per contract (cents) by NO entry price: gap >= 50% vs rest (label = games)", xaxis_title="NO entry price (bid, cents)", yaxis_title="net cents per contract", height=440)
fig.show(); T2
""")
md("### After entry: how the NO bid moves (mean change in cents vs the entry bid; taker fee on exit not included). Games with gap >= 50%.")
code("""
H = E[E.hi_gap]; hz = [("30 s", "d30_c"), ("1 min", "d60_c"), ("3 min", "d180_c"), ("5 min", "d300_c"), ("next timeout", "dnto_c")]
fig = go.Figure()
for m in ["OTM1", "ATM", "ITM1", "ITM2+"]:
    d = H[H.money == m]
    if len(d) >= 10: fig.add_trace(go.Scatter(x=[h for h, _ in hz], y=[d[c].mean() for _, c in hz], mode="lines+markers", name=f"{m} (n={len(d)}, {d.espn_id.nunique()} games)"))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, title="Mean change in the NO bid after the half, gap >= 50%", yaxis_title="cents vs entry bid", height=400); fig.show()
pd.DataFrame({h: [H[c].mean(), H[c].median(), (H[c] >= 10).mean() * 100, (H[c] <= -10).mean() * 100] for h, c in hz}, index=["mean c", "median c", "% entries +10c or more", "% entries -10c or less"])
""")
md("""
## 5b. PPA and xPA: was the cold half cold shooting or bad shots?
**PPA** = points per shot attempt = first-half points / (FGA + 0.44 FTA). **xPA** = the points per attempt league-average finishing would have produced on *this game's shot mix* (2-point, 3-point and free-throw attempts at the season's league 2P%, 3P%, FT%, leave-one-game-out). **luck = PPA - xPA** (per attempt) and `luck_pts = luck x attempts`, the first-half points above (+) or below (-) league-average finishing. xPA is a description of the half (season-wide rates), not an ex-ante forecast.
""")
code("""
W = G.dropna(subset=["ppa", "xpa"]).copy()
fig = px.scatter(W, x="xpa", y="ppa", color=100 * W.gap, color_continuous_scale="Turbo", range_color=(0, 60), hover_name="label", labels={"color": "gap %"})
lo, hi = min(W.xpa.min(), W.ppa.min()) - .02, max(W.xpa.max(), W.ppa.max()) + .02
fig.add_trace(go.Scatter(x=[lo, hi], y=[lo, hi], mode="lines", line=dict(color=WHITE, dash="dash"), name="league-average finishing"))
fig.update_layout(**LAYOUT, title="Points per attempt: actual (y) vs expected from the shot mix (x)", xaxis_title="xPA", yaxis_title="PPA", height=480); fig.show()
LB = W.groupby("band").agg(games=("ppa", "size"), PPA=("ppa", "mean"), xPA=("xpa", "mean"), luck_pts=("luck_pts", "mean")).reindex(order); LB
""")
code("""
fig = go.Figure(go.Bar(x=LB.index, y=LB.luck_pts, marker_color=[GREEN if v > 0 else RED for v in LB.luck_pts], text=LB.games, textposition="outside"))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, title="First-half points above/below league-average finishing, by gap band (label = games)", xaxis_title="gap band", yaxis_title="luck, points", height=380); fig.show()
rows = []
for nm, d in (("all games", W), ("gap >= 30%", W[W.gap >= .3]), ("gap >= 50%", W[W.gap >= .5])):
    r, lo_, hi_, n = spear(d, "luck_pts"); rows.append(dict(subset=nm, n=n, rho_luck_vs_miss=r, ci_lo=lo_, ci_hi=hi_))
pd.DataFrame(rows)
""")
md("""
## 5c. The selection you asked for: in-the-money NO strikes at the half with the NO best bid between 40 and 75 cents
**ITM** = a strike above the one nearest 50c NO (`atm_offset >= 1`, frozen at the half). Entry = the NO best bid, assumed filled, maker fee in, hold to settlement. Every game contributes one outcome: the average over its qualifying strikes.
""")
code("""
SEL = E[(E.atm_offset >= 1) & E.entry_c.between(40, 75)].merge(G[["espn_id", "luck_pts", "luck_ppa", "ppa", "xpa", "miss", "H1", "final_total"]], on="espn_id")
PG = SEL.groupby("espn_id").agg(pnl=("pnl_settle_c", "mean"), gap=("gap", "first"), band=("band", "first"), win=("no_wins", "mean"), entry=("entry_c", "mean"), n_strikes=("pnl_settle_c", "size"), nto=("dnto_c", "mean"), luck=("luck_pts", "first"), split=("split", "first"), miss=("miss", "first"))
print(f"{len(SEL):,} qualifying entries in {PG.shape[0]} games; mean NO bid {SEL.entry_c.mean():.1f}c; win rate {SEL.no_wins.mean():.1%}; mean net {SEL.pnl_settle_c.mean():+.2f}c per contract (entries), {PG.pnl.mean():+.2f}c (equal game weights)")
def row(x, nm): lo, hi = boot_mean(x.pnl); return dict(group=nm, games=len(x), win_rate=x.win.mean(), mean_NO_bid_c=x.entry.mean(), net_settle_c=x.pnl.mean(), ci_lo=lo, ci_hi=hi, bid_change_to_next_timeout_c=x.nto.mean())
rows = [row(PG[PG.band == b], f"gap {b}") for b in order if (PG.band == b).any()]
rows += [row(PG[PG.gap >= t], f"gap >= {int(100 * t)}% (all)") for t in (.3, .4, .5)] + [row(PG[PG.gap < .5], "gap < 50% (rest)")]
pd.DataFrame(rows)
""")
code("""
fig = go.Figure(go.Bar(x=[r["group"] for r in rows[:7]], y=[r["net_settle_c"] for r in rows[:7]], marker_color=BLUE, text=[r["games"] for r in rows[:7]], textposition="outside",
                       error_y=dict(type="data", symmetric=False, array=[r["ci_hi"] - r["net_settle_c"] for r in rows[:7]], arrayminus=[r["net_settle_c"] - r["ci_lo"] for r in rows[:7]])))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, title="ITM NO at 40-75c, held to settlement: net cents per contract by gap band (label = games)", yaxis_title="net cents per contract", height=420); fig.show()
SEL["depth"] = np.where(SEL.atm_offset == 1, "ITM1", "ITM2+")
d1 = SEL.groupby("depth").agg(entries=("pnl_settle_c", "size"), games=("espn_id", "nunique"), win_rate=("no_wins", "mean"), mean_NO_bid_c=("entry_c", "mean"), net_settle_c=("pnl_settle_c", "mean"))
d2 = PG.groupby("split").apply(lambda x: pd.Series(row(x, "")), include_groups=False).drop(columns="group"); display(d1); d2
""")
code("""
PG["luck_tercile"] = pd.qcut(PG.luck, 3, labels=["cold finishing", "middle", "hot finishing"])
LT = pd.DataFrame([dict(tercile=t, **{k: v for k, v in row(x, t).items() if k != "group"}) for t, x in PG.groupby("luck_tercile", observed=True)])
LT
""")

md("""
## 5d. Does the gap revert? Following the gap through the second half
Gap(t) uses the same definition at every moment: `[(I(t) - S(t)) / left(t)] / [S(t) / (40 - left(t))] - 1`, with the market-implied total `I(t)` from the ladder at that moment and the live score. Time is game minutes left (the half is a ~15 minute wall-clock pause, so wall minutes would mislead). 15 games whose first path block does not reproduce the halftime table are dropped.
""")
code("""
import math
P = pd.read_parquet("data/gap_paths_1h.parquet").rename(columns={"I0": "I0p", "S0": "S0p"}); EM = pd.read_parquet("data/entry_moves_1h.parquet")
X = G.merge(P, on="espn_id"); X = X[(X.gap0 - X.gap).abs() <= 0.02].copy()
X["hb"] = pd.cut(X.gap, [-9, 0, .15, .3, .5, 9], labels=["<0", "0-15", "15-30", "30-50", "50+"], right=False)
print(f"{len(X)} games with a gap path ({len(G) - len(X)} of {len(G)} dropped: no path or mismatch)")
LV = [("half (20 left)", "gap"), ("15 left", "gap_L15"), ("10 left", "gap_L10"), ("5 left", "gap_L5"), ("2 left", "gap_L2")]
def lvl(df): return pd.Series({nm: df[c].mean() for nm, c in LV} | {"games": len(df)})
T3 = X.groupby("hb", observed=True).apply(lvl, include_groups=False); T3.loc["all games"] = lvl(X); T3
""")
code("""
fig = go.Figure()
for b, col in zip(["<0", "0-15", "15-30", "30-50", "50+"], ["#6b9bff", "#2fd27a", "#ffb938", "#ff8a4c", "#ff5c5c"]):
    d = X[X.hb == b]; fig.add_trace(go.Scatter(x=[20, 15, 10, 5, 2], y=[100 * d[c].mean() for _, c in LV], mode="lines+markers", name=f"gap at the half {b} (n={len(d)})", line=dict(color=col)))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, title="Average gap by game minutes left, grouped by the gap at the half", xaxis_title="regulation minutes left", xaxis_autorange="reversed", yaxis_title="gap, %", height=460); fig.show()
""")
code("""
# Persistence: gap(t) = a + b x gap(half). b near 1 = the gap persists; b near 0 = it forgets. The fixed point a / (1 - b) is where it drifts to.
rows = []
for L in (15, 10, 5):
    d = X[["gap", f"gap_L{L}"]].dropna(); b, a = np.polyfit(d.gap, d[f"gap_L{L}"], 1)
    bs = [np.polyfit(*d.sample(len(d), replace=True, random_state=int(rng.integers(1e9))).values.T, 1)[0] for _ in range(1000)]
    rows.append(dict(minutes_left=L, games=len(d), slope_b=b, slope_lo=np.percentile(bs, 2.5), slope_hi=np.percentile(bs, 97.5), intercept_a=a, fixed_point=a / (1 - b), corr=np.corrcoef(d.gap, d[f"gap_L{L}"])[0, 1]))
pd.DataFrame(rows)
""")
code("""
H = X[X.gap >= .5]; rows = []
for nm, c in LV[1:]:
    d = H[c].dropna(); rows.append({"time": nm, "games": len(d), "mean gap %": 100 * d.mean(), "median gap %": 100 * d.median(), "share below 15%": 100 * (d < .15).mean(), "share below 25%": 100 * (d < .25).mean(), "share still >= 50%": 100 * (d >= .5).mean()})
fig = go.Figure()
for _, r in H.iterrows(): fig.add_trace(go.Scatter(x=[20, 15, 10, 5], y=[100 * r[c] for _, c in LV[:4]], mode="lines", line=dict(color="rgba(255,185,56,.35)", width=1), showlegend=False, hovertext=r.label))
fig.add_trace(go.Scatter(x=[20, 15, 10, 5], y=[100 * H[c].mean() for _, c in LV[:4]], mode="lines+markers", line=dict(color=WHITE, width=3), name="mean"))
fig.update_layout(**LAYOUT, title="The games that started at 50%+: each one's gap through the second half", xaxis_title="regulation minutes left", xaxis_autorange="reversed", yaxis_title="gap, %", height=440); fig.show()
pd.DataFrame(rows)
""")
md("""
## 5e. When the gap moves, does the NO price follow?
For the ITM, NO-bid-40-75c entries at the half, compare the NO bid at 15, 10 and 5 minutes left with the entry bid, against how the gap changed. `dI` is the move in the market-implied total (a repricing); the gap also moves when the score moves. This is contemporaneous: it says what moved together, not what predicts the next move.
""")
code("""
SELM = EM[(EM.atm_offset >= 1) & EM.entry_c.between(40, 75)].merge(X[["espn_id", "split", "gap", "I", "H1", "gap_L15", "I_L15", "gap_L10", "I_L10", "gap_L5", "I_L5"]], on="espn_id")
rows, qrows = [], []
for L in (15, 10, 5):
    d = SELM.dropna(subset=[f"bid_L{L}", f"gap_L{L}"]).copy(); d["dbid"] = d[f"bid_L{L}"] - d.entry_c; d["dgap"] = 100 * (d[f"gap_L{L}"] - d.gap); d["dI"] = d[f"I_L{L}"] - d.I
    pg = d.groupby("espn_id").agg(dbid=("dbid", "mean"), dgap=("dgap", "first"), dI=("dI", "first"), g0=("gap", "first"))
    rows.append(dict(minutes_left=L, games=len(pg), mean_dbid_c=pg.dbid.mean(), rho_dgap_dbid=stats.spearmanr(pg.dgap, pg.dbid)[0], rho_dI_dbid=stats.spearmanr(pg.dI, pg.dbid)[0]))
    pg["quartile"] = pd.qcut(pg.dgap, 4, labels=["gap fell most", "fell a little", "rose a little", "rose most"])
    for q, x in pg.groupby("quartile", observed=True):
        lo, hi = boot_mean(x.dbid); qrows.append(dict(minutes_left=L, quartile=q, games=len(x), d_gap_pp=x.dgap.mean(), d_implied_total=x.dI.mean(), d_NO_bid_c=x.dbid.mean(), ci_lo=lo, ci_hi=hi))
Q = pd.DataFrame(qrows)
fig = go.Figure()
for L, col in zip((15, 10, 5), ("#6b9bff", "#ffb938", "#ff5c5c")):
    q = Q[Q.minutes_left == L]; fig.add_trace(go.Bar(x=q.quartile, y=q.d_NO_bid_c, name=f"{L} min left", marker_color=col, error_y=dict(type="data", symmetric=False, array=q.ci_hi - q.d_NO_bid_c, arrayminus=q.d_NO_bid_c - q.ci_lo)))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, barmode="group", title="Change in the NO bid since the half, by how the gap changed (quartiles of the gap change)", yaxis_title="cents vs the entry bid", height=440); fig.show()
display(pd.DataFrame(rows)); Q
""")
code("""
# The games that started at 50%+ only (10 minutes left): did the gap close, and what did the NO bid do?
d = SELM[SELM.gap >= .5].dropna(subset=["bid_L10", "gap_L10"]).copy(); d["dbid"] = d.bid_L10 - d.entry_c; d["dgap"] = 100 * (d.gap_L10 - d.gap)
pg = d.groupby("espn_id").agg(dbid=("dbid", "mean"), dgap=("dgap", "first"))
print(f"{len(pg)} games; mean gap change {pg.dgap.mean():+.1f} pp; mean NO-bid change {pg.dbid.mean():+.2f}c (95% {boot_mean(pg.dbid)[0]:+.1f}..{boot_mean(pg.dbid)[1]:+.1f}); Spearman(gap change, NO-bid change) = {stats.spearmanr(pg.dgap, pg.dbid)[0]:+.2f}")
""")
md("""
## 5f. Does the later gap level, or a gap that has already closed, predict returns? (enter later at the NO bid, hold to settlement)
Same strikes (ITM at the half), but entering when 15, 10 or 5 minutes are left, if the NO bid is then 40-75c. Entry = that bid assumed filled, maker fee in. One outcome per game.
""")
code("""
def fee_c(p, n=100):
    p = p / 100; return math.ceil(round(0.0175 * n * p * (1 - p) * 100, 6)) / n if 0 < p < 1 else 0.0
rows, rows2 = [], []
for L in (15, 10, 5):
    d = SELM.dropna(subset=[f"bid_L{L}", f"gap_L{L}"]).copy(); d = d[d[f"bid_L{L}"].between(40, 75)]
    d["pnl"] = 100 * d.no_wins - d[f"bid_L{L}"] - d[f"bid_L{L}"].map(fee_c); d["dgap"] = 100 * (d[f"gap_L{L}"] - d.gap)
    pg = d.groupby("espn_id").agg(pnl=("pnl", "mean"), g=(f"gap_L{L}", "first"), dg=("dgap", "first"), bid=(f"bid_L{L}", "mean"), win=("no_wins", "mean"), split=("split", "first"))
    pg["level"] = pd.cut(pg.g, [-9, .1, .25, .4, .6, 9], labels=["<10%", "10-25%", "25-40%", "40-60%", "60%+"])
    for k, x in pg.groupby("level", observed=True):
        if len(x) >= 5: lo, hi = boot_mean(x.pnl); rows.append(dict(minutes_left=L, gap_then=k, games=len(x), mean_bid_c=x.bid.mean(), win_rate=x.win.mean(), net_c=x.pnl.mean(), ci_lo=lo, ci_hi=hi))
    pg["change"] = pd.qcut(pg.dg, 3, labels=["gap fell", "flat", "gap rose"])
    for k, x in pg.groupby("change", observed=True): lo, hi = boot_mean(x.pnl); rows2.append(dict(minutes_left=L, since_half=k, games=len(x), net_c=x.pnl.mean(), ci_lo=lo, ci_hi=hi))
    for sp, x in pg.groupby("split"): lo, hi = boot_mean(x.pnl); rows2.append(dict(minutes_left=L, since_half=f"all, {sp}", games=len(x), net_c=x.pnl.mean(), ci_lo=lo, ci_hi=hi))
display(pd.DataFrame(rows)); pd.DataFrame(rows2)
""")

exec(open(Path(__file__).with_name("new_sections.py")).read(), globals())

md("## 6. Is any of this stable across time? DEV (11-03..11-17), EVAL1 (11-18..23), EVAL2 (recorder 11-26/27)")
code("""
rows = []
for sp, d in G.groupby("split"):
    for nm, x in (("all games", d), ("gap >= 30%", d[d.gap >= .3]), ("gap >= 50%", d[d.gap >= .5])):
        lo, hi = boot_mean(x.miss); rows.append(dict(split=sp, subset=nm, games=len(x), mean_miss=x.miss.mean(), ci_lo=lo, ci_hi=hi, under_share=x.under_I.mean()))
pd.DataFrame(rows)
""")
code("""
# Worked examples that are NOT in the panel (11-28 recorder games, trades discussed in this thread). Values from the halfbot log / ESPN, shown for orientation only.
ex = pd.DataFrame([dict(game="Delaware State @ NC A&T (your 11-28 trade)", H1=52, I=126.5, final=133), dict(game="Villanova @ Kansas (halftime S=52, I~134.5)", H1=52, I=134.5, final=np.nan)])
ex["gap %"] = 100 * (ex.I / ex.H1 - 2); ex["miss"] = ex.final - ex.I; ex
""")

if CONCL.exists(): md(CONCL.read_text())
nb.cells = C; nb.metadata["kernelspec"] = {"display_name": "Python 3", "language": "python", "name": "python3"}
nbf.write(nb, Path(__file__).resolve().parents[1] / "pace_gap_1h.ipynb"); print("wrote notebook", len(C), "cells")
