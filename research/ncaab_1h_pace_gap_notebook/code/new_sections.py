# Sections 5g-5l, exec'd by make_notebook.py in its own namespace (uses md / code / boot_mean etc.)
md("""
## 5g. The late +10c, measured properly. First: what depth does the archive actually have for NCAAB totals?
Sections 5f and the table in 5e enter at the **NO best bid at about 5 minutes left and assume the order fills**. A resting bid fills only if somebody sells into it, and in a wide, fast late-game book the bid can sit 8-15 cents under the ask. Everything below re-scores the same entries at the ask, the mid and the bid with fills taken from trade prints. What we can and cannot see:

| Source | What it is | Depth? | Used for |
|---|---|---|---|
| `panel/quotes` (archive, 11-03..11-23) | best bid / best ask **prices**, receipt-stamped, about 1 Hz per strike | **L1 prices only, no sizes** | exact bid / ask / mid / spread at every mark and path |
| `ext/trades` (archive) and S3 `normalized/trades` | every print: NO price, size, taker side, receipt time | n/a | fills for a resting bid (strict / optimistic), time to fill, markouts |
| S3 `normalized/book_checkpoints` | **full-depth book (all levels, both sides) every 5 minutes** for every NCAAB totals strike | **L2, but a snapshot up to 5 min old** | depth shape at the mark (size at the bid, within 3c, ask side); approximate, labelled `ck_` |
| S3 `normalized/deltas`, `topbook` | tick-level L2 deltas and L1 with sizes | L2 / L1 sizes | **not used** (about 0.9 GB per hour); queue position is therefore *not* modelled |
| ladder recorder (11-26..11-28) | 2 s snapshots, bid / ask **and L1 sizes**, ESPN score and clock on every record | L1 sizes | EVAL2 depth at the mark |

No depth is invented: where a number needs depth we say which source it came from and how old it is. Fills use **prints only**: a YES-taker print whose NO price is *strictly below* our bid means our level was swept (conservative; we would have filled); a print *at* our price fills us only if we were first in the queue (optimistic).
""")
code("""
import glob, math, json, os
LE = pd.concat([pd.read_parquet(f) for f in sorted(glob.glob("data/late_entries/*.parquet"))]); LE["src"] = "archive"
LR = pd.read_parquet("data/late_entries_rec.parquet")
LA = pd.concat([LE, LR], ignore_index=True); LA["split"] = np.where(LA.date <= "2026-11-17", "DEV", np.where(LA.src == "recorder", "EVAL2", "EVAL1"))
def fee_v(p, rate): p = np.asarray(p, float) / 100; return np.ceil(rate * 100 * p * (1 - p) * 100 - 1e-9) / 100
win = 100 * LA.no_wins.astype(float)
LA["ev_bid_assumed"] = win - LA.bid - fee_v(LA.bid, .0175); LA["ev_mid"] = win - LA.mid - fee_v(LA.mid, .0175); LA["ev_ask"] = win - LA.ask - fee_v(LA.ask, .07)
for nm in ("strict", "opt"):
    for h in (60, 300, 600, "end"):
        f = LA[f"qty_{nm}_{h}"] > 0; LA[f"fill_{nm}_{h}"] = f; LA[f"ev_bid_{nm}_{h}"] = np.where(f, LA.ev_bid_assumed, 0.0)
PRIM = (LA["mark"] == 5) & LA.bid.between(40, 75) & (LA.age <= 60) & (LA.margin_ht <= 15)
SEC = (LA["mark"] == 5) & LA.bid.between(40, 75) & (LA.age <= 60) & (LA.margin_ht >= 16)
def gsum(x, cols, B=2000):
    # one outcome per game: average the entries of a game first, then the games; game-clustered bootstrap
    g = x.groupby("espn_id")[cols].mean(); r = {"games": len(g), "entries": len(x)}
    for c in cols:
        v = g[c].dropna().values; r[c] = v.mean() if len(v) else np.nan
        if len(v) > 2: m = rng.choice(v, (B, len(v))).mean(1); r[c + "_lo"], r[c + "_hi"] = np.percentile(m, [2.5, 97.5])
    return r
print(f"late entries: {len(LA):,} strike-level rows, {LA.espn_id.nunique()} games, marks {sorted(LA['mark'].unique())} minutes left; primary set (|halftime margin| <= 15, 5 min left, NO bid 40-75c): {LA[PRIM].espn_id.nunique()} games")
print(LA[PRIM].groupby("split").espn_id.nunique().to_string())
""")
code("""
# Depth at the 5-minute mark: S3 checkpoint (<= 5 min old) for the archive, recorder L1 sizes for 11-26/27. Primary set only.
import os
rows = []
if os.path.exists("data/late_depth.parquet"):
    DP = pd.read_parquet("data/late_depth.parquet"); X = LA[PRIM].merge(DP, on=["espn_id", "ticker", "mark"], how="left")
    xa = X[X.src == "archive"].dropna(subset=["ck_bid_sz"])
    rows.append({"source": "S3 5-min checkpoint (L2)", "entries": len(xa), "snapshot age s (median)": xa.ck_age_s.median(), "size at best NO bid (median, contracts)": xa.ck_bid_sz.median(), "size resting AT our bid price (median)": xa.ck_sz_at_bid.median(),
                 "within 3c below our bid (median)": xa.ck_bid_cum3.median(), "NO ask size (median)": xa.ck_ask_sz.median(), "share of entries with < 100 at our bid": (xa.ck_sz_at_bid < 100).mean(), "share with < 800 within 3c": (xa.ck_bid_cum3 < 800).mean()})
xr = LA[PRIM & (LA.src == "recorder")]
rows.append({"source": "recorder L1 (exact at the mark)", "entries": len(xr), "snapshot age s (median)": xr.age.median(), "size at best NO bid (median, contracts)": xr.bid_sz.median(), "size resting AT our bid price (median)": xr.bid_sz.median(), "within 3c below our bid (median)": np.nan,
             "NO ask size (median)": xr.ask_sz.median(), "share of entries with < 100 at our bid": (xr.bid_sz < 100).mean(), "share with < 800 within 3c": np.nan})
pd.DataFrame(rows).T
""")
md("""
### Is the panel's spread real? (checkpoint vs panel at the same instant)
Every bid, ask and spread above comes from the 1 Hz panel quotes. The S3 book checkpoints are the exact exchange book at 5-minute instants, so we can compare them with the panel quote as-of that instant, for the same strikes in the 20 minutes before the mark.
""")
code("""
if os.path.exists("data/panel_validation.parquet"):
    V = pd.read_parquet("data/panel_validation.parquet"); V["both_two_sided"] = (V.ck_ask > V.ck_bid) & (V.p_ask > V.p_bid); W = V[V.both_two_sided].copy()
    W["panel age"] = pd.cut(W.p_age, [-1, 2, 10, 60, 1e9], labels=["<= 2 s", "2-10 s", "10-60 s", "> 60 s"])
    out = W.groupby("panel age", observed=True).agg(comparisons=("ck_bid", "size"), checkpoint_spread=("ck_spread", "mean"), panel_spread=("p_spread", "mean"), bid_equal=("ck_bid", lambda s: (s == W.loc[s.index, "p_bid"]).mean()), ask_equal=("ck_ask", lambda s: (s == W.loc[s.index, "p_ask"]).mean()))
    out.loc["all"] = [len(W), W.ck_spread.mean(), W.p_spread.mean(), (W.ck_bid == W.p_bid).mean(), (W.ck_ask == W.p_ask).mean()]
    display(out); print(f"{len(V)} checkpoint comparisons; median spread: exchange book {W.ck_spread.median():.0f}c vs panel {W.p_spread.median():.0f}c; mean absolute bid difference {(W.ck_bid - W.p_bid).abs().mean():.2f}c, ask {(W.ck_ask - W.p_ask).abs().mean():.2f}c")
""")
md("""
## 5h. How wide is the book at 5 minutes left, and how much of the +10c is half the spread?
Spread (bid-ask, cents) at the mark for the primary entries, by margin band (|halftime margin| and the margin at the mark). Spread is a separate field from the pace gap (%), as everywhere else.
""")
code("""
P = LA[PRIM].copy(); P["margin_band"] = pd.cut(P.margin, [-1, 5, 10, 15, 99], labels=["0-5", "6-10", "11-15", "16+"])
sp = P.groupby(["split", "margin_band"], observed=True).spread.describe(percentiles=[.25, .5, .75, .9])[["count", "mean", "25%", "50%", "75%", "90%"]]; sp["share >= 8c"] = P.groupby(["split", "margin_band"], observed=True).spread.apply(lambda s: (s >= 8).mean())
fig = go.Figure()
for sp_, col in (("DEV", BLUE), ("EVAL1", AMBER), ("EVAL2", GREEN)): fig.add_trace(go.Histogram(x=P[P.split == sp_].spread.clip(upper=40), xbins=dict(size=2), name=sp_, histnorm="percent", marker_color=col, opacity=.65))
fig.update_layout(**LAYOUT, barmode="overlay", title="Bid-ask spread at 5 minutes left (primary entries: NO bid 40-75c, |halftime margin| <= 15)", xaxis_title="spread, cents (clipped at 40)", yaxis_title="% of entries", height=400); fig.show()
sp
""")
code("""
# The decomposition. Same entries, same outcomes; only the assumed price changes. bid - mid = half the spread; bid - ask = the whole spread.
rows = []
for nm, m in (("PRIMARY (|HT margin| <= 15)", PRIM), ("SECONDARY control (>= 16)", SEC)):
    for sp_ in ("DEV", "EVAL1", "EVAL2", "all"):
        x = LA[m & ((LA.split == sp_) if sp_ != "all" else True)]
        if x.espn_id.nunique() < 5: continue
        r = gsum(x, ["ev_bid_assumed", "ev_mid", "ev_ask", "spread"]); rows.append({"set": nm, "sample": sp_, "games": r["games"], "mean bid c": x.bid.mean(), "spread c": r["spread"], "EV at BID, fill assumed": r["ev_bid_assumed"], "EV at MID": r["ev_mid"], "EV at ASK (taker)": r["ev_ask"],
                     "ASK 95% lo": r["ev_ask_lo"], "ASK 95% hi": r["ev_ask_hi"], "half-spread share of the bid result, %": 100 * (r["ev_bid_assumed"] - r["ev_mid"]) / r["ev_bid_assumed"] if r["ev_bid_assumed"] > 1 else np.nan})
DEC = pd.DataFrame(rows); fig = go.Figure()
for col, c in (("EV at BID, fill assumed", RED), ("EV at MID", AMBER), ("EV at ASK (taker)", GREEN)): fig.add_trace(go.Bar(x=DEC.set.str[:7] + " " + DEC["sample"], y=DEC[col], name=col, marker_color=c))
fig.add_hline(y=0, line_color=WHITE); fig.update_layout(**LAYOUT, barmode="group", title="Same entries at three prices (cents per contract, net of fees, per game)", height=420); fig.show()
DEC
""")
md("""
## 5i. The resting bid, with realistic fills (prints only)
A NO bid at the best bid is placed 1 s after the mark. **Strict** fill: a YES-taker print with NO price strictly below our bid (we were swept). **Optimistic**: a print at or below our bid. Unfilled orders earn 0. Fill probability depends on how long the order lives (60 s, 5 min, 10 min, to the game's end). After a fill we record the NO bid 30 s / 1 min / 3 min later (**markout**: negative = the price moved against us, i.e. adverse selection).
""")
code("""
rows = []
for sp_ in ("DEV", "EVAL1", "EVAL2"):
    x = LA[PRIM & (LA.split == sp_)]
    for nm in ("strict", "opt"):
        for h in (60, 300, 600, "end"):
            g = x.groupby("espn_id").agg(f=(f"fill_{nm}_{h}", "mean"), ev=(f"ev_bid_{nm}_{h}", "mean")); fl = x[x[f"fill_{nm}_{h}"]]; ev_f = fl.groupby("espn_id").ev_bid_assumed.mean()
            lo, hi = boot_mean(g.ev.values)
            rows.append({"sample": sp_, "fill rule": nm, "order lives": f"{h} s" if h != "end" else "to game end", "games": len(g), "fill probability %": 100 * g.f.mean(), "EV if filled, c": ev_f.mean(), "EV unfilled = 0, c": g.ev.mean(), "ci_lo": lo, "ci_hi": hi})
FR = pd.DataFrame(rows); FR
""")
code("""
fig = go.Figure()
for nm, col in (("strict", RED), ("opt", AMBER)):
    d = FR[(FR["fill rule"] == nm) & (FR["order lives"] == "300 s")]; fig.add_trace(go.Bar(x=d["sample"], y=d["EV unfilled = 0, c"], name=f"resting bid, {nm} fills, 5 min, unfilled = 0", marker_color=col))
a = LA[PRIM].groupby("split").apply(lambda x: gsum(x, ["ev_bid_assumed", "ev_ask"]), include_groups=False)
fig.add_trace(go.Bar(x=list(a.index), y=[a[s]["ev_bid_assumed"] for s in a.index], name="the old number: bid, fill assumed", marker_color=BLUE)); fig.add_trace(go.Bar(x=list(a.index), y=[a[s]["ev_ask"] for s in a.index], name="lift the ask", marker_color=GREEN))
fig.add_hline(y=0, line_color=WHITE); fig.update_layout(**LAYOUT, barmode="group", title="Primary set: what the +10c becomes under each assumption (cents per contract per game)", height=440); fig.show()
""")
code("""
# Time to fill, partial fills, and markouts (strict fills, primary set, all samples). Sizes: how often does the prints-through volume cover 100 and 800 contracts?
x = LA[PRIM]; rows = []
for nm in ("strict", "opt"):
    t = x[f"tfill_{nm}"].dropna(); rows.append({"fill rule": nm, "filled within game end %": 100 * len(t) / len(x), "time to fill s: 10% / 25% / 50% / 75% / 90%": " / ".join(f"{v:.0f}" for v in t.quantile([.1, .25, .5, .75, .9])),
              "5-min volume through our price >= 100 contracts, %": 100 * (x[f"qty_{nm}_300"] >= 100).mean(), ">= 800, %": 100 * (x[f"qty_{nm}_300"] >= 800).mean(), "median volume through (5 min), if any": x.loc[x[f"qty_{nm}_300"] > 0, f"qty_{nm}_300"].median()})
display(pd.DataFrame(rows))
rows = []
for nm in ("strict", "opt"):
    fl = x[x[f"tfill_{nm}"].notna()]
    for sp_, d in list(fl.groupby("split")) + [("all", fl)]:
        r = {"fill rule": nm, "sample": sp_, "fills": len(d), "games": d.espn_id.nunique()}
        for m in (30, 60, 180): r[f"NO bid after fill, +{m}s (c vs our price)"] = d[f"mo_{nm}_{m}"].mean()
        r["points scored between mark and fill (receipt)"] = d[f"S_fill_{nm}"].mean(); r["... 30 s after the fill"] = d[f"S_fill30_{nm}"].mean()
        r["net EV if filled, game-weighted (fills anywhere before the game ends), c"] = d.groupby("espn_id").ev_bid_assumed.mean().mean(); r["EV of the entries that never filled, game-weighted, c"] = x[(x[f"tfill_{nm}"].isna()) & (x.split == sp_ if sp_ != "all" else True)].groupby("espn_id").ev_bid_assumed.mean().mean()
        rows.append(r)
pd.DataFrame(rows)
""")
md("""
### Does it depend on the mark, and on moneyness?
Same table at 15, 10, 5 and 3 minutes left, and the 5-minute entries split by ITM / ATM / OTM (strike rank relative to the strike nearest 50c NO at the mark). Primary margin filter (|halftime margin| <= 15), NO bid 40-75c.
""")
code("""
rows = []
for L in (15, 10, 5, 3):
    for sp_ in ("DEV", "EVAL1", "EVAL2"):
        x = LA[(LA["mark"] == L) & LA.bid.between(40, 75) & (LA.age <= 60) & (LA.margin_ht <= 15) & (LA.split == sp_)]
        if x.espn_id.nunique() < 5: continue
        r = gsum(x, ["ev_bid_assumed", "ev_mid", "ev_ask", "ev_bid_strict_300", "ev_bid_opt_300", "spread"]); rows.append({"left": L, "sample": sp_, "games": r["games"], "spread c": r["spread"], "BID fill assumed": r["ev_bid_assumed"], "MID": r["ev_mid"], "ASK": r["ev_ask"], "BID strict 5 min": r["ev_bid_strict_300"], "BID optimistic 5 min": r["ev_bid_opt_300"]})
display(pd.DataFrame(rows))
x = LA[PRIM].copy(); x["money"] = pd.cut(x.atm_offset, [-99, -1, 0, 99], labels=["OTM", "ATM", "ITM"]); rows = []
for (m_, sp_), d in x.groupby(["money", "split"], observed=True):
    if d.espn_id.nunique() < 5: continue
    r = gsum(d, ["ev_bid_assumed", "ev_mid", "ev_ask", "ev_bid_strict_300", "spread"]); rows.append({"moneyness": m_, "sample": sp_, "games": r["games"], "mean bid": d.bid.mean(), "spread c": r["spread"], "BID fill assumed": r["ev_bid_assumed"], "MID": r["ev_mid"], "ASK": r["ev_ask"], "BID strict 5 min": r["ev_bid_strict_300"]})
pd.DataFrame(rows)
""")
md("""
### The headline of 5g-5i
The "+10c at the bid" is almost entirely the assumption that the bid fills and that it fills for free. See the table above: at the **ask** the same entries are about zero in development and negative later; at the **mid** they are a few cents; at the **bid with fills from prints** the order fills 17-35% of the time within 5 minutes (strict), and the fills come right after the price moves against us (negative markouts), so the unfilled-equals-zero result is roughly zero. The conclusion at the top of section 7 states the numbers.
""")
md("""
## 5k. Endgame forecast vs the ladder (10, 5 and 3 minutes left)
**Question.** At the mark, does a model of the points still to be scored beat the ladder? Target: final total (OT included, as Kalshi settles) minus the score at the mark. **Model A** is market-free: score, minutes left, pace so far, margin (and margin hinges at 10 and 15), possessions per minute in the 2nd half, points per possession, 3-point shooting luck (3PM - 0.34 3PA), shrunk free-throw % of the leading and trailing team, 2nd-half fouls of each team and the bonus indicators (the leading team's fouls >= 7 puts the trailing team in the bonus, and vice versa), free-throw attempt rate, 1st-half score and the pregame total. **Model B** adds the ladder-implied remaining points as a feature, so it can only add what the features know that the market does not. Both are ridge regressions fitted on **DEV (11-03..11-17) only**; the predictive distribution is the empirical distribution of DEV residuals in the game's margin band (0-4, 5-9, 10-14, 15-24, 25+). EVAL (11-18..11-23, games with play-by-play) was never used for any choice. Features come from ESPN plays received (our receipt time) **before** the mark: no look-ahead. Recorder games (11-26+) have no play feed here and are not scored.
""")
code("""
MS = json.load(open("data/endgame_model_summary.json")); rows = []
for m in ("10", "5", "3"):
    r = MS[m]
    for nm, lab in (("M", "ladder (implied mean)"), ("A", "model A (market-free)"), ("B", "model B (ladder + features)")):
        rows.append({"minutes left": int(m), "forecast": lab, "games dev/eval": f"{r['games_dev']}/{r['games_eval']}", "MAE dev": r[f"mae_{nm}"]["dev"], "MAE EVAL": r[f"mae_{nm}"]["eval"], "RMSE dev": r[f"rmse_{nm}"]["dev"], "RMSE EVAL": r[f"rmse_{nm}"]["eval"], "bias EVAL": r[f"bias_{nm}"]["eval"]})
pd.DataFrame(rows)
""")
code("""
# Proper scores of the distribution. Strike level: log loss and Brier of P(under K) for model A, B, the ladder-implied distribution of the same model class (M), and the NO mid itself. Lower is better. CRPS: whole distribution of the final total
# (market = piecewise-linear CDF through the NO mids, and a normal CDF fitted to the mids, which is the fairer benchmark). Game-clustered: strikes averaged within a game first.
SS = pd.read_parquet("data/endgame_strike_scores.parquet"); rows = []
for m in (10, 5, 3):
    x = SS[SS["mark"] == m]; cr = pd.read_parquet(f"data/endgame_crps_{m}.parquet")
    for sp_ in ("DEV", "EVAL"):
        d = x[x.split == sp_]; g = d.groupby("espn_id")[["ll_A", "ll_B", "ll_mid", "br_A", "br_B", "br_mid"]].mean(); c = cr[cr.split == sp_]
        dl_A = (g.ll_A - g.ll_mid).values; dl_B = (g.ll_B - g.ll_mid).values; lo_A, hi_A = boot_mean(dl_A); lo_B, hi_B = boot_mean(dl_B)
        rows.append({"minutes left": m, "sample": sp_, "games": len(g), "log loss: ladder mid": g.ll_mid.mean(), "model A": g.ll_A.mean(), "model B": g.ll_B.mean(), "A - mid [95%]": f"{dl_A.mean():+.4f} [{lo_A:+.4f}, {hi_A:+.4f}]", "B - mid [95%]": f"{dl_B.mean():+.4f} [{lo_B:+.4f}, {hi_B:+.4f}]",
                     "Brier mid": g.br_mid.mean(), "Brier A": g.br_A.mean(), "Brier B": g.br_B.mean(), "CRPS ladder (piecewise)": c.crps_M.mean(), "CRPS ladder (normal fit)": c.crps_Mn.mean(), "CRPS A": c.crps_A.mean(), "CRPS B": c.crps_B.mean()})
pd.DataFrame(rows)
""")
code("""
# Calibration by margin band at 5 minutes left (EVAL): mean predicted P(under) vs realized frequency of the NO winning, strikes with the ladder's NO mid between 5 and 95.
x = SS[(SS["mark"] == 5) & (SS.split == "EVAL")].copy(); x["margin_band"] = pd.cut(x.margin, [-1, 5, 10, 15, 25, 99], labels=["0-4", "5-9", "10-14", "15-24", "25+"], right=False); rows = []
for b, d in x.groupby("margin_band", observed=True):
    g = d.groupby("espn_id").agg(y=("no_wins", "mean"), mid=("p_mid", "mean"), A=("p_A", "mean"), B=("p_B", "mean")); rows.append({"margin band": b, "games": len(g), "strikes": len(d), "realized": g.y.mean(), "ladder mid": g.mid.mean(), "model A": g.A.mean(), "model B": g.B.mean(), "mid - realized": g.mid.mean() - g.y.mean(), "A - realized": g.A.mean() - g.y.mean(), "B - realized": g.B.mean() - g.y.mean()})
CAL = pd.DataFrame(rows); fig = go.Figure()
for col, c in (("ladder mid", WHITE), ("model A", BLUE), ("model B", AMBER)): fig.add_trace(go.Bar(x=CAL["margin band"], y=CAL[col] - CAL.realized, name=f"{col} minus realized", marker_color=c))
fig.add_hline(y=0, line_color=WHITE); fig.update_layout(**LAYOUT, barmode="group", title="Calibration error by margin band, 5 minutes left, EVAL (predicted P(under) minus realized)", yaxis_title="probability points", height=400); fig.show(); CAL
""")
code("""
# Net P&L of acting on the model, at the ASK (taker, fee 0.07 p(1-p) ceil per 100) and at the MID (reference). Fixed rule, written before EVAL was read: for every strike at the mark buy NO if
# 100 x P_model(under) - (ask + fee) >= theta, or buy YES if 100 x P_model(over) - (yes ask + fee) >= theta; theta in {0, 3, 5} cents; hold to settlement. One outcome per game.
rows = []
for m in (10, 5, 3):
    x = SS[SS["mark"] == m]
    for nm in ("A", "B"):
        for th in (0, 3, 5):
            for sp_ in ("DEV", "EVAL"):
                d = x[(x.split == sp_) & x[f"pnl_{nm}_{th}"].notna()]
                if d.espn_id.nunique() < 5: continue
                g = d.groupby("espn_id").agg(ask=(f"pnl_{nm}_{th}", "mean"), mid=(f"pnlmid_{nm}_{th}", "mean")); lo, hi = boot_mean(g.ask.values)
                rows.append({"minutes left": m, "model": nm, "theta c": th, "sample": sp_, "games traded": len(g), "trades": len(d), "share NO side %": 100 * (d[f"side_{nm}_{th}"] == "NO").mean(), "net at ASK c": g.ask.mean(), "ci_lo": lo, "ci_hi": hi, "same trades at MID c": g.mid.mean(), "mean spread c": d.spread.mean()})
PL = pd.DataFrame(rows); PL
""")
md("""
### What 5k says
Read the log-loss rows first: a model that beats the ladder out of sample has a negative `A - mid` or `B - mid` with an interval that excludes zero. Then CRPS against the *normal fit* (the piecewise-linear ladder CDF is a crude benchmark and flatters any smooth model). Then the P&L table: the trade is only real if the ASK column is positive with an interval above zero on EVAL, not just in development. The conclusion at the top of section 7 states what we found.
""")

