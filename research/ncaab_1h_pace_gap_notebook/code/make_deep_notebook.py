"""Generate deep_itm_normal_model.ipynb (the owner's deep-ITM NO rule, fill-calibrated). Own generator; does not touch the other notebooks' generators."""
import nbformat as nbf
from pathlib import Path
NB = Path(__file__).resolve().parents[1]; nb = nbf.v4.new_notebook(); C = []
def md(s): C.append(nbf.v4.new_markdown_cell(s.strip()))
def code(s): C.append(nbf.v4.new_code_cell(s.strip()))
CONCL = Path(__file__).with_name("deep_conclusions.md")
md("""
# Deeply in-the-money NO on NCAAB totals: your rule, with realistic fills
**Question.** You observe that deeply ITM NO entries (about 3 ladder steps above the 50/50 strike, NO bid >= 59c) hit at a very high rate, and you enter when the market's implied total disagrees with the game's own scoring structure by enough sigmas. Is there a tangible edge once fills are realistic?
**Frozen spec:** `deep_itm_v1/SPEC.md` (sha256 in `deep_itm_v1/FREEZE.sha256`, written before any result). Entries assume nothing about queue position except where stated; fills come from trade prints (strict = swept, optimistic = at or through). Samples: DEV 11-03..11-17 (all fitting and the threshold choice), EVAL 11-18..11-23 (once), EVAL2 = recorder games 11-26..11-28 excluding every game you traded. **Your own trades are development examples only.**
""")
code("""
import sys, glob, json, math
sys.path.insert(0, "code")
import numpy as np, pandas as pd, plotly.graph_objects as go, plotly.express as px, plotly.io as pio
from deep_backtest import ev_columns, base_mask, summarize, fee
import deep_model as M
pio.renderers.default = "notebook_connected"; pd.options.display.float_format = "{:,.2f}".format; pd.options.display.max_columns = 50; pd.options.display.width = 220
NAVY, WHITE, GREEN, RED, AMBER, BLUE = "#0b142a", "#f5f7fc", "#2fd27a", "#ff5c5c", "#ffb938", "#6b9bff"
LAYOUT = dict(template="plotly_dark", paper_bgcolor=NAVY, plot_bgcolor=NAVY, font=dict(family="Inter, system-ui, sans-serif", color=WHITE), margin=dict(l=60, r=20, t=50, b=50))
rng = np.random.default_rng(3)
D = ev_columns(pd.read_parquet("data/deep_scored.parquet")); SP = ["DEV", "EVAL", "EVAL2"]
BASE = base_mask(D, steps=3, minbid=59, spread=4)
B = D[BASE]
print(f"{len(D):,} strike-level entries in {D.espn_id.nunique()} games; the rule (>= 3 steps above ATM, NO bid >= 59c, spread <= 4c, quote age <= 60 s) selects {len(B):,} entries in {B.espn_id.nunique()} games")
pd.DataFrame({"games with a ladder": D.groupby("split").espn_id.nunique(), "games with a rule entry": B.groupby("split").espn_id.nunique(), "rule entries": B.groupby("split").size(), "mean NO bid, c": B.groupby("split").bid.mean(), "mean spread, c": B.groupby("split").spread.mean(), "hit rate (NO wins)": B.groupby("split").no_wins.mean()})
""")
md("""
## 1. The model: remaining points ~ Normal(mu, sigma). Is the normal right?
mu from a ridge regression on the game's own state (score, minutes left, pace so far, pregame total, margin, first-half score), sigma from DEV residuals, per window. `D = market-implied total - (score + mu)`: in points and in sigmas. Below: the DEV standardised residuals against the normal. Heavy right tails late in the game (fouling, overtime) mean the normal under-states the probability of a high final total there; the empirical-CDF version is carried alongside.
""")
code("""
N = pd.read_csv("data/deep_normality.csv"); order = ["1H12", "1H6", "HALF", "2H16", "2H12", "2H8", "2H5", "2H3"]; N = N.set_index("window").loc[order].reset_index()
N["normal?"] = np.where((N.excess_kurtosis > 1.0) | ((N.left_tail_5pct - .05).abs() > .02) | ((N.right_tail_5pct - .05).abs() > .02), "NO (use empirical)", "ok")
display(N[["window", "n", "sigma", "skew", "excess_kurtosis", "left_tail_5pct", "right_tail_5pct", "q1", "q5", "q95", "q99", "normal?"]])
from math import erf, sqrt
qs = [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99]; zn = [-2.326, -1.645, -0.674, 0, 0.674, 1.645, 2.326]
fig = go.Figure(); fig.add_trace(go.Scatter(x=zn, y=zn, mode="lines", line=dict(color=WHITE, dash="dash"), name="normal"))
for w, col in zip(order, px.colors.sequential.Turbo[::2]): fig.add_trace(go.Scatter(x=zn, y=[N.set_index("window").loc[w, f"q{int(q * 100)}"] for q in qs], mode="lines+markers", name=w))
fig.update_layout(**LAYOUT, title="DEV standardised residuals vs normal quantiles (QQ)", xaxis_title="normal quantile", yaxis_title="residual quantile", height=440); fig.show()
""")
md("""
## 2. Does deep-ITM NO "hit" at a high rate, and is it more than the price says?
`hit` = NO wins at settlement. The headline is win rate against the price paid (the bid). A 90% hit rate bought at 89c is not an edge; the question is the gap, and whether the model's probability explains it.
""")
code("""
B = B.copy(); B["pbin"] = pd.cut(B.bid, [59, 70, 80, 90, 95, 100], right=False, labels=["59-69", "70-79", "80-89", "90-94", "95+"]); rows = []
for sp in SP:
    for b, x in B[B.split == sp].groupby("pbin", observed=True):
        if x.espn_id.nunique() < 5: continue
        g = x.groupby("espn_id").agg(win=("no_wins", "mean"), bid=("bid", "mean"), pn=("p_norm", "mean"), pe=("p_emp", "mean")); r = summarize(x, ["ev_k1_assumed", "ev_mid", "ev_ask"], B=1000)
        rows.append({"sample": sp, "NO bid": b, "games": r["games"], "entries": r["entries"], "price paid (bid), c": g.bid.mean(), "hit rate %": 100 * g.win.mean(), "hit - price, pts": 100 * g.win.mean() - g.bid.mean(), "model P(NO) normal %": 100 * g.pn.mean(), "model P(NO) empirical %": 100 * g.pe.mean(),
                     "net at bid+1, fill assumed": r["ev_k1_assumed"], "net at mid": r["ev_mid"], "net at ask": r["ev_ask"], "ask lo": r["ev_ask_lo"], "ask hi": r["ev_ask_hi"]})
CAL = pd.DataFrame(rows); fig = go.Figure()
for sp, col in zip(SP, (BLUE, AMBER, GREEN)):
    c = CAL[CAL["sample"] == sp]; fig.add_trace(go.Bar(x=c["NO bid"].astype(str), y=c["hit - price, pts"], name=sp, marker_color=col))
fig.add_hline(y=0, line_color=WHITE); fig.update_layout(**LAYOUT, barmode="group", title="Hit rate minus price paid, deep-ITM NO (percentage points), by price bin", height=400); fig.show(); CAL
""")
md("""
## 3. Net cents at each entry price, with realistic fills
Same entries, same outcomes, held to settlement, net of fees. **bid / +1 / +2 assumed** = a resting bid (b, b+1c, b+2c) that is assumed to fill. **strict / optimistic 5 min** = the same orders with fills taken from prints (unfilled = 0, partial fills from cumulative print volume). **mid** is a reference; **ask** is a taker entry. Per-game means; intervals are game-clustered.
""")
code("""
def row(x, name, sp):
    cols = ["ev_k0_assumed", "ev_k1_assumed", "ev_k2_assumed", "ev_k0_s_300", "ev_k1_s_300", "ev_k2_s_300", "ev_k1_o_300", "ev_k1_s_end", "ev_mid", "ev_ask", "fill_k1_s_300"]
    r = summarize(x, cols, B=1000); return {"set": name, "sample": sp, "games": r["games"], "entries": r["entries"], "bid assumed": r["ev_k0_assumed"], "+1 assumed": r["ev_k1_assumed"], "+2 assumed": r["ev_k2_assumed"], "bid strict 5m": r["ev_k0_s_300"], "+1 strict 5m": r["ev_k1_s_300"], "+2 strict 5m": r["ev_k2_s_300"],
                   "+1 optimistic 5m": r["ev_k1_o_300"], "+1 strict to game end": r["ev_k1_s_end"], "mid": r["ev_mid"], "ASK": r["ev_ask"], "ASK lo": r["ev_ask_lo"], "ASK hi": r["ev_ask_hi"], "+1 strict 5m lo": r["ev_k1_s_300_lo"], "+1 strict 5m hi": r["ev_k1_s_300_hi"], "fill share +1 strict 5m": r["fill_k1_s_300"]}
R = [row(B[B.split == sp], "all rule entries (no signal)", sp) for sp in SP]; R.append(row(B[B.split != "DEV"], "all rule entries (no signal)", "EVAL+EVAL2")); pd.DataFrame(R)
""")
md("""
## 4. The signal: market total above the model total (in sigmas). Threshold grid chosen on DEV only
Pre-declared grid `D/sigma >= none, 0, 0.25, 0.5, 0.75`; chosen = the DEV threshold with the best net at the **ask** among those with >= 100 unique DEV games (frozen in the spec). Then all five are shown on EVAL and EVAL2, and the paired difference vs the same games' unsignalled entries tells us whether conditioning helps.
""")
code("""
TH = [None, 0.0, 0.25, 0.5, 0.75]; rows = []; paired = []
def sel(x, th): return x if th is None else x[x.D_sig >= th]
for th in TH:
    for sp in SP + ["EVAL+EVAL2"]:
        x = B[B.split == sp] if sp != "EVAL+EVAL2" else B[B.split != "DEV"]; s = sel(x, th)
        if s.espn_id.nunique() < 5: continue
        r = row(s, "none" if th is None else f"D/sigma >= {th}", sp); rows.append(r)
        if th is not None:
            a = x.groupby("espn_id")[["ev_ask", "ev_k1_s_300", "ev_k1_assumed"]].mean(); g = s.groupby("espn_id")[["ev_ask", "ev_k1_s_300", "ev_k1_assumed"]].mean(); d = (g - a.loc[g.index]); out = {"threshold": th, "sample": sp, "games with a signal entry": len(g), "share of base games": len(g) / x.espn_id.nunique()}
            for c, nm in (("ev_ask", "ask"), ("ev_k1_s_300", "+1 strict 5m"), ("ev_k1_assumed", "+1 assumed")):
                v = d[c].dropna().values; m = v[rng.integers(0, len(v), (2000, len(v)))].mean(1) if len(v) > 2 else [np.nan, np.nan]; out[f"signal minus all, {nm}"] = v.mean(); out[f"{nm} lo"], out[f"{nm} hi"] = np.percentile(m, [2.5, 97.5])
            paired.append(out)
G = pd.DataFrame(rows); dev = G[G["sample"] == "DEV"].copy(); ok = dev[(dev.games >= 100)]; best = ok.loc[ok.ASK.idxmax(), "set"] if len(ok) else None
print("DEV threshold chosen by net at the ask (>= 100 games):", best, "| its DEV ask result:", float(ok.ASK.max()) if len(ok) else None)
display(G[["set", "sample", "games", "entries", "bid assumed", "+1 assumed", "+1 strict 5m", "+1 strict 5m lo", "+1 strict 5m hi", "mid", "ASK", "ASK lo", "ASK hi"]])
pd.DataFrame(paired)
""")
md("""
### Calibration by signal bucket: does the model probability (or the price) explain the hit rate?
""")
code("""
B2 = B.copy(); B2["bucket"] = pd.cut(B2.D_sig, [-9, -1, -0.5, 0, 0.5, 1, 9], labels=["< -1", "-1..-0.5", "-0.5..0", "0..0.5", "0.5..1", "> 1"]); rows = []
for sp in SP + ["EVAL+EVAL2"]:
    x0 = B2[B2.split == sp] if sp != "EVAL+EVAL2" else B2[B2.split != "DEV"]
    for b, x in x0.groupby("bucket", observed=True):
        if x.espn_id.nunique() < 8: continue
        g = x.groupby("espn_id").agg(win=("no_wins", "mean"), bid=("bid", "mean"), pn=("p_norm", "mean"), pe=("p_emp", "mean")); r = summarize(x, ["ev_ask", "ev_k1_s_300"], B=1000)
        rows.append({"sample": sp, "D/sigma bucket": b, "games": r["games"], "hit %": 100 * g.win.mean(), "price paid c": g.bid.mean(), "model normal %": 100 * g.pn.mean(), "model empirical %": 100 * g.pe.mean(), "hit - price": 100 * g.win.mean() - g.bid.mean(), "hit - normal": 100 * (g.win.mean() - g.pn.mean()), "net ask": r["ev_ask"], "net +1 strict 5m": r["ev_k1_s_300"]})
CB = pd.DataFrame(rows); fig = go.Figure()
for sp, col in zip(["DEV", "EVAL+EVAL2"], (BLUE, AMBER)):
    c = CB[CB["sample"] == sp]; fig.add_trace(go.Bar(x=c["D/sigma bucket"].astype(str), y=c["hit - price"], name=f"{sp}: hit minus price", marker_color=col))
fig.add_hline(y=0, line_color=WHITE); fig.update_layout(**LAYOUT, barmode="group", title="Hit rate minus price paid by signal bucket (pts)", height=400); fig.show(); CB
""")
md("""
## 5. Sensitivities (declared in the spec; shown, not selected)
2, exactly 3 and 4+ steps; spread caps; the 59-79c price band where your real fills were; windows; the empirical-CDF model; per-strike edge in cents instead of D/sigma. Ask and +1 strict 5-minute fill, EVAL+EVAL2 pooled and DEV.
""")
code("""
def line(name, m):
    out = {"variant": name}
    for sp, mm in (("DEV", D.split == "DEV"), ("EVAL+EVAL2", D.split != "DEV")):
        x = D[m & mm]
        if x.espn_id.nunique() < 8: out[sp + " games"] = x.espn_id.nunique(); continue
        r = summarize(x, ["ev_ask", "ev_k1_s_300", "ev_k1_assumed"], B=800); out[sp + " games"] = r["games"]; out[sp + " ask"] = r["ev_ask"]; out[sp + " +1 strict 5m"] = r["ev_k1_s_300"]; out[sp + " +1 assumed"] = r["ev_k1_assumed"]; out[sp + " win - price"] = 100 * x.groupby("espn_id").no_wins.mean().mean() - x.groupby("espn_id").bid.mean().mean()
    return out
R = []
for steps, ex in ((2, False), (3, True), (3, False), (4, False)):
    m = base_mask(D, steps=steps, spread=4, exact=ex); R.append(line(f"steps {'=' if ex else '>='} {steps}, no signal", m)); R.append(line(f"steps {'=' if ex else '>='} {steps}, D/sigma >= 0", m & (D.D_sig >= 0)))
for sc in (2, 10, 99): R.append(line(f"steps >= 3, spread <= {sc}c, no signal", base_mask(D, 3, 59, sc))); R.append(line(f"steps >= 3, spread <= {sc}c, D/sigma >= 0", base_mask(D, 3, 59, sc) & (D.D_sig >= 0)))
b79 = BASE & (D.bid < 80); R.append(line("steps >= 3, bid 59-79 only, no signal", b79)); R.append(line("steps >= 3, bid 59-79 only, D/sigma >= 0", b79 & (D.D_sig >= 0)))
m2 = base_mask(D, 2, 59, 4) & (D.bid < 80); R.append(line("steps >= 2, bid 59-79 (your fill range), no signal", m2)); R.append(line("steps >= 2, bid 59-79, D/sigma >= 0", m2 & (D.D_sig >= 0)))
for e in (0, 3, 6): R.append(line(f"steps >= 3, per-strike edge >= {e}c (normal)", BASE & (D.edge_c >= e)))
D["edge_emp"] = 100 * D.p_emp - D.bid; R.append(line("steps >= 3, per-strike edge >= 3c (empirical CDF)", BASE & (D.edge_emp >= 3)))
for w in ["1H12", "1H6", "HALF", "2H16", "2H12", "2H8", "2H5", "2H3"]: R.append(line(f"window {w}, no signal", BASE & (D.window == w)))
pd.DataFrame(R)
""")
md("""
## 6. Is the fill model right? Your own NO-buy orders
Each of your NCAAB totals NO-buy orders, placed against the recorder's ladder at that second. 12 of 39 recorder-covered orders were at or through the ask (taker). For the resting ones we ran the same print-based fill model over the order's actual life (or 5 minutes) and compare with what happened. Prints exist through 11-29 20:59Z.
""")
code("""
O = pd.read_parquet("data/deep_orders_check.parquet"); O = O[O.S.notna()].copy(); O["kind"] = np.where(O.px >= O.ask - 1e-9, "marketable (taker)", np.where(O.px > O.bid + 1e-9, "improved the bid", "at / below the bid"))
O["filled"] = O.qf > 0; O["pred_strict_life"] = O.q300_s_life > 0; O["pred_opt_life"] = O.q300_o_life > 0; O["pred_strict_300"] = O.q300_s_300 > 0; O["pred_opt_300"] = O.q300_o_300 > 0
R = O[O.kind != "marketable (taker)"]; R = R[R.t_s_300.notna() | R.pred_strict_300.notna() | True].copy()
print(f"{len(O)} orders with recorder state ({(O.kind == 'marketable (taker)').sum()} marketable); {len(R)} resting")
T = R.groupby("kind").agg(orders=("px", "size"), actually_filled=("filled", "mean"), model_strict_5min=("pred_strict_300", "mean"), model_optimistic_5min=("pred_opt_300", "mean")); display(T)
R["agree_strict"] = R.filled == R.pred_strict_300; R["agree_opt"] = R.filled == R.pred_opt_300
print(f"agreement with what happened: strict {R.agree_strict.mean():.0%}, optimistic {R.agree_opt.mean():.0%}; actual fill rate {R.filled.mean():.0%} vs model strict {R.pred_strict_300.mean():.0%} / optimistic {R.pred_opt_300.mean():.0%}")
R[["created", "event", "steps", "px", "bid", "ask", "q0", "qf", "status", "life_s", "kind", "t_s_300", "t_o_300", "q300_s_300", "q300_o_300", "D_sig"]].round(1)
""")
md("""
## 7. Your 20 markets (development examples, not out-of-sample): did the rule fire where you entered?
For each market you bought NO in: the entry state at your first order (recorder-covered only; 11-24/25 trades have no ladder snapshot), the rule's flags, and the settlement. Rule flag = steps >= 3 and NO bid >= 59c and spread <= 4c; signal = D/sigma >= 0 in the model's nearest window.
""")
code("""
tr = json.load(open("/Users/user/MomentoArchive/momento-ncaab/mytrades/totals_results.json")); res = {k: v[0] for k, v in tr.items()}
Oall = pd.read_parquet("data/deep_orders_check.parquet"); Oall["kind"] = np.where(Oall.px >= Oall.ask - 1e-9, "marketable (taker)", np.where(Oall.px > Oall.bid + 1e-9, "improved the bid", "at / below the bid")); first = Oall[Oall.qf > 0].sort_values("created").groupby("ticker").first().reset_index()
fills = pd.DataFrame(json.load(open("/Users/user/MomentoArchive/momento-ncaab/mytrades/fills_all.json"))); fills = fills[fills.ticker.str.startswith("KXNCAAMBTOTAL") & (fills.action == "buy") & (fills.outcome_side == "no")].copy()
fills["q"] = fills.count_fp.astype(float); fills["p"] = fills.no_price_dollars.astype(float) * 100; ag = fills.groupby("ticker").apply(lambda g: pd.Series({"contracts": g.q.sum(), "avg NO price paid": (g.q * g.p).sum() / g.q.sum()}), include_groups=False).reset_index()
Mk = ag.merge(first[["ticker", "steps", "bid", "ask", "spread", "S", "left0", "margin", "D_pts", "D_sig", "p_norm", "kind", "window"]], on="ticker", how="left"); Mk["result"] = Mk.ticker.map(res); Mk["NO won"] = Mk.result == "no"
Mk["rule: steps>=3 & bid>=59 & spread<=4"] = (Mk.steps >= 3) & (Mk.bid >= 59) & (Mk.spread <= 4); Mk["signal D/sigma >= 0"] = Mk.D_sig >= 0
display(Mk.sort_values("ticker").round(2)); print(f"{len(Mk)} markets with NO buys; recorder state for {Mk.S.notna().sum()}; rule fires at entry in {int(Mk['rule: steps>=3 & bid>=59 & spread<=4'].sum())}; signal >= 0 in {int(Mk['signal D/sigma >= 0'].sum())}")
""")
if CONCL.exists(): md(CONCL.read_text())
nb.cells = C; nb.metadata["kernelspec"] = {"display_name": "Python 3", "language": "python", "name": "python3"}
nbf.write(nb, NB / "deep_itm_normal_model.ipynb"); print("wrote", len(C), "cells")
