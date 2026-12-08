"""Execution evaluation (research only, submits nothing): hypothetical BUY YES 63c -> SELL YES 69c inside halftime -> first 2H media timeout.
Inputs (all read-only copies of the archive): windows.json, out/topbook_*.parquet, out/trades_*.parquet.  Spec of every rule: docs/EXECUTION_EVAL.md.
Usage: evaluate.py EXEC_DIR [--band LO HI] [--end prev|seen] [--buy 63 --sell 69] [--out NAME]"""
import argparse, glob, json, math, pathlib, sys
import duckdb, numpy as np, pandas as pd

ap = argparse.ArgumentParser()
ap.add_argument("exec_dir"); ap.add_argument("--band", nargs=2, type=float, default=[60, 70]); ap.add_argument("--end", default="prev", choices=["prev", "seen"])
ap.add_argument("--buy", type=int, default=63); ap.add_argument("--sell", type=int, default=69); ap.add_argument("--out", default="primary"); ap.add_argument("--lot", type=int, default=100)
ap.add_argument("--latency-s", type=float, default=0.0); ap.add_argument("--min-date", default="0000"); a = ap.parse_args()
X = pathlib.Path(a.exec_dir); BUY, SELL = a.buy * 100, a.sell * 100; LOT_H = a.lot * 100            # prices e4, quantities hundredths of a contract
W = [w for w in json.load(open(X / "windows.json")) if w["halftime_ns"] and w["media_ns"] and w["media_ns"] > w["halftime_ns"]]

# ------------------------------------------------------------------ fees: Kalshi KXNCAAMBGAME = quadratic_with_maker_fees, multiplier 1 (series API, fee_changes since 2025-11-15)
# as apps/nba-001/src/account.rs fill_fee_micros: taker 0.07 x C x P x (1-P); maker 0.0175 x C x P x (1-P); rounded UP. The balance is cent precision (FeeModel BalancePrecision::Cent): ceil to the cent per order.
def fee_per_contract(price_e4: float, taker: bool, lot=a.lot) -> float:
    p = price_e4 / 1e4
    raw = (0.07 if taker else 0.0175) * lot * p * (1 - p)
    return math.ceil(raw * 100 - 1e-9) / 100 / lot * 100               # cents per contract, order-level cent ceil at `lot` contracts
def fee_unrounded(price_e4, taker):
    p = price_e4 / 1e4; return (0.07 if taker else 0.0175) * p * (1 - p) * 100

# ------------------------------------------------------------------ data
con = duckdb.connect(str(X / "eval.duckdb")); con.execute("set memory_limit='1500MB'"); con.execute("set threads=2")
if not con.execute("select count(*) from information_schema.tables where table_name='tb'").fetchone()[0]:
    tbf = sorted(glob.glob(str(X / "out/topbook_*.parquet"))); trf = sorted(glob.glob(str(X / "out/trades_*.parquet")))
    con.execute("create table tb as select ticker, wall_ns, best_bid_e4, bid_qty_h, best_ask_e4, ask_qty_h, trust, depth_bid_3_qty_h, depth_ask_3_qty_h, rec_idx from read_parquet(?) order by ticker, wall_ns, rec_idx", [tbf])
    con.execute("create table tr as select ticker, wall_ns, yes_price_e4, count_h, taker_side, trade_id, source from read_parquet(?) order by ticker, wall_ns", [trf])
    print("ingested topbook", con.execute("select count(*) from tb").fetchone(), "trades", con.execute("select count(*) from tr").fetchone())
pulled_hours = {pathlib.Path(f).stem.split("_", 1)[1] for f in glob.glob(str(X / "out/topbook_*.parquet"))}

def state_at(rows, t):
    """last topbook row with wall_ns <= t -> dict or None. rows: ndarray structured (wall, bid, bq, ask, aq, trusted, d3b, d3a)."""
    i = np.searchsorted(rows["wall"], t, side="right") - 1
    return None if i < 0 else {k: rows[k][i] for k in rows.dtype.names} | {"i": i}