md("""
## 5l. Forward shadow test (frozen before any new day was looked at)
One primary hypothesis and one control, scored every day at the ASK, the MID and a resting bid with logged fills; no orders, no tuning. The frozen spec is `shadow_endgame_v1/SPEC.md` (sha256 in `FREEZE.sha256`); the scorer `shadow_endgame_v1/score.py` (run `forward_score.sh` after each recorded slate) appends new complete games only and rewrites `forward/FORWARD.md`.
* **Primary:** |halftime margin| <= 15, 5 minutes of regulation left, NO bid 40-75c. **Control:** |halftime margin| >= 16.
* Decision rule after >= 100 unique primary games: SUPPORTED only if both the ASK result and the strict-fill 300 s BID result are positive with lower bounds above zero; positive BID rows with a non-positive ASK means the +10c was a fill / spread artifact.
""")
code("""
p = "shadow_endgame_v1/forward/summary.json"
if os.path.exists(p):
    F_ = pd.DataFrame(json.load(open(p))); show = ["set", "days", "games", "entries", "mean_bid", "mean_spread", "ev_ask", "ev_ask_lo", "ev_ask_hi", "ev_mid", "ev_bid_assumed", "fill_strict_300", "ev_bid_strict_300", "ev_bid_strict_300_lo", "ev_bid_strict_300_hi", "strict_300_ev_given_fill", "markout_strict_60"]
    display(F_[show])
else: print("no forward ledger yet: run shadow_endgame_v1/forward_score.sh after a recorded slate")
""")
