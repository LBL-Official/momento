"""O/U edge calcs for the live desk: cents per contract of buying NO (= UNDER) at the all-in taker cost, per strike.
- market edge (every league, every scope): neighbor-implied UNDER probability (monotone fit through the OTHER strikes) - all-in cost at the top of the book.
- house / historical edge (NCAAB full game): read from the quant engine's /api/ladder (house v0 and the kernel-weighted historical comparable, depth-walked cost).
An edge is a model statement, not a fill: top-ranked displayed edges overstate (see the engine's evidence panel)."""
from __future__ import annotations
import calc

def market_rows(rungs: list[dict], qty: int, pin_fit: dict | None = None) -> dict:
    out = {}
    for r in rungs:
        t = r["ticker"]; na = (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
        nf = calc.neighbor_fair(rungs, t) if na is not None else {"p": None}
        row = {"p_nbr": nf.get("p"), "cost_c": None, "edge_nbr_c": None, "p_pin": None, "edge_pin_c": None, "pin_bid_c": None}
        if pin_fit and r.get("strike") is not None and abs(r["strike"] * 2 - round(r["strike"] * 2)) < 1e-9 and abs(r["strike"] - round(r["strike"])) > 1e-9:
            import pin as _pin; row["p_pin"] = _pin.p_under(pin_fit, r["strike"]); row["pin_bid_c"] = _pin.max_maker_bid_c(row["p_pin"], qty)
        if na is not None and 0 < na < 1 and qty > 0:
            row["cost_c"] = 100 * na + 100 * calc.fee(qty, na) / qty                          # top-of-book taker, fee per contract (cent-ceiled per fill)
            if nf.get("p") is not None: row["edge_nbr_c"] = 100 * nf["p"] - row["cost_c"]
            if row["p_pin"] is not None: row["edge_pin_c"] = 100 * row["p_pin"] - row["cost_c"]
        out[t] = row
    return out

def _diag(x) -> str | None:
    if not x: return None
    if isinstance(x, str): return x
    parts = [str(x.get("main") or "")]
    if x.get("strike") is not None: parts.append(f"O/U {x['strike']}" + (f" {x['cents']:+.1f}¢" if x.get("cents") is not None else ""))
    return ": ".join(p for p in parts if p) or None

async def engine_rows(http, base: str, gid: str, qty: int) -> dict | None:
    try:
        r = await http.get(f"{base}/api/ladder/{gid}", params={"qty": qty}, timeout=4.0)
        if r.status_code != 200: return None
        d = r.json()
    except Exception: return None
    if not d.get("ok"): return {"unavailable": d.get("house_unavailable") or d.get("reason") or "engine has no ladder for this game", "rows": {}}
    best = d.get("best_hold"); rows = {}
    for x in d.get("rows", []):
        rows[x["ticker"]] = {"p_house": x.get("p_house"), "p_hist": x.get("p_hist"), "p_nbr": x.get("p_market_excl"), "cost_c": x.get("cost_c"), "edge_c": x.get("edge_c"),
                             "edge_hist_c": x.get("edge_hist_c"), "be_p": x.get("breakeven_p"), "need_p": x.get("need_p_125"), "depth_ok": x.get("depth_ok"), "best": x.get("strike") == best,
                             "gap": x.get("biggest_raw_gap")}
    return {"rows": rows, "house_source": d.get("house_source"), "diagnosis": _diag(d.get("diagnosis")), "unavailable": d.get("house_unavailable"), "target_c": d.get("target_c"), "qty": qty,
            "best_hold": best, "biggest_raw_gap": d.get("biggest_raw_gap"), "hist_n": d.get("hist_n"), "r_house": d.get("r_house_reg")}
