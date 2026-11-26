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

# ------------------------------------------------------------------ price-aware strike selection (settlement / hold view)
def no_ask_levels(yes_bids):
    """Buying NO lifts the NO asks, which are the complements of resting YES bids: ask price = 1 - yes bid, same size. Best (cheapest) first."""
    return sorted(((round(1 - p, 4), q) for p, q in yes_bids if q > 0), key=lambda x: x[0])

def buy_cost(asks, qty):
    """Walk the ask book for `qty`; taker fee per level fill. Returns cents/contract all-in, or insufficient depth."""
    left, gross, fees, filled = qty, 0.0, 0.0, 0.0
    for p, q in asks:
        if left <= 0: break
        t = min(left, q)
        if t <= 0: continue
        gross += p * t; fees += fee(t, p); left -= t; filled += t
    out = {"requested": qty, "filled": filled, "depth_ok": left <= 1e-9, "gross": round(gross, 4), "fees": round(fees, 4)}
    out["cost_c"] = 100 * (gross + fees) / filled if filled else None
    out["top_c"] = 100 * asks[0][0] if asks else None
    out["avg_pre_fee_c"] = 100 * gross / filled if filled else None
    return out

def edge_c(p_house, cost_c):
    return None if p_house is None or cost_c is None else 100 * p_house - cost_c

def hurdle_text(K, S, m, period=1):
    """Over needs: next winning integer. 'distance to K' is reported separately so the two are never confused."""
    fl = math.floor(K); H = fl + 1 - S
    if period >= 3: return {"state": "OVERTIME", "H": H, "text": f"Overtime: over needs final ≥ {fl+1} (reg. clock over)"}
    if H <= 0: return {"state": "CROSSED", "H": H, "text": f"Over already won ({S} > {fl})"}
    if m <= 0: return {"state": "REG_END", "H": H, "text": f"Regulation over: over needs {H} more (OT only)"}
    mm = int(m); ss = int(round((m - mm) * 60))
    if ss == 60: mm, ss = mm + 1, 0
    return {"state": "LIVE", "H": H, "text": f"Over needs {H} in {mm}:{ss:02d}", "min_final": fl + 1, "distance_to_K": K - S, "r_required": H / m if m > 0 else None}

def upgrade(K1, K2, p1, p2, asks1, asks2, qty, p_mass=None):
    """Pay for K2 instead of K1 (K2 > K1). U = 100*P(floor K1 < T <= floor K2) - [C2 - C1] = E2 - E1.
    Separates quantity (depth walk) and fee differences: dC = (top-of-book price diff) + (depth/size effect) + (fee diff)."""
    b1, b2 = buy_cost(asks1, qty), buy_cost(asks2, qty)
    if b1["cost_c"] is None or b2["cost_c"] is None or p1 is None or p2 is None: return None
    mass = (p2 - p1) if p_mass is None else p_mass
    dC = b2["cost_c"] - b1["cost_c"]
    top = b2["top_c"] - b1["top_c"]
    fee_c = 100 * b2["fees"] / b2["filled"] - 100 * b1["fees"] / b1["filled"]
    depth_c = (b2["avg_pre_fee_c"] - b1["avg_pre_fee_c"]) - top
    lo, hi = math.floor(K1) + 1, math.floor(K2)
    return {"mass_c": 100 * mass, "dC": dC, "U": 100 * mass - dC, "E_diff": edge_c(p2, b2["cost_c"]) - edge_c(p1, b1["cost_c"]),
            "top_diff_c": top, "depth_effect_c": depth_c, "fee_diff_c": fee_c, "finals": (lo, hi), "n_finals": hi - lo + 1,
            "text": f"Pay {dC:.0f}¢ more (all-in, size {qty:g}) to cover finals {lo}–{hi}. House values those outcomes at {100*mass:.0f}¢. Upgrade: {100*mass-dC:+.0f}¢ (price diff {top:.0f}¢ at top of book, {depth_c:+.1f}¢ depth, {fee_c:+.1f}¢ fees)."}

def market_curve(rungs):
    """Fresh monotone market-implied UNDER curve: P(T <= floor K) at each quoted strike from NO mids, PAV-fit with 1/spread weights.
    Returns [(floor K, p_fit, p_bid, p_ask)] sorted, skipping stale / one-sided / very wide quotes."""
    pts = []
    for r in rungs:
        nb = r.get("no_bid"); na = (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
        if r.get("strike") is None or nb is None or na is None or na <= nb or (na - nb) > 0.25 or nb <= 0.01 or na >= 0.99: continue
        pts.append((math.floor(r["strike"]), (nb + na) / 2, nb, na, 1 / (na - nb), r["ticker"]))
    pts.sort()
    if len(pts) < 3: return []
    fit = iso_increasing([p[0] for p in pts], [p[1] for p in pts], [p[4] for p in pts])
    return [(p[0], f, p[2], p[3], p[5]) for p, f in zip(pts, fit)]

def curve_quantile(curve, q):
    """Final total t with P(T<=t)=q by linear interpolation inside the quoted range; None outside (insufficient ladder coverage)."""
    if not curve or q < curve[0][1] or q > curve[-1][1]: return None
    for (x0, y0, *_), (x1, y1, *_) in zip(curve, curve[1:]):
        if y0 <= q <= y1: return x0 if y1 == y0 else x0 + (q - y0) / (y1 - y0) * (x1 - x0)
    return None

def spread_summary(q16, q50, q84):
    if q16 is None or q84 is None: return {"w68": None, "median": q50, "note": "insufficient ladder coverage"}
    return {"w68": (q84 - q16) / 2, "median": q50, "q16": q16, "q84": q84}

def curve_p(curve, x):
    """Market under probability at final-total x (interpolated, clamped to quoted range -> None outside)."""
    if not curve or x < curve[0][0] or x > curve[-1][0]: return None
    for (x0, y0, *_), (x1, y1, *_) in zip(curve, curve[1:]):
        if x0 <= x <= x1: return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None

def exit_capacity(bids, qty, tol_c=1):
    """Quantity sellable within tol_c cents of the best NO bid (boundary included), from displayed bids [(price_usd, qty)] best first.
    Mirrors web/decision.js exitCapacity. Fractions stay fractional."""
    if not bids or qty <= 0: return {"best_c": None, "within_qty": 0.0, "exit_qty": 0.0, "pct": 0.0, "outside": qty}
    best = round(bids[0][0] * 100); within = sum(q for p, q in bids if round(p * 100) >= best - tol_c)
    ex = min(qty, within); return {"best_c": best, "best_qty": bids[0][1], "within_qty": within, "exit_qty": ex, "pct": 100 * ex / qty, "outside": qty - ex}