def load(ticker, lo, hi):
    r = con.execute("select wall_ns, coalesce(best_bid_e4,-1), coalesce(bid_qty_h,0), coalesce(best_ask_e4,-1), coalesce(ask_qty_h,0), (trust='TRUSTED')::int, depth_bid_3_qty_h, depth_ask_3_qty_h "
                    "from tb where ticker=? and wall_ns between ? and ? order by wall_ns, rec_idx", [ticker, lo, hi]).fetchall()
    dt = np.dtype([("wall", "i8"), ("bid", "i8"), ("bq", "i8"), ("ask", "i8"), ("aq", "i8"), ("ok", "i1"), ("d3b", "i8"), ("d3a", "i8")])
    rows = np.array(r, dtype=dt) if r else np.zeros(0, dtype=dt)
    t = con.execute("select wall_ns, yes_price_e4, count_h, taker_side from tr where ticker=? and wall_ns between ? and ? and yes_price_e4 is not null order by wall_ns", [ticker, lo, hi]).fetchall()
    tdt = np.dtype([("wall", "i8"), ("px", "i8"), ("q", "i8"), ("sell", "i1")])             # sell=1: taker sold YES (taker_side 'no' hits the YES bid); sell=0: taker bought YES (lifts the ask)
    trd = np.array([(w, p, q, 1 if s == "no" else 0) for w, p, q, s in t], dtype=tdt) if t else np.zeros(0, dtype=tdt)
    return rows, trd

# ------------------------------------------------------------------ resting-order fill models
def rest_fill(side, L, t0, t1, rows, trd, model, st0):
    """A resting limit order on the YES book posted at t0 (our lot = LOT_H). side 'buy' (bid at L) or 'sell' (ask at L).
    Returns (t, price_e4, taker_flag, info) or None. Marketable at post: fills now at the touch price as a taker (displayed size).
    conservative C: only a trade strictly THROUGH our price fills us (a buy fills on a taker-sell < L, a sell on a taker-buy > L), irrespective of queue.
    visible-queue Q: queue ahead = displayed size at our price when the book is at our price (0 when we improve the market); unknown (-> through) when we are behind the touch;
                     we fill once trade volume AT our price since posting exceeds queue_ahead + our lot, or any trade goes through. Cancels ahead are ignored (conservative).
    optimistic O: any trade at our price or through it, or the opposite quote reaching our price, fills us (front of queue assumed)."""
    if st0 is None: return None
    buy = side == "buy"
    bid, ask = st0["bid"], st0["ask"]
    if buy and ask != -1 and ask <= L: return (t0, ask, True, {"marketable": True, "disp_qty": int(st0["aq"])})
    if (not buy) and bid != -1 and bid >= L: return (t0, bid, True, {"marketable": True, "disp_qty": int(st0["bq"])})
    sel = trd[(trd["wall"] > t0) & (trd["wall"] <= t1)]
    if buy:
        thr = sel[(sel["sell"] == 1) & (sel["px"] < L)]; at = sel[(sel["sell"] == 1) & (sel["px"] == L)]
        best, touch_level = bid, (bid == L)
        better = (bid != -1 and bid < L) or bid == -1
    else:
        thr = sel[(sel["sell"] == 0) & (sel["px"] > L)]; at = sel[(sel["sell"] == 0) & (sel["px"] == L)]
        best, touch_level = ask, (ask == L)
        better = (ask != -1 and ask > L) or ask == -1
    tt = int(thr["wall"][0]) if len(thr) else None
    if model == "C":
        return (tt, L, False, {}) if tt is not None else None
    if model == "Q":
        cand = [tt] if tt is not None else []
        if better or touch_level:
            ahead = 0 if better else int(st0["bq"] if buy else st0["aq"])
            if len(at):
                cum = np.cumsum(at["q"]); k = np.searchsorted(cum, ahead + LOT_H, side="left")
                if k < len(at): cand.append(int(at["wall"][k]))
        return (min(cand), L, False, {"queue_ahead_h": ahead if (better or touch_level) else None}) if cand else None
    # optimistic
    cand = [tt] if tt is not None else []
    if len(at): cand.append(int(at["wall"][0]))
    r = rows[(rows["wall"] > t0) & (rows["wall"] <= t1) & (rows["ok"] == 1)]
    if buy:
        q = r[(r["ask"] != -1) & (r["ask"] <= L)]
    else:
        q = r[(r["bid"] != -1) & (r["bid"] >= L)]
    if len(q): cand.append(int(q["wall"][0]))
    return (min(cand), L, False, {}) if cand else None

