"""Pure helpers for the NCAAB totals position card: fees, bid-ladder walk, required scoring rate, neighbor fair price,
hold-vs-sell. Dollars per contract throughout; $1 payoff per winning contract. No I/O, no orders."""
from __future__ import annotations
import math

TAKER_RATE, MAKER_RATE = 0.07, 0.0175      # KXNCAAMBTOTAL series fee_type quadratic_with_maker_fees, multiplier 1 (Kalshi series API)

def fee(qty: float, price: float, maker: bool = False) -> float:
    """Kalshi quadratic fee, rounded UP to the cent per fill."""
    if qty <= 0: return 0.0
    raw = (MAKER_RATE if maker else TAKER_RATE) * qty * price * (1 - price)
    return math.ceil(raw * 100 - 1e-9) / 100

def walk_bids(bids, want, inventory=None, maker=False):
    """Sell `want` contracts into `bids` [(price, qty)] best-first. Quantity is capped at inventory. One fee per level fill."""
    cap = want if inventory is None else min(want, inventory)
    fills, left, gross, fees = [], cap, 0.0, 0.0
    for p, q in bids:
        if left <= 0: break
        t = min(left, q)
        if t <= 0: continue
        fills.append((p, t)); gross += p * t; fees += fee(t, p, maker); left -= t
    got = cap - left
    return {"requested": want, "capped_to": cap, "executable": got, "unfilled": want - got, "gross": round(gross, 4),
            "fees": round(fees, 4), "net": round(gross - fees, 4), "avg": round(gross / got, 4) if got else None,
            "net_per_contract": round((gross - fees) / got, 4) if got else None, "levels": fills}

def consume(bids, qty):
    """Remove `qty` from the top of the book (levels consumed once); returns the remaining book."""
    out, left = [], qty
    for p, q in bids:
        t = min(left, q); left -= t
        if q - t > 0: out.append((p, q - t))
    return out

def trim_table(bids, sizes, inventory, maker=False):
    """Two views: each size independently from the top of book, and successive trims on a book consumed once."""
    sizes = sorted(set(min(s, inventory) for s in sizes if s > 0) | ({inventory} if inventory else set()))
    indep = [walk_bids(bids, s, inventory, maker) for s in sizes]
    succ, book, prev = [], list(bids), 0
    for s in sizes:
        step = s - prev
        w = walk_bids(book, step, inventory - prev, maker); w["slice"] = f"{prev}→{s}"; succ.append(w)
        book = consume(book, w["executable"]); prev = s
    return {"independent": indep, "successive": succ}

def scoring(K: float, S: int, m: float, period: int = 1):
    """Required / observed scoring rate (pts per minute) for the over to settle, K = displayed strike, m = regulation minutes left."""
    fl = math.floor(K); H = fl + 1 - S; under_max = fl - S
    o = {"floor_K": fl, "scored": S, "points_needed_over": H, "max_additional_under": under_max, "state": "LIVE"}
    if period >= 3: o.update(state="OVERTIME", r_required=None, r_observed=None, note="regulation over; remaining is overtime only"); return o
    if m <= 0: o.update(state="REG_END", r_required=None, r_observed=None); return o
    if m >= 40: o.update(state="PREGAME", r_required=H / 40.0, r_observed=None); return o
    o["r_required"] = H / m; o["r_observed"] = S / (40 - m)
    o["pct_faster"] = (o["r_required"] / o["r_observed"] - 1) if o["r_observed"] > 0 else None
    o["req_per40"], o["obs_per40"] = o["r_required"] * 40, o["r_observed"] * 40
    return o

def iso_increasing(xs, ys, ws):
    """Pool-adjacent-violators: weighted monotone non-decreasing fit of ys over sorted xs."""
    blocks = []
    for y, w in zip(ys, ws):
        blocks.append([y * w, w, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            a = blocks.pop(); b = blocks.pop(); blocks.append([a[0] + b[0], a[1] + b[1], a[2] + b[2]])
    out = []
    for sw, w, n in blocks: out += [sw / w] * n
    return out

def neighbor_fair(rungs, ticker, max_spread=0.20):
    """Monotone UNDER (NO) probability curve fitted to the other strikes' NO mids; evaluated at `ticker`'s strike. Excludes the strike itself.
    Returns {p, neighbors:[...]} or {p: None, reason}. Needs one usable neighbor below and one above (no extrapolation)."""
    me = next((r for r in rungs if r["ticker"] == ticker), None)
    if not me: return {"p": None, "reason": "ticker not in ladder"}
    pts = []
    for r in rungs:
        if r["ticker"] == ticker or r.get("strike") is None: continue
        nb = r.get("no_bid"); na = (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
        if nb is None or na is None or na <= nb or (na - nb) > max_spread or nb <= 0.01 or na >= 0.99: continue
        pts.append((r["strike"], (nb + na) / 2, 1 / (na - nb), r["ticker"], na - nb))
    pts.sort()
    lo = [p for p in pts if p[0] < me["strike"]]; hi = [p for p in pts if p[0] > me["strike"]]
    if not lo or not hi: return {"p": None, "reason": "no usable neighbor on both sides", "neighbors": [p[3] for p in pts]}
    fit = iso_increasing([p[0] for p in pts], [p[1] for p in pts], [p[2] for p in pts])
    a = max((i for i, p in enumerate(pts) if p[0] < me["strike"])); b = a + 1
    x0, x1 = pts[a][0], pts[b][0]; y0, y1 = fit[a], fit[b]
    p = y0 + (y1 - y0) * (me["strike"] - x0) / (x1 - x0)
    return {"p": p, "below": pts[a][3], "above": pts[b][3], "n": len(pts), "neighbors": [p_[3] for p_ in pts]}

def dislocation(rungs, ticker):
    """Cents of the NO bid / NO ask relative to the neighbor-implied under probability."""
    nf = neighbor_fair(rungs, ticker); me = next((r for r in rungs if r["ticker"] == ticker), None)
    if nf["p"] is None or not me: return {"bid_c": None, "ask_c": None, "fair": None, "reason": nf.get("reason")}
    nb = me.get("no_bid"); na = (1 - me["yes_bid"]) if me.get("yes_bid") is not None else None
    return {"fair": nf["p"], "bid_c": 100 * (nb - nf["p"]) if nb is not None else None, "ask_c": 100 * (na - nf["p"]) if na is not None else None,
            "below": nf["below"], "above": nf["above"], "n": nf["n"]}

def decision(qty, cost_total, p_house, book_bids, maker=False):
    """Forward hold-vs-sell (cost is sunk and shown separately)."""
    w = walk_bids(book_bids, qty, qty, maker)
    full = w["executable"] >= qty
    v_hold = qty * p_house if p_house is not None else None
    out = {"walk": w, "full_depth": full, "entry_basis": cost_total, "entry_avg": cost_total / qty if qty else None}
    if full and v_hold is not None:
        out.update(v_hold=v_hold, v_sell=w["net"], delta_v=v_hold - w["net"], p_breakeven=w["net"] / qty,
                   pnl_if_sell=w["net"] - cost_total, ev_if_hold=v_hold - cost_total)
    elif w["executable"] and p_house is not None:   # like-sized slice only
        n = w["executable"]; out.update(slice_qty=n, v_hold_slice=n * p_house, v_sell_slice=w["net"], delta_v_slice=n * p_house - w["net"], p_breakeven=w["net"] / n)
    return out

def ev_settle_cents(p_house, entry_total_cost, qty):
    return 100 * (p_house - entry_total_cost / qty) if qty and p_house is not None else None
