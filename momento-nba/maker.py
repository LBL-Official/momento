"""Maker panel backend for the momento desk (NCAAB and NBA O/U NO market making). Read-only: public data + the Pinnacle board file; submits nothing.
Per strike: Pinnacle fair P(under), the sigma and the price sensitivity (cents the NO price moves per point of total, i.e. the strike's 'delta' to the line), a suggested maker bid
(Pin bid: clears maker fee + 1c vs Pinnacle fair, never above ask - 1c), contracts for the owner's $ size, history of passive NO bids at the touch (fill rate, share of size filled,
hit rates of +8/12/16c within 5 min, expected result per filled contract: momento-ncaab/hist/maker_stats.json, strict and optimistic fills), recent printed flow through the bid (public
trades, last 5 min), and a Pinnacle-moved-first warning (Pinnacle's total moved, Kalshi's implied total did not)."""
from __future__ import annotations
import asyncio, collections, json, math, time
from pathlib import Path
HERE = Path(__file__).parent
STATS_F = HERE.parent / "momento-ncaab" / "hist" / "maker_stats.json"
_stats = {"v": None, "t": 0.0}
BUCKETS = [(25, 35), (35, 45), (45, 55), (55, 65), (65, 75)]

def stats():
    if _stats["v"] is None or time.time() - _stats["t"] > 600:
        try: _stats["v"] = json.loads(STATS_F.read_text())
        except Exception: _stats["v"] = {"cells": {}}
        _stats["t"] = time.time()
    return _stats["v"]

def window_of(game: dict, scope: str) -> str:
    """The trading moment the history is keyed by: HT (halftime), 1H-LAST (late first half), 2H-TO1 (early second half), else ALL. Full game only."""
    if scope != "full" or game.get("state") != "in": return "ALL"
    el, p = game.get("elapsed") or 0.0, game.get("period") or 0
    if game.get("halftime") or (p == 1 and el >= 19.9): return "HT"
    if p == 1 and el >= 14.0: return "1H-LAST"
    if p == 2 and 20.0 <= el <= 29.0: return "2H-TO1"
    return "ALL"

def cell(win: str, no_mid_c: float):
    for lo, hi in BUCKETS:
        if lo <= no_mid_c < hi:
            c = stats().get("cells", {}).get(f"{win}|{lo}-{hi}") or stats().get("cells", {}).get(f"ALL|{lo}-{hi}")
            return c, (win if f"{win}|{lo}-{hi}" in stats().get("cells", {}) else "ALL"), f"{lo}-{hi}c"
    return None, win, None

def sensitivity_c_per_pt(K: float, mu: float, sigma: float) -> float:
    """d P(under K) / d mu is -phi((K-mu)/sigma)/sigma: how many cents the NO fair price loses per +1 point on the expected total. Largest at the money."""
    z = (K - mu) / sigma; return 100 * math.exp(-0.5 * z * z) / (sigma * math.sqrt(2 * math.pi))

def pin_warning(hist_pin, hist_kal, now: float, win_s: float = 90.0):
    """Pinnacle moved first: |d mu| >= 0.6 pt over the last win_s while Kalshi's implied total moved less than half as much. direction = what to do with NO bids."""
    def delta(h):
        pts = [(t, v) for t, v in h if now - t <= win_s and v is not None]
        return (pts[-1][1] - pts[0][1]) if len(pts) >= 2 else None
    dp, dk = delta(hist_pin), delta(hist_kal)
    if dp is None or abs(dp) < 0.6: return None
    if dk is not None and abs(dk) >= 0.5 * abs(dp) and (dk * dp) > 0: return None
    return {"pin_move_pts": dp, "kalshi_move_pts": dk, "text": f"Pinnacle total {dp:+.1f} pts in {win_s:.0f}s, Kalshi {('%+.1f' % dk) if dk is not None else 'n/a'}: " + ("NO fair falls, pull resting NO bids" if dp > 0 else "NO fair rises, NO bids are cheap vs Pinnacle")}

def suggested_bid(p_under: float, no_bid_c: int | None, no_ask_c: int | None, qty_ref: int, pin_mod) -> dict | None:
    pb = pin_mod.max_maker_bid_c(p_under, qty_ref)
    if pb is None or no_ask_c is None: return None
    bid = min(pb, no_ask_c - 1)
    if no_bid_c is not None and bid < no_bid_c: return {"price_c": None, "pin_bid_c": pb, "note": f"Pin bid {pb}c is below the best bid {no_bid_c}c: you would queue behind it"}
    return {"price_c": bid, "pin_bid_c": pb, "note": None}

