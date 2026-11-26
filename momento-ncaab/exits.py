"""Exit controller for bot-owned NO inventory (pure functions; no I/O). Exits take priority over entries and are never blocked by the new-entry window,
model disagreement, minimum entry spread or a missing neighbor strike. They need: verified identity, owned inventory, a fresh executable book.
Units: prices in cents (NO terms) unless a name ends in _usd. Bids are [(price_usd, qty)] best first (as returned by the order book)."""
from __future__ import annotations
import math
import calc

def fee_per_c(price_c: float, qty: float, maker: bool) -> float:
    """Fee in cents per contract for an order of `qty` at `price_c` (cent rounding per fill, spread over the order)."""
    return 100 * calc.fee(max(qty, 1), price_c / 100, maker) / max(qty, 1)

def liquidation(bids: list, qty: float, basis_c: float, target_c: float) -> dict:
    """Walk the fresh NO bids for `qty` as a taker sale. Returns the full-size result plus the best executable partial: the largest quantity whose
    cumulative net (after taker fee, vs all-in basis) is >= target_c per contract ('tp_qty'), and the quantity the visible depth can absorb at all ('depth_qty')."""
    full = calc.walk_bids(bids, qty, qty, maker=False)
    out = {"qty": qty, "depth_qty": full["executable"], "unfilled": full["unfilled"], "full_net_usd": full["net"], "full_avg_c": 100 * full["avg"] if full["avg"] else None,
           "full_net_c_vs_basis": (100 * full["net"] / full["executable"] - basis_c) if full["executable"] else None, "tp_qty": 0.0, "tp_net_c": None, "shortfall": full["unfilled"] > 1e-9}
    cum_q = cum_g = cum_f = 0.0
    for p, q in bids:
        take = min(q, qty - cum_q)
        if take <= 0: break
        cum_q += take; cum_g += p * take; cum_f += calc.fee(take, p, False)
        net_c = 100 * (cum_g - cum_f) / cum_q - basis_c
        if net_c >= target_c: out["tp_qty"], out["tp_net_c"] = cum_q, net_c
    return out

def maker_offer_price(basis_c: float, target_c: float, qty: float, bid_c: float | None, ask_c: float | None) -> dict:
    """Lowest whole-cent offer that earns target_c net after the maker exit fee, versus the market. marketable = that price is at or below the best bid
    (a taker sale already earns the target: the take-profit rule handles it, no resting offer is needed)."""
    p = max(1, math.ceil(basis_c + target_c))
    while p < 99 and p - fee_per_c(p, qty, True) - basis_c < target_c - 1e-9: p += 1
    post = max(p, (bid_c + 1) if bid_c is not None else p)
    return {"p_min": p, "post_c": min(99, post), "marketable": bid_c is not None and p <= bid_c, "vs_ask_c": (min(99, post) - ask_c) if ask_c is not None else None}

def capabilities(*, paused: bool, disarmed: bool, score_stale: bool, ladder_stale: bool, book_stale: bool, market_ok: bool, allow_new_bids: bool, allow_maker_exits: bool,
                 allow_taker_exits: bool) -> dict:
    """What the strategy may do right now. PAUSE: no new bids, exits continue. DISARM (emergency stop): no new bids, no NEW resting offers, resting bids are
    cancelled, reduce-only taker exits still allowed because they only close risk. Stale score/ladder: no new bids (exits do not need the score). Stale book or
    suspended market: nothing can be priced or placed; cancels still go out; the unexecuted quantity is recorded and retried when eligible."""
    cap = {"new_bids": allow_new_bids and not (paused or disarmed or score_stale or ladder_stale or book_stale or not market_ok),
           "maker_exits": allow_maker_exits and not (disarmed or book_stale or not market_ok),
           "taker_exits": allow_taker_exits and not (book_stale or not market_ok), "cancel_bids": paused or disarmed or score_stale or ladder_stale or book_stale or not market_ok}
    cap["reason"] = [k for k, v in (("paused", paused), ("disarmed", disarmed), ("score stale", score_stale), ("ladder stale", ladder_stale), ("book stale", book_stale), ("market not active", not market_ok)) if v]
    return cap

def lifecycle(owned_qty: float, resting_bids: int, resting_offers: float, sold_qty: float, last_taker_s: float | None, now: float) -> str:
    if owned_qty <= 1e-9: return "flat" if sold_qty > 1e-9 else ("entry working" if resting_bids else "idle")
    if last_taker_s is not None and now - last_taker_s < 20: return "reducing"
    if resting_offers > 1e-9: return "exit working"
    return "partially filled" if resting_bids else "holding (no exit working)"

