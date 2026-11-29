"""Generate explore_high_price.ipynb: why does NO at 66-99c look good when the half-time gap is big? (separate from the main notebook so nothing is overwritten)"""
import nbformat as nbf
from pathlib import Path
nb = nbf.v4.new_notebook(); C = []
md = lambda s: C.append(nbf.v4.new_markdown_cell(s.strip())); code = lambda s: C.append(nbf.v4.new_code_cell(s.strip()))
md("""
# Why does NO at 66-99c look good when the half-time gap is big?
Question from the interactive page: gap >= 53%, NO bid 66-99c, all strikes -> **+10.4c per contract** held to settlement (20 games, 95% +5.7 to +14.8). This notebook checks (1) whether it is about the gap at all, (2) how much is the bid-vs-ask spread, (3) how the strikes in those games are different, (4) whether it holds in later games. Same data as `pace_gap_1h.ipynb`; entries are the first ladder snapshot at the half, one outcome per game (average over the game's qualifying strikes), game-clustered bootstrap intervals.
""")
code("""
import math, numpy as np, pandas as pd, plotly.graph_objects as go
import plotly.io as pio
pio.renderers.default = "notebook_connected"; pd.options.display.float_format = "{:,.2f}".format; pd.options.display.width = 200; pd.options.display.max_columns = 30
NAVY, WHITE, GREEN, RED, AMBER, BLUE = "#0b142a", "#f5f7fc", "#2fd27a", "#ff5c5c", "#ffb938", "#6b9bff"
LAYOUT = dict(template="plotly_dark", paper_bgcolor=NAVY, plot_bgcolor=NAVY, font=dict(family="Inter, system-ui, sans-serif", color=WHITE), margin=dict(l=60, r=20, t=50, b=50))
G = pd.read_parquet("data/games_1h.parquet"); E = pd.read_parquet("data/entries_1h.parquet")
E = E.merge(G[["espn_id", "event", "final_total", "I"]].rename(columns={"I": "I_g"}), on="espn_id")
rng = np.random.default_rng(5)
def ci(a):
    a = np.asarray(a, float); a = a[np.isfinite(a)]
    return (np.nan, np.nan) if len(a) < 5 else tuple(np.percentile(rng.choice(a, (3000, len(a))).mean(1), [2.5, 97.5]))
def fee(p, maker, n=100):
    p = p / 100; k = 0.0175 if maker else 0.07
    return math.ceil(round(k * n * p * (1 - p) * 100, 6)) / n if 0 < p < 1 else 0.0
E["spread"] = E.no_ask - E.no_bid; E["mid"] = (E.no_bid + E.no_ask) / 2; E["dist"] = E.strike - E.I_g
E["pnl_bid"] = 100 * E.no_wins - E.no_bid - E.no_bid.map(lambda p: fee(p, True))            # resting bid fills (maker fee)
E["pnl_mid"] = 100 * E.no_wins - E.mid - E.mid.map(lambda p: fee(p, True))                  # as if filled at the mid
E["pnl_ask"] = 100 * E.no_wins - E.no_ask - E.no_ask.map(lambda p: fee(p, False))           # taker at the ask
S = E[E.entry_c.between(66, 99)].copy()
print(f"{len(S):,} entries in {S.espn_id.nunique()} games with NO bid 66-99c")
""")
md("## 1. Is it the gap? Net result by gap band (entry at the bid, hold to settlement)")
code("""
def row(d, label, cols=("pnl_bid", "pnl_mid", "pnl_ask")):
    pg = d.groupby("espn_id")[list(cols)].mean(); r = dict(group=label, games=len(pg), entries=len(d), spread_c=d.spread.mean(), win_pct=100 * d.no_wins.mean(), bid=d.no_bid.mean(), mid=d.mid.mean(), ask=d.no_ask.mean())
    for c in cols: r["net_" + c[4:]] = pg[c].mean()
    r["bid_lo"], r["bid_hi"] = ci(pg.pnl_bid); r["ask_lo"], r["ask_hi"] = ci(pg.pnl_ask); return r
bands = [("gap < 0", -9, 0), ("0-15%", 0, .15), ("15-30%", .15, .3), ("30-40%", .3, .4), ("40-50%", .4, .5), ("50%+", .5, 9), ("53%+ (the page)", .53, 9)]
T1 = pd.DataFrame([row(S[(S.gap >= lo) & (S.gap < hi)], nm) for nm, lo, hi in bands]); T1
""")
code("""
x = T1.iloc[:6]; fig = go.Figure(go.Bar(x=x.group, y=x.net_bid, marker_color=BLUE, text=x.games, textposition="outside", error_y=dict(type="data", symmetric=False, array=x.bid_hi - x.net_bid, arrayminus=x.net_bid - x.bid_lo)))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, title="NO bid 66-99c at the half, net cents held to settlement, by gap band (label = games)", yaxis_title="net cents per contract (entry at the bid)", height=420); fig.show()
""")
md("## 2. How much is the spread? The same entries read at the bid, the mid and the ask")
code("""
rows = [row(S[S.gap >= .53], "gap >= 53%"), row(S[S.gap >= .5], "gap >= 50%"), row(S[(S.gap >= .15) & (S.gap < .5)], "gap 15-50%"), row(S[S.gap < .15], "gap < 15%"), row(S, "all games")]
T2 = pd.DataFrame(rows)[["group", "games", "spread_c", "win_pct", "bid", "mid", "ask", "net_bid", "net_mid", "net_ask", "ask_lo", "ask_hi"]]; display(T2)
rows = [row(S[(S.entry_c >= a) & (S.entry_c < b)], f"NO bid {a}-{b - 1}c") for a, b in ((66, 75), (75, 85), (85, 92), (92, 100))]
pd.DataFrame(rows)[["group", "games", "spread_c", "win_pct", "bid", "mid", "ask", "net_bid", "net_mid", "net_ask"]]
""")
md("## 3. How are the strikes in high-gap games different? Win rate vs price, and distance from the market median")
code("""
rows = []
for a, b in ((66, 75), (75, 85), (85, 92), (92, 100)):
    for nm, d in (("gap >= 50%", S[S.gap >= .5]), ("rest", S[S.gap < .5])):
        d = d[(d.entry_c >= a) & (d.entry_c < b)]; rows.append(dict(price=f"{a}-{b - 1}", group=nm, games=d.espn_id.nunique(), entries=len(d), mean_bid=d.no_bid.mean(), win_pct=100 * d.no_wins.mean(), excess_win_c=100 * d.no_wins.mean() - d.no_bid.mean(), mean_dist_pts=d.dist.mean()))
T3 = pd.DataFrame(rows); T3
""")
code("""
fig = go.Figure()
for nm, col in (("gap >= 50%", AMBER), ("rest", BLUE)):
    t = T3[T3.group == nm]; fig.add_trace(go.Bar(x=t.price, y=t.excess_win_c, name=nm, marker_color=col, text=t.games, textposition="outside"))
fig.add_hline(y=0, line_color=WHITE)
fig.update_layout(**LAYOUT, barmode="group", title="Win rate minus the NO bid (cents), by price bin (label = games)", yaxis_title="excess win, cents", height=400); fig.show()
S["cushion"] = S.strike - S.final_total      # points of room at settlement (positive = the under won by that much)
pd.DataFrame({nm: dict(entries=len(d), strike_above_median_pts=d.dist.mean(), cushion_at_settlement_pts=d.cushion.mean(), strikes_per_game=len(d) / d.espn_id.nunique()) for nm, d in (("gap >= 50%", S[S.gap >= .5]), ("rest", S[S.gap < .5]))}).T
""")
md("## 4. Does it hold in later games? (period split, all gaps and the high-gap group)")
code("""
S = S.merge(G[["espn_id", "split"]].rename(columns={"split": "sp"}), on="espn_id")
rows = []
for sp, d in S.groupby("sp"):
    rows.append(row(d, f"{sp} all gaps")); rows.append(row(d[d.gap >= .5], f"{sp} gap >= 50%"))
pd.DataFrame(rows)[["group", "games", "spread_c", "win_pct", "net_bid", "net_mid", "net_ask", "bid_lo", "bid_hi"]]
""")
md("## 5. The 20 games behind the +10.4c (gap >= 53%)")
code("""
x = S[S.gap >= .53].groupby("event").agg(entries=("entry_c", "size"), gap_pct=("gap", lambda v: 100 * v.iloc[0]), bid=("entry_c", "mean"), win_pct=("no_wins", lambda v: 100 * v.mean()), spread_c=("spread", "mean"), net_bid=("pnl_bid", "mean"), net_ask=("pnl_ask", "mean")).sort_values("net_bid")
x.index = x.index.str.replace("KXNCAAMBTOTAL-", ""); display(x)
print(f"games with any losing contract: {(x.win_pct < 100).sum()} of {len(x)}; share of total net from the best 3 games: {x.net_bid.nlargest(3).sum() / x.net_bid.sum():.0%}")
""")
md("""
## What this shows
* **It is mostly not the gap.** The same NO bid 66-99c entries earn about +4 to +7c at the bid in every gap band (all games +5.2c), and the picture is not monotone in the gap: 40-50% is -3.8c, 50%+ is +6.2c (26 games, interval -2.4 to +12.7), and +10.4c appears only at the 53% cut the slider happened to land on. A threshold picked after seeing the result is the best-looking of many.
* **Most of it is the spread.** For the whole 66-99c set the net is +5.2c at the bid, +2.2c at the mid and -1.4c at the ask. For the 53%+ games it is +10.4c at the bid, +7.3c at the mid and **+3.7c at the ask** (interval -0.6 to +7.1). In the 66-75c bin the bid-ask spread is 8.7c; the bid sits far below where the price is.
* **The strikes are different in a predictable way.** In high-gap games the market median is high relative to the slow scoring, so the in-the-money strikes sit about 22 points above the median (15-18 elsewhere) and the deepest ones (NO 92-99c) won 100% of 101 entries in 20 games against 94.8% elsewhere. Win rate vs price is otherwise about the same as in other games at 66-92c. That deep tail is where the extra is, and it is worth 4.4c at a 1.4c spread.
* **Inside the 20 games the biggest bid-based gains are the wide-spread ones.** Games with 10-19c average spreads show +19 to +26c at the bid but only +6 to +9c at the ask (e.g. NICHMISS, ARMYNHC, HARVNE); games with 1-2c spreads show about +8 to +10c at either price, almost all deep in-the-money strikes that won by 20+ points. One game (EVANMTU, final 141 against a market median of 120) lost -27c; 5 of 20 games had any losing contract.
* **It is a development-period result.** All-gap NO 66-99c at the bid: DEV +7.1c, EVAL1 +1.9c, EVAL2 +0.3c; at the ask -0.7, -2.7, -2.6c. The high-gap group in the later periods is 5 games, all winners.
* **Bigger sample needed.** At 20-26 games the interval is +/-8c; to confirm a +4c ask-side edge at this variance takes on the order of 200+ high-gap games. The local last-season warehouse has Kalshi moneyline but no totals ladders, so it would need a backfill of last season's totals candles (or the forward log).
""")
nb.cells = C; nb.metadata["kernelspec"] = {"display_name": "Python 3", "language": "python", "name": "python3"}
nbf.write(nb, Path(__file__).resolve().parents[1] / "explore_high_price.ipynb"); print("wrote", len(C))