# ------------------------------------------------------------------ per game / contract
res = []
for g in W:
    day = pd.Timestamp(g["halftime_ns"], unit="ns").strftime("%Y-%m-%d")
    if day < a.min_date: continue
    T0 = g["halftime_ns"] + int(a.latency_s * 1e9); T1 = (g["media_prev_poll_ns"] if a.end == "prev" and g["media_prev_poll_ns"] else g["media_ns"])
    if T1 <= T0: continue
    hr0 = pd.Timestamp(T0, unit="ns").strftime("%Y-%m-%d_%H")
    fin = (g["fin_home"], g["fin_away"]) if g["fin_home"] is not None and g["fin_away"] is not None else None
    for side_name, tk in (("home", g["home_ticker"]), ("away", g["away_ticker"])):
        rows, trd = load(tk, T0 - 90 * 60 * 10**9, T1 + 3 * 60 * 10**9)
        st0 = state_at(rows, T0)
        c = {"gid": g["espn_game_id"], "date": day, "side": side_name, "ticker": tk, "T0": T0, "T1": T1, "win_s": (T1 - T0) / 1e9, "hour_pulled": hr0 in pulled_hours,
             "n_rows_total": len(rows), "n_rows_win": int(((rows["wall"] > T0) & (rows["wall"] <= T1)).sum()), "n_trades_win": int(((trd["wall"] > T0) & (trd["wall"] <= T1)).sum())}
        c["state_ok"] = bool(st0 is not None and st0["ok"] == 1 and st0["bid"] != -1 and st0["ask"] != -1)
        if st0 is not None:
            c.update(age_s=(T0 - st0["wall"]) / 1e9, bid0=st0["bid"] / 100 if st0["bid"] != -1 else None, ask0=st0["ask"] / 100 if st0["ask"] != -1 else None,
                     bq0=st0["bq"] / 100, aq0=st0["aq"] / 100, d3b0=st0["d3b"] / 100, d3a0=st0["d3a"] / 100)
        if c["state_ok"]:
            c["mid0"] = (st0["bid"] + st0["ask"]) / 200
            # naive touch statistics (NOT fills): did any quote or print reach the level inside the window
            wr = rows[(rows["wall"] > T0) & (rows["wall"] <= T1)]; wt = trd[(trd["wall"] > T0) & (trd["wall"] <= T1)]
            c["touch_buy_any"] = bool(((wr["ask"] != -1) & (wr["ask"] <= BUY)).any() or (wt["px"] <= BUY).any() or (st0["ask"] <= BUY))
            c["touch_sell_any"] = bool(((wr["bid"] != -1) & (wr["bid"] >= SELL)).any() or (wt["px"] >= SELL).any())
            c["won"] = None if fin is None or fin[0] == fin[1] else (fin[0] > fin[1]) == (side_name == "home")
            c["eligible"] = bool(a.band[0] <= c["mid0"] <= a.band[1])
            if c["eligible"]:
                for m in ("C", "Q", "O"):
                    e = rest_fill("buy", BUY, T0, T1, rows, trd, m, st0)
                    rec = {"entry": e is not None}
                    if e is not None:
                        te, pe, tke, inf = e
                        rec.update(t_entry=te, p_entry=pe, entry_taker=tke, entry_marketable=bool(inf.get("marketable")), entry_wait_s=(te - T0) / 1e9)
                        ste = state_at(rows, te)
                        x = rest_fill("sell", SELL, te, T1, rows, trd, m, ste)
                        rec["exit"] = x is not None
                        fee_in = fee_per_contract(pe, tke)
                        if x is not None:
                            tx, px, tkx, _ = x
                            rec.update(t_exit=tx, p_exit=px, exit_taker=tkx, exit_wait_s=(tx - te) / 1e9)
                            fee_out = fee_per_contract(px, tkx)
                            rec["pnl_gross"] = (px - pe) / 100; rec["fees"] = fee_in + fee_out; rec["pnl_net"] = rec["pnl_gross"] - rec["fees"]; rec["pnl_net_unrounded"] = rec["pnl_gross"] - fee_unrounded(pe, tke) - fee_unrounded(px, tkx)
                            rec["outcome"] = "round_trip"
                        else:
                            stT = state_at(rows, T1)
                            bidT = stT["bid"] if stT is not None and stT["ok"] == 1 else -1
                            rec["bidT"] = bidT / 100 if bidT != -1 else None
                            # (i) flatten at the window end by selling into the best bid as a taker (no bid -> zero value)
                            xp = bidT if bidT != -1 else 0
                            rec["pnl_flat_net"] = (xp - pe) / 100 - fee_in - (fee_per_contract(xp, True) if xp > 0 else 0)
                            rec["pnl_flat_gross"] = (xp - pe) / 100
                            # (ii) hold to settlement (no settlement fee)
                            rec["pnl_hold_net"] = None if c["won"] is None else ((100 if c["won"] else 0) - pe / 100) - fee_in
                            rec["outcome"] = "entry_only"
                    else:
                        rec["outcome"] = "no_entry"
                    for k, v in rec.items(): c[f"{m}_{k}"] = v
        res.append(c)
D = pd.DataFrame(res); D.to_csv(X / f"contracts_{a.out}.csv", index=False)
print("contracts", len(D), "games", D.gid.nunique())
