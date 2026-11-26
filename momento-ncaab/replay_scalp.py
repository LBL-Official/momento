"""Scalp replay on archived Kalshi ticker updates + public prints (one hour of one game; receipt-stamped wall_ns).
Compares a NO bid resting BEFORE a bid withdrawal against a reactive bid submitted after observing it. Fills are PRINT-ONLY approximations:
conservative = only prints strictly through our price fill us; optimistic = prints at our price also fill us (front of queue). Queue position,
displayed depth and our own cancel/submit latency are unknown, so latency is swept and exit depth is NOT modelled (timeout exits use the
observed top-of-book bid and are labelled non-executable at size). Research only; reads local parquet; places nothing."""
import glob, json, math, sys
from pathlib import Path
import numpy as np, pyarrow.parquet as pq, pyarrow.compute as pc
sys.path.insert(0, str(Path(__file__).parent))
import calc

D = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/private/tmp/claude-501/vamarq")
EVENT = sys.argv[2] if len(sys.argv) > 2 else "KXNCAAMBTOTAL-26NOV25UVAMARQ"
tu = pq.read_table(glob.glob(str(D / "tu/*.parquet"))[0], columns=["ticker", "wall_ns", "yes_bid_e4", "yes_ask_e4"], filters=[("ticker", ">=", EVENT), ("ticker", "<", EVENT + "~")]).to_pandas()
tr = pq.read_table(glob.glob(str(D / "tr/*.parquet"))[0], columns=["ticker", "wall_ns", "no_price_e4", "count_h", "taker_side"], filters=[("ticker", ">=", EVENT), ("ticker", "<", EVENT + "~")]).to_pandas()
tu = tu.dropna().sort_values("wall_ns"); tr = tr.sort_values("wall_ns")
tickers = sorted(tu.ticker.unique()); strike = {t: int(t.rsplit("-", 1)[1]) - 0.5 for t in tickers}
t0, t1 = tu.wall_ns.min() / 1e9, tu.wall_ns.max() / 1e9
print("quotes", len(tu), "prints", len(tr), "tickers", len(tickers), "span s", round(t1 - t0))
# 1-second grid of NO bid / NO ask per ticker (forward-filled receipt-time quotes)
grid = np.arange(math.ceil(t0), math.floor(t1), 1.0); G = {}
for t, g in tu.groupby("ticker"):
    ts = g.wall_ns.values / 1e9; ix = np.searchsorted(ts, grid, side="right") - 1
    yb = np.where(ix >= 0, g.yes_bid_e4.values[np.clip(ix, 0, None)] / 1e4, np.nan); ya = np.where(ix >= 0, g.yes_ask_e4.values[np.clip(ix, 0, None)] / 1e4, np.nan)
    G[t] = {"nb": 1 - ya, "na": 1 - yb, "yb": yb}
BENCH = {t: np.full(len(grid), np.nan) for t in tickers}
for i in range(0, len(grid), 2):
    rungs = [{"ticker": t, "strike": strike[t], "no_bid": G[t]["nb"][i], "yes_bid": G[t]["yb"][i]} for t in tickers if not np.isnan(G[t]["nb"][i])]
    for t in tickers:
        if np.isnan(G[t]["nb"][i]): continue
        p = calc.neighbor_fair(rungs, t)["p"]
        if p is not None: BENCH[t][i] = p; BENCH[t][min(i + 1, len(grid) - 1)] = p
# ---- episode detection: BID WITHDRAWAL = bid drops, ask & neighbors steady, spread widens
episodes = []
for t in tickers:
    nb, na, bm = G[t]["nb"], G[t]["na"], BENCH[t]; last = -999
    for i in range(10, len(grid) - 130):
        if np.isnan(nb[i]) or np.isnan(nb[i - 10]) or np.isnan(bm[i]) or np.isnan(bm[i - 10 if not np.isnan(bm[i - 10]) else i - 11]): continue
        d_bid = nb[i] - nb[i - 10]; d_ask = na[i] - na[i - 10]; d_b = bm[i] - bm[i - 10 if not np.isnan(bm[i - 10]) else i - 11]
        sp0, sp1 = na[i - 10] - nb[i - 10], na[i] - nb[i]
        if d_bid <= -0.05 and d_ask >= -0.01 and abs(d_b) <= 0.015 and sp1 - sp0 >= 0.03 and 0.10 <= nb[i - 10] <= 0.90 and i - last > 120:
            rec = max(nb[i + 1:i + 61]) - nb[i]
            episodes.append({"ticker": t, "i": i, "t": float(grid[i]), "pre_bid": float(nb[i - 10]), "bid": float(nb[i]), "ask": float(na[i]), "drop_c": 100 * d_bid, "d_bench_c": 100 * d_b,
                             "rebound_c_60s": 100 * rec, "rebounded": bool(rec >= 0.5 * -d_bid)}); last = i
