"""Bot-owned inventory from exchange receipts. NO lots are rebuilt deterministically from FILLS of orders this strategy owns (idempotent: duplicates are
ignored by fill_id, late fills are applied in exchange-time order, a restart rebuilds the same state). The account is shared with other bots, so
account-wide positions never establish ownership: only fills of orders carrying our namespace (client_order_id prefix) or explicitly reconciled legacy order ids count.
Kalshi fill schema (verified on demo): book_side 'ask' = we SOLD YES = BOUGHT NO; book_side 'bid' = we BOUGHT YES = SOLD NO; no_price_dollars is the NO price."""
from __future__ import annotations
import calc

NAMESPACE = "mm1-"                       # client_order_id prefix of this strategy: mm1-<params hash>-<uuid>

def owned(client_order_id: str | None, order_id: str | None, legacy: set[str]) -> bool:
    return bool(client_order_id and str(client_order_id).startswith(NAMESPACE)) or (order_id in legacy)

def parse_fill(f: dict) -> dict | None:
    """-> {fill_id, order_id, ticker, delta (contracts of NO: + bought, - sold), no_price_c, fee_reported, taker, ts} or None when unusable."""
    try:
        n = float(f.get("count_fp") or f.get("count") or 0)
        if n <= 0: return None
        if f.get("no_price_dollars") is not None: no = float(f["no_price_dollars"])
        elif f.get("yes_price_dollars") is not None: no = 1 - float(f["yes_price_dollars"])
        else: return None
        bs = str(f.get("book_side") or "").lower()
        if bs not in ("ask", "bid"): return None
        return {"fill_id": f.get("fill_id") or f.get("trade_id"), "order_id": f.get("order_id"), "ticker": f.get("ticker") or f.get("market_ticker"), "delta": n if bs == "ask" else -n,
                "no_price_c": 100 * no, "fee_reported": float(f.get("fee_cost") or 0), "taker": bool(f.get("is_taker")), "ts": float(f.get("ts") or 0)}
    except (TypeError, ValueError):
        return None

def rebuild(fills: list[dict], owned_ids: set[str], meta: dict | None = None) -> dict:
    """{ticker: {"lots": [lot...], "owned_qty", "cost_usd", "closed": [...], "sold_qty", "realized_usd", "fills": n}}. FIFO. meta: {order_id: {signal, strategy, hash}}."""
    meta = meta or {}; seen = set(); rows = []
    for f in fills:
        p = parse_fill(f)
        if not p or p["order_id"] not in owned_ids or not p["fill_id"] or p["fill_id"] in seen: continue
        seen.add(p["fill_id"]); rows.append(p)
    rows.sort(key=lambda r: (r["ts"], r["fill_id"]))                         # exchange-time order; late messages land where they belong
    out: dict = {}
    for r in rows:
        b = out.setdefault(r["ticker"], {"lots": [], "closed": [], "sold_qty": 0.0, "realized_usd": 0.0, "fills": 0}); b["fills"] += 1
        fee_model = calc.fee(r["delta"] if r["delta"] > 0 else -r["delta"], r["no_price_c"] / 100, maker=not r["taker"])
        if r["delta"] > 0:
            m = meta.get(r["order_id"], {})
            b["lots"].append({"lot_id": r["fill_id"], "order_id": r["order_id"], "qty0": r["delta"], "remaining": r["delta"], "price_c": r["no_price_c"], "fee_usd": fee_model, "fee_reported": r["fee_reported"],
                              "fee_per_c": 100 * fee_model / r["delta"], "ts_exchange": r["ts"], "taker": r["taker"], "strategy": m.get("hash"), "signal": m.get("signal")})
        else:
            left = -r["delta"]; sell_fee_per_c = 100 * fee_model / left
            for lot in b["lots"]:
                if left <= 1e-9: break
                if lot["remaining"] <= 1e-9: continue
                q = min(left, lot["remaining"]); lot["remaining"] -= q; left -= q
                pnl = q * (r["no_price_c"] - lot["price_c"] - lot["fee_per_c"] - sell_fee_per_c) / 100
                b["closed"].append({"lot_id": lot["lot_id"], "qty": q, "buy_c": lot["price_c"], "sell_c": r["no_price_c"], "net_usd": pnl, "ts": r["ts"]}); b["sold_qty"] += q; b["realized_usd"] += pnl
            if left > 1e-9: b["unattributed_sell_qty"] = b.get("unattributed_sell_qty", 0.0) + left      # sold more than owned lots: flag, never silently net against others' inventory
    for t, b in out.items():
        open_lots = [l for l in b["lots"] if l["remaining"] > 1e-9]
        b["owned_qty"] = sum(l["remaining"] for l in open_lots); b["cost_usd"] = sum(l["remaining"] * (l["price_c"] + l["fee_per_c"]) / 100 for l in open_lots)
        b["basis_c"] = (100 * b["cost_usd"] / b["owned_qty"]) if b["owned_qty"] else None
        b["first_ts"] = min((l["ts_exchange"] for l in open_lots), default=None)
    return out