def exit_plan(*, ticker: str, lots: dict, bids: list, best_bid_c: float | None, best_ask_c: float | None, resting_offers: list, pending_sell_qty: float, pending_cancel_ids: set,
              elapsed: float | None, period: int, cap: dict, cfg: dict, now: float) -> dict:
    """Actions for ONE ticker. lots = lots.rebuild()[ticker] (owned inventory only). resting_offers = our resting sell orders [{order_id, price_c, remaining}].
    Reservation rule: working + pending sell quantity <= owned remaining, counting orders whose cancel is not yet acknowledged."""
    owned = lots.get("owned_qty", 0.0); basis = lots.get("basis_c"); acts = []; info = {"owned_qty": owned, "basis_c": basis}
    if owned < 1e-9 or basis is None: return {"actions": [], "info": {**info, "next": "nothing owned"}}
    working = sum(o["remaining"] for o in resting_offers)          # offers whose cancel is not yet acknowledged are still listed here, so they stay reserved
    reserved = working + pending_sell_qty
    free = max(0.0, owned - reserved)
    tgt = cfg["tp_target_c"]; liq = liquidation(bids, owned, basis, tgt) if bids else None
    info.update(liq_net_usd=(liq["full_net_usd"] if liq else None), liq_depth_qty=(liq["depth_qty"] if liq else 0.0), shortfall=(liq["shortfall"] if liq else True), tp_qty=(liq["tp_qty"] if liq else 0.0),
                reserved=reserved, free=free, target_c=tgt, hold_s=(now - lots["first_ts"]) if lots.get("first_ts") else None)
    preclose = (period > 2) or (elapsed is not None and elapsed >= cfg["flatten_elapsed"])
    # 1. pre-close unwind: sell everything executable, any price (the loss is accepted; any shortfall is reported, never hidden)
    if preclose and cap["taker_exits"] and bids:
        q = min(free, liq["depth_qty"])
        if resting_offers:
            for o in resting_offers: acts.append({"type": "cancel", "order_id": o["order_id"], "ticker": ticker, "why": "pre-close unwind: free the reserved inventory", "prio": 0})
        if q >= 1: acts.append({"type": "place", "kind": "ioc_sell_no", "ticker": ticker, "price_c": round(100 * bids[0][0]), "qty": int(q), "why": "pre-close unwind (any price)", "prio": 0})
        info["next"] = f"pre-close unwind {int(q)} of {owned:.0f}" + (f", shortfall {liq['unfilled']:.0f} (no visible depth)" if liq["shortfall"] else ""); return {"actions": acts, "info": info}
    # 2. reduce-only take-profit: real bid depth delivers the target after both fees, regardless of model fair
    if cap["taker_exits"] and liq and liq["tp_qty"] >= 1 and free >= 1:
        q = int(min(liq["tp_qty"], free)); acts.append({"type": "place", "kind": "ioc_sell_no", "ticker": ticker, "price_c": round(100 * bids[0][0]), "qty": q,
                                                         "why": f"take-profit: depth earns {liq['tp_net_c']:+.2f}¢/contract net >= {tgt}¢", "prio": 1})
        info["next"] = f"take-profit {q}"
        if free < liq["tp_qty"] and resting_offers and not pending_cancel_ids:        # the rest is reserved by our own offers: release it for the next pass
            for o in resting_offers: acts.append({"type": "cancel", "order_id": o["order_id"], "ticker": ticker, "why": "take-profit available on reserved inventory", "prio": 1})
        return {"actions": acts, "info": info}
    # 3. aging / adverse-move policy
    hold = info["hold_s"] or 0.0
    if cap["taker_exits"] and cfg["age_reduce_s"] > 0 and hold >= cfg["age_reduce_s"] and liq and liq["full_net_c_vs_basis"] is not None and liq["full_net_c_vs_basis"] >= -cfg["age_max_loss_c"] and free >= 1:
        q = int(max(1, min(free, math.ceil(owned * cfg["age_reduce_frac"]), liq["depth_qty"])))
        acts.append({"type": "place", "kind": "ioc_sell_no", "ticker": ticker, "price_c": round(100 * bids[0][0]), "qty": q, "why": f"aging {hold:.0f}s: reduce at depth (net {liq['full_net_c_vs_basis']:+.1f}¢ vs basis)", "prio": 2})
        info["next"] = f"aging reduce {q}"; return {"actions": acts, "info": info}
    # 4. maker offer at the lowest tick that earns the target; keep a resting offer (queue) unless it is below p_min or far above the target
    if cap["maker_exits"]:
        mo = maker_offer_price(basis, tgt, max(1.0, owned), best_bid_c, best_ask_c); info["offer"] = mo       # an empty NO-bid side is fine: post at the lowest tick that earns the target
        if not mo["marketable"]:
            keep = [o for o in resting_offers if mo["post_c"] <= o["price_c"] <= mo["post_c"] + cfg["requote_c"]]
            for o in resting_offers:
                if o not in keep: acts.append({"type": "cancel", "order_id": o["order_id"], "ticker": ticker, "why": f"offer {o['price_c']}¢ outside [{mo['post_c']}, +{cfg['requote_c']}]¢", "prio": 3})
            if free >= 1 and not [o for o in resting_offers if o not in keep]:
                acts.append({"type": "place", "kind": "maker_sell_no", "ticker": ticker, "price_c": mo["post_c"], "qty": int(min(free, cfg["max_order_qty"])), "why": f"offer at lowest tick earning {tgt}¢ net (p_min {mo['p_min']}¢)", "prio": 3})
            info["next"] = f"offer {mo['post_c']}¢ (p_min {mo['p_min']}¢, ask {best_ask_c}¢)"
        else: info["next"] = "bid already pays the target: take-profit rule applies"
    else: info["next"] = "maker exits not allowed right now: " + (",".join(cap.get("reason") or []) or "disabled")
    return {"actions": acts, "info": info}