print("episodes", len(episodes), "rebounded", sum(e["rebounded"] for e in episodes))
# ---- print-only fill simulation
TT = {t: (g.wall_ns.values / 1e9, g.no_price_e4.values / 1e4, g.count_h.values / 100.0) for t, g in tr.groupby("ticker")}
def fill_buy(t, price, ts0, ts1, qty, cons):
    """NO bid at `price` resting from ts0 to ts1: prints that trade through (cons) / at-or-through (opt) fill us, in time order."""
    if t not in TT: return []
    ts, px, ct = TT[t]; a, b = np.searchsorted(ts, ts0, side="right"), np.searchsorted(ts, ts1, side="right"); out, left = [], qty
    for k in range(a, b):
        ok = px[k] < price - 1e-9 if cons else px[k] <= price + 1e-9
        if ok and left > 0:
            f = min(left, ct[k]); out.append((float(ts[k]), f)); left -= f
    return out
def fill_sell(t, price, ts0, ts1, qty, cons):
    if t not in TT: return []
    ts, px, ct = TT[t]; a, b = np.searchsorted(ts, ts0, side="right"), np.searchsorted(ts, ts1, side="right"); out, left = [], qty
    for k in range(a, b):
        ok = px[k] > price + 1e-9 if cons else px[k] >= price - 1e-9
        if ok and left > 0:
            f = min(left, ct[k]); out.append((float(ts[k]), f)); left -= f
    return out
def bid_at(t, ts):
    i = int(min(len(grid) - 1, max(0, round(ts - grid[0])))); return G[t]["nb"][i]
def run(ep, mode, qty, cons, latency, horizon, exit_kind):
    t = ep["ticker"]
    if mode == "resting":
        price, start = round(ep["pre_bid"], 2), ep["t"] - 10          # placed before the drop at the pre-drop bid
    else:
        price, start = round(ep["bid"], 2), ep["t"] + latency          # joins the post-drop bid after observing it + latency
    fills = fill_buy(t, price, start, ep["t"] + 60 + horizon, qty, cons)       # entry window: 60 s after detection
    got = sum(f for _, f in fills)
    if got == 0: return {"filled": 0.0, "pnl": 0.0, "entry": price}
    entry_fee = calc.fee(got, price, True); cash = -price * got - entry_fee; inv = got; last_fill = fills[-1][0]
    if exit_kind == "rebound":                                      # maker sell at the pre-drop bid, 60 s horizon, then timeout exit at observed bid
        target = max(round(ep["pre_bid"], 2), price + 0.02)
        sold = fill_sell(t, target, fills[0][0], fills[0][0] + horizon, got, cons); s = sum(f for _, f in sold)
        cash += target * s - calc.fee(s, target, True); inv -= s
    if inv > 1e-9:                                                  # timeout: sell residual into the observed top-of-book bid (depth NOT modelled)
        px = bid_at(t, min(fills[0][0] + horizon, grid[-1]))
        px = 0.0 if np.isnan(px) else px
        cash += px * inv - calc.fee(inv, px, False)
    return {"filled": float(got), "pnl": float(cash), "entry": price}
rows = []
for ei, ep in enumerate(episodes):
    for mode, lat in (("resting", 0), ("reactive", 0.5), ("reactive", 1.5), ("reactive", 3.0)):
        for qty in (25, 100, 800):
            for cons in (True, False):
                for h in (15, 30, 60):
                    for ek in ("rebound", "timeout"):
                        r = run(ep, mode, qty, cons, lat, h, ek); rows.append({"ep": ei, "mode": mode, "latency_s": lat, "qty": qty, "assume": "conservative" if cons else "optimistic", "horizon_s": h, "exit": ek, **r})
import pandas as pd
R = pd.DataFrame(rows); R["pnl_per_filled_c"] = np.where(R.filled > 0, 100 * R.pnl / R.filled, np.nan)
summ = []
for key, g in R.groupby(["mode", "latency_s", "qty", "assume", "horizon_s", "exit"]):
    summ.append({"mode": key[0], "latency_s": key[1], "qty": key[2], "assume": key[3], "horizon_s": key[4], "exit": key[5], "episodes": int(len(g)),
                 "fill_rate": float((g.filled > 0).mean()), "partial_share": float(((g.filled > 0) & (g.filled < key[2] - 1e-9)).mean()), "net_usd_per_eligible_episode": float(g.pnl.mean()),
                 "net_c_per_filled": float(g.pnl.sum() / g.filled.sum() * 100) if g.filled.sum() > 0 else None, "losing_share_of_fills": float((g[g.filled > 0].pnl < 0).mean()) if (g.filled > 0).any() else None,
                 "worst_usd": float(g.pnl.min())})
out = {"event": EVENT, "hour": "2026-11-25 19Z", "episodes": episodes, "n_episodes": len(episodes), "distinct_games": 1, "summary": summ,
       "labels": "PRINT-ONLY approximation; queue position, displayed depth and own latency unknown; exit depth not modelled; one game, one hour: NOT evidence for a stable beta or a tradable rule",
       "beta_note": "beta/residual scale need earlier independent games: not estimated from a single game"}
Path(__file__).with_name("hist").joinpath("replay_vamarq.json").write_text(json.dumps(out, indent=1))
s = pd.DataFrame(summ)
print(s[(s.qty == 100) & (s.horizon_s == 30) & (s.exit == "rebound") & (s.latency_s.isin([0, 1.5]))].to_string())
print(pd.DataFrame(episodes).head(8).to_string())