def build_rows(rungs, pfit, usd, win, no_books_flow, pin_mod, calc):
    rows = []
    for r in rungs:
        K = r["strike"]
        if K is None or r.get("yes_bid") is None or r.get("yes_ask") is None or not (r["yes_bid"] > 0 and r["yes_ask"] < 1 and r["yes_ask"] > r["yes_bid"]): continue
        nb, na = round((1 - r["yes_ask"]) * 100), round((1 - r["yes_bid"]) * 100); nm = (nb + na) / 2
        if not (20 <= nm <= 80): continue
        row = {"ticker": r["ticker"], "strike": K, "no_bid_c": nb, "no_ask_c": na, "no_mid_c": nm, "spread_c": na - nb}
        if pfit and abs(K * 2 - round(K * 2)) < 1e-9 and abs(K - round(K)) > 1e-9:
            pu = pin_mod.p_under(pfit, K); row["p_pin"] = pu; row["z"] = (K - pfit["mu"]) / pfit["sigma"]
            row["sens_c_per_pt"] = sensitivity_c_per_pt(K, pfit["mu"], pfit["sigma"]); row["gap_c"] = 100 * pu - nm
            sb = suggested_bid(pu, nb, na, int(usd / 0.5), pin_mod); row["bid"] = sb
            if sb and sb.get("price_c") is not None:
                p = sb["price_c"]; q = int(usd / (p / 100)); row["qty"] = q; fee = 100 * calc.fee(q, p / 100, True) / q
                row["edge_at_bid_c"] = 100 * pu - p - fee
        c, wused, bk = cell(win, nm)
        if c: row["hist"] = {**{k: c.get(k) for k in ("fill_rate", "fill_frac_median", "hit8", "hit12", "hit16", "ev8_c", "ev12_c", "ev16_c", "opt_fill_rate", "opt_fill_frac_median", "opt_hit8", "opt_hit12", "opt_hit16", "opt_ev12_c", "p_maxup_ge8", "n", "n_filled")}, "window": wused, "bucket": bk}
        if r["ticker"] in no_books_flow: row["flow"] = no_books_flow[r["ticker"]]
        rows.append(row)
    rows.sort(key=lambda x: -(x.get("edge_at_bid_c") if x.get("edge_at_bid_c") is not None else -99))
    return rows

def register(app, S, get, find_event, board, pin_mod, calc, KALSHI, LEAGUE, SCOPE):
    from fastapi import HTTPException
    flow_cache = {}; PH = collections.defaultdict(lambda: collections.deque(maxlen=240)); KH = collections.defaultdict(lambda: collections.deque(maxlen=240))

    def _fit(g, e, scope):
        return board.for_kalshi(e["teams"][0], e["teams"][1], e.get("start"), league="NBA" if LEAGUE == "nba" else "NCAA", period="num_0" if scope == "full" else "num_1") if e.get("teams") and e["teams"][0] else None

    def _kal_implied(rungs):
        try:
            curve = calc.market_curve(rungs); return calc.curve_quantile(curve, 0.5)
        except Exception: return None

    async def track():
        """Every 2 s keep short histories of Pinnacle's total and Kalshi's implied total for live games (for the Pinnacle-moved warning)."""
        while True:
            try:
                now = time.time()
                for g in list(S["games"].values()):
                    if g["state"] != "in": continue
                    e = find_event(g, "full")
                    if not e: continue
                    f = _fit(g, e, "full")
                    if f: PH[g["id"]].append((now, f["mu"])); KH[g["id"]].append((now, _kal_implied([r for r in e["rungs"] if r["strike"] is not None])))
            except Exception: pass
            await asyncio.sleep(2)

    async def flow(ticker, bid_c):
        key = (ticker, bid_c); v = flow_cache.get(key)
        if v and time.time() - v[0] < 8: return v[1]
        try:
            d = await get(f"{KALSHI}/markets/trades", {"ticker": ticker, "min_ts": int(time.time() - 300), "limit": 500})
            thr = yes_thr = 0.0; at = 0.0; up8 = 0.0
            for t in d.get("trades", []):
                if t.get("is_block_trade"): continue
                npx = float(t["no_price_dollars"]) * 100; n = float(t["count_fp"])
                if t["taker_side"] == "yes" and npx < bid_c - 1e-9: thr += n
                elif t["taker_side"] == "yes" and abs(npx - bid_c) < 1e-9: at += n
                if t["taker_side"] == "no" and npx >= bid_c + 8 - 1e-9: up8 += n
            out = {"through_5m": thr, "at_5m": at, "up8_5m": up8}
        except Exception: out = None
        flow_cache[key] = (time.time(), out); return out

    @app.on_event("startup")
    async def _start_track(): asyncio.create_task(track())

    @app.get("/api/maker")
    async def maker(gid: str, scope: str = "full", usd: float = 1000.0, top: int = 6):
        g = S["games"].get(gid); e = find_event(g, scope) if g and scope in SCOPE else None
        if not e: raise HTTPException(404, "unknown game or scope")
        usd = max(50.0, min(float(usd), 20000.0)); rungs = [r for r in e["rungs"] if r["strike"] is not None]; pfit = _fit(g, e, scope); win = window_of(g, scope)
        rows = build_rows(rungs, pfit, usd, win, {}, pin_mod, calc)
        cand = [r for r in rows if (r.get("bid") or {}).get("price_c") is not None][:top]
        fl = await asyncio.gather(*(flow(r["ticker"], r["bid"]["price_c"]) for r in cand)) if cand else []
        for r, f in zip(cand, fl):
            if f: r["flow"] = {**f, "pct_of_size": (100 * f["through_5m"] / r["qty"]) if r.get("qty") else None}
        warn = pin_warning(PH.get(gid, []), KH.get(gid, []), time.time()) if pfit and g["state"] == "in" else None
        h = stats()
        return {"ok": True, "gid": gid, "scope": scope, "usd": usd, "window": win, "state": g["state"], "period": g["period"], "clock": g.get("clock"), "elapsed": g["elapsed"], "timeout": bool(((g.get("kx") or {}).get("timeout"))),
                "pin": ({k: pfit[k] for k in ("mu", "sigma", "age_s", "board_age_s", "live", "pin_game", "n", "resid_pp")} if pfit else None), "warning": warn, "rows": rows,
                "hist_meta": {"games": h.get("n_games"), "samples": h.get("n_samples"), "span": h.get("span"), "note": "history of passive NO bids at the touch in the same window and price bucket; strict = filled only by prints through the bid (worst case), opt = at or through"}}
