"""Demo market-making rule NCAAB_TOTALS_MM_V1 (auto_rule_v1.json + auto_params.json). DEMO ONLY.
Pure planning logic (no I/O except the log helper): fair value, layered two-sided quotes on the NO side, inventory skew, per-game dollar budget,
and a selective taker. The runner in server.py gathers data, executes the plan through orders.py (same gates as the manual ticket) and records results.
Not believed to have an edge (see Evidence): it exists to measure maker/taker economics forward on the demo exchange."""
from __future__ import annotations
import datetime as dt, hashlib, json, math, time
from pathlib import Path

RULE_FILE = Path(__file__).with_name("auto_rule_v1.json")
PARAMS_FILE = Path(__file__).with_name("auto_params.json")
LOG_DIR = Path.home() / "MomentoArchive" / "momento-ncaab" / "auto"
PAUSE_FILE = Path.home() / ".kalshi" / "ncaab-AUTO-PAUSE"
MAKER_RATE, TAKER_RATE = 0.0175, 0.07

BOUNDS = {"min_elapsed": (0, 39, float), "max_elapsed": (1, 40, float), "game_budget_usd": (5, 2000, float), "max_strikes_per_game": (1, 8, int),
          "strike_band_lo_c": (1, 99, int), "strike_band_hi_c": (1, 99, int), "min_spread_c": (1, 20, int), "model_weight": (0, 1, float), "max_tilt_c": (0, 20, float),
          "max_model_gap": (0, 1, float), "quote_edge_c": (0, 20, float), "layers": (1, 6, int), "layer_step_c": (1, 10, int), "layer_decay": (0.1, 1, float),
          "inv_skew_c_per_10": (0, 5, float), "requote_c": (1, 10, int), "order_expiry_s": (20, 300, int), "take_enabled": (0, 1, int), "take_edge_c": (0, 30, float),
          "take_disl_c": (0, 30, float), "take_clip": (1, 200, int), "max_takes_per_pass": (0, 5, int), "offer_enabled": (0, 1, int), "max_order_qty": (1, 300, int),
          "max_orders_per_min": (5, 300, int), "daily_order_cap": (10, 10000, int), "loop_s": (2, 60, int),
          "exit_controller": (0, 1, int), "tp_target_c": (0, 20, float), "allow_new_bids": (0, 1, int), "allow_maker_exits": (0, 1, int), "allow_reduce_only_taker_exits": (0, 1, int),
          "age_reduce_s": (0, 3600, int), "age_max_loss_c": (0, 20, float), "age_reduce_frac": (0.1, 1, float), "flatten_elapsed": (30, 40, float), "bid_improve": (0, 1, int), "adverse_cancel_c": (0, 10, float)}
PARAM_DOC = {"bid_improve": "1 = a new bid may improve the best bid by 1¢ (V1); 0 = join: never above the best bid, capped at fair − quote_edge_c", "adverse_cancel_c": "cancel a resting bid when its fair value falls this many ¢ below the fair value at placement (0 = off)", "min_elapsed": "earliest game minute (of 40) it may quote", "max_elapsed": "latest game minute it may place NEW bids (offers/exits continue)",
             "game_budget_usd": "maximum dollars at risk per game: inventory cost + resting bid notional", "max_strikes_per_game": "how many strikes it quotes per game",
             "strike_band_lo_c": "lowest mid price (¢) of a strike it quotes", "strike_band_hi_c": "highest mid price (¢) of a strike it quotes", "min_spread_c": "narrowest bid–ask spread (¢) worth quoting",
             "model_weight": "share of the model-vs-market difference added to fair value (0 = pure market, 1 = pure model)", "max_tilt_c": "cap on the model's shift of fair value (¢)",
             "max_model_gap": "if house and historical under-probabilities differ by more than this, the model tilt is ignored", "quote_edge_c": "required edge (¢) between fair value and our quote",
             "layers": "resting bid levels per strike (and offer levels per strike with inventory)", "layer_step_c": "¢ between layers", "layer_decay": "each deeper layer gets this fraction of the previous layer's size",
             "inv_skew_c_per_10": "¢ both quotes shift down per 10 contracts of NO inventory (sell faster, buy slower)", "requote_c": "leave a resting quote alone if it is within this many ¢ of the desired price",
             "order_expiry_s": "exchange-side expiry of resting orders (seconds)", "take_enabled": "1 allows selective taker orders (IOC)", "take_edge_c": "taker only if fair value beats the all-in price by this many ¢",
             "take_disl_c": "taker buy also requires the ask to be this many ¢ below the neighbor-implied value (a local dislocation, not just a model view)", "take_clip": "max contracts per taker order",
             "max_takes_per_pass": "taker orders per evaluation pass", "offer_enabled": "1 allows maker sells of held NO inventory", "max_order_qty": "max contracts in any single order",
             "max_orders_per_min": "order placements per minute (bot rate limit)", "daily_order_cap": "orders per UTC day", "loop_s": "seconds between evaluation passes",
             "exit_controller": "1 = lifecycle exit controller on bot-OWNED lots (new); 0 = legacy V1 behaviour (account positions, fair+edge offers) for rollback/paired replay",
             "tp_target_c": "net cents per contract (after entry and exit fees) that a take-profit or the resting offer must earn", "allow_new_bids": "1 allows new entry bids",
             "allow_maker_exits": "1 allows resting offers on owned inventory", "allow_reduce_only_taker_exits": "1 allows reduce-only taker sales (take-profit, aging, pre-close)",
             "age_reduce_s": "after this many seconds holding, reduce at executable depth if the net loss per contract is within age_max_loss_c (0 = off)",
             "age_max_loss_c": "largest net loss (cents/contract) the aging rule will realize", "age_reduce_frac": "fraction of the remaining lot the aging rule sells per pass",
             "flatten_elapsed": "game minute at or after which owned inventory is unwound at executable bids (any price)"}

def load_rule() -> dict:
    raw = RULE_FILE.read_bytes(); r = json.loads(raw); r["sha256"] = hashlib.sha256(raw).hexdigest(); return r

def log(name: str, rec: dict):
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / f"{name}-{dt.datetime.now(dt.UTC):%Y-%m-%d}.jsonl", "a") as f: f.write(json.dumps({"ts": round(time.time(), 3), **rec}, default=str) + "\n")
    except Exception: pass

def validate_params(p: dict) -> dict:
    out = {}
    for k, (lo, hi, typ) in BOUNDS.items():
        if k not in p: raise ValueError(f"missing parameter {k}")
        v = p[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)): raise ValueError(f"{k} must be a number")
        v = typ(v)
        if not lo <= v <= hi: raise ValueError(f"{k} must be between {lo} and {hi}")
        out[k] = v
    if out["min_elapsed"] >= out["max_elapsed"]: raise ValueError("min_elapsed must be below max_elapsed")
    if out["strike_band_lo_c"] >= out["strike_band_hi_c"]: raise ValueError("strike_band_lo_c must be below strike_band_hi_c")
    return out
def params_hash(p: dict) -> str: return hashlib.sha256(json.dumps(p, sort_keys=True).encode()).hexdigest()[:12]
def load_params() -> dict:
    p = validate_params(json.loads(PARAMS_FILE.read_text())); return {"params": p, "hash": params_hash(p)}
def save_params(new: dict, by: str = "dashboard") -> dict:
    p = validate_params(new); old = load_params()["params"] if PARAMS_FILE.exists() else None
    PARAMS_FILE.write_text(json.dumps(p, indent=2)); h = params_hash(p); log("params", {"hash": h, "params": p, "previous": old, "by": by}); return {"params": p, "hash": h}

def fee_c(price_c: float, maker: bool) -> float:
    p = price_c / 100; return 100 * math.ceil((MAKER_RATE if maker else TAKER_RATE) * p * (1 - p) * 100 - 1e-9) / 100

# ------------------------------------------------------------------------------------------------ fair value
def fair_value(row: dict, cfg: dict) -> dict:
    """Fair NO value in cents. Anchor = neighbor-implied (monotone fit to the OTHER strikes) else the mid; the model adds a SHRUNK tilt:
    tilt = clip(model_weight * (model_mean - anchor), +-max_tilt), ignored when house and historical disagree. (Models alone did not beat the market.)"""
    bid, ask = row["bid_c"], row["ask_c"]; mid = (bid + ask) / 2
    anchor = 100 * row["p_nbr"] if row.get("p_nbr") is not None else mid
    tilt = 0.0; h, b = row.get("p_house"), row.get("p_hist")
    if h is not None and b is not None and abs(h - b) <= cfg["max_model_gap"]:
        tilt = max(-cfg["max_tilt_c"], min(cfg["max_tilt_c"], cfg["model_weight"] * (100 * (h + b) / 2 - anchor)))
    return {"fair_c": anchor + tilt, "anchor_c": anchor, "tilt_c": tilt, "mid_c": mid}

def layer_sizes(budget_usd: float, price_c: int, cfg: dict) -> list[int]:
    """Quantities for each layer (deeper layers smaller by layer_decay), total cost <= budget_usd."""
    ws = [cfg["layer_decay"] ** i for i in range(cfg["layers"])]; tot = sum(ws); out = []
    for i, w in enumerate(ws):
        price = max(1, price_c - i * cfg["layer_step_c"]); per = 100 * budget_usd * w / tot / (price + fee_c(price, True))
        out.append(min(cfg["max_order_qty"], int(per)))
    return out

# ------------------------------------------------------------------------------------------------ the plan
def plan(g: dict, rows: list[dict], inv: dict, resting: list[dict], cfg: dict, now: float | None = None, exits_external: bool = False) -> dict:
    """g: {gid, elapsed, period}. rows: per strike {ticker, strike, bid_c, ask_c, bid_sz, ask_sz, p_house, p_hist, p_nbr, crossed}.
    inv: {ticker: {"no_held", "cost_usd"}}. resting: [{order_id, ticker, kind: 'bid'|'offer', price_c, remaining}] (ours only; NO terms).
    Returns {"actions": [...], "notes": {...}}. Action types: cancel | place(kind in maker_buy_no, maker_sell_no, ioc_buy_no, ioc_sell_no)."""
    notes = {"quotes": [], "skipped": []}; actions = []
    live = g.get("period", 1) <= 2 and g.get("elapsed") is not None and cfg["min_elapsed"] <= g["elapsed"]
    new_bids_ok = live and g["elapsed"] <= cfg["max_elapsed"]
    inv_cost = sum(v.get("cost_usd", 0.0) for v in inv.values())
    if not live:                                                         # outside the window: pull everything we have resting except exits
        for o in resting:
            if o["kind"] == "bid": actions.append({"type": "cancel", "order_id": o["order_id"], "why": "outside game-minute window"})
        return {"actions": actions, "notes": {"state": "outside window"}}
    elig = []
    for r in rows:
        if r.get("crossed") or r.get("bid_c") is None or r.get("ask_c") is None or r["ask_c"] <= r["bid_c"]: continue
        spr = r["ask_c"] - r["bid_c"]; mid = (r["bid_c"] + r["ask_c"]) / 2
        if spr < cfg["min_spread_c"] or not (cfg["strike_band_lo_c"] <= mid <= cfg["strike_band_hi_c"]): continue
        elig.append((spr, -abs(mid - 50), r))
    held_tickers = {t for t, v in inv.items() if v.get("no_held", 0) > 0}
    elig.sort(key=lambda x: (x[0], x[1]), reverse=True)
    chosen = [r for _s, _m, r in elig[:cfg["max_strikes_per_game"]]]
    for r in rows:                                                       # always manage strikes where we hold inventory
        if r["ticker"] in held_tickers and r not in chosen and r.get("bid_c") is not None and r.get("ask_c") is not None: chosen.append(r)
    budget_left = max(0.0, cfg["game_budget_usd"] - inv_cost)
    n_bid_strikes = max(1, len([r for r in chosen if r["ticker"] not in held_tickers or True]))
    desired = []                                                         # (ticker, kind, price_c, qty)
    for r in chosen:
        f = fair_value(r, cfg); held = inv.get(r["ticker"], {}).get("no_held", 0.0); skew = cfg["inv_skew_c_per_10"] * held / 10
        q = {"strike": r["strike"], "ticker": r["ticker"], "bid_c": r["bid_c"], "ask_c": r["ask_c"], **f, "held": held, "skew_c": skew}
        if new_bids_ok and r in [x for x in chosen]:
            b1 = min(math.floor(f["fair_c"] - cfg["quote_edge_c"] - skew), r["bid_c"] + (1 if cfg["bid_improve"] else 0), r["ask_c"] - 1)
            strike_budget = budget_left / n_bid_strikes
            if b1 >= 1 and strike_budget > 0:
                qs = layer_sizes(strike_budget, b1, cfg)
                for i, qty in enumerate(qs):
                    p = b1 - i * cfg["layer_step_c"]
                    if qty >= 1 and p >= 1: desired.append((r["ticker"], "bid", p, qty))
                q["bid1"] = b1
            else: notes["skipped"].append({"ticker": r["ticker"], "why": "no bid room (fair − edge below 1¢ or no budget)"})
        if cfg["offer_enabled"] and held >= 1 and not exits_external:
            s1 = max(math.ceil(f["fair_c"] + cfg["quote_edge_c"] - skew), r["ask_c"] - 1, r["bid_c"] + 1); s1 = min(99, s1); left = int(held)
            ws = [cfg["layer_decay"] ** i for i in range(cfg["layers"])]; tot = sum(ws)
            for i, w in enumerate(ws):
                qty = min(left, max(1, int(round(held * w / tot))), cfg["max_order_qty"]); p = min(99, s1 + i * cfg["layer_step_c"])
                if qty >= 1 and left >= 1: desired.append((r["ticker"], "offer", p, qty)); left -= qty
            q["offer1"] = s1
        notes["quotes"].append(q)
    # ---- reconcile resting orders with the desired layers (hysteresis: keep a quote within requote_c that is not over-aggressive)
    pool = list(desired)
    fair_now = {q_["ticker"]: q_["fair_c"] for q_ in notes["quotes"]}
    for o in resting:
        if o["kind"] == "bid" and cfg["adverse_cancel_c"] > 0 and o.get("fair0") is not None and o["ticker"] in fair_now and fair_now[o["ticker"]] <= o["fair0"] - cfg["adverse_cancel_c"] + 1e-9:
            actions.append({"type": "cancel", "order_id": o["order_id"], "ticker": o["ticker"], "why": f"adverse: fair {o['fair0']:.1f} -> {fair_now[o['ticker']]:.1f}"}); continue
        if exits_external and o["kind"] == "offer": continue                  # offers belong to the exit controller
        match = None
        for d in pool:
            if d[0] == o["ticker"] and d[1] == o["kind"]:
                ok = (d[2] - cfg["requote_c"] <= o["price_c"] <= d[2]) if o["kind"] == "bid" else (d[2] <= o["price_c"] <= d[2] + cfg["requote_c"])
                if ok: match = d; break
        if match: pool.remove(match)
        else: actions.append({"type": "cancel", "order_id": o["order_id"], "ticker": o["ticker"], "why": f"{o['kind']} {o['price_c']}¢ no longer wanted"})
    for t, kind, p, qty in pool: actions.append({"type": "place", "kind": "maker_buy_no" if kind == "bid" else "maker_sell_no", "ticker": t, "price_c": p, "qty": qty, "why": f"layer {kind}", "fair0": fair_now.get(t)})
    # ---- selective taker: only genuine dislocations (ask well below neighbor-implied AND below fair after taker fee), never above budget
    takes = 0
    if cfg["take_enabled"] and cfg["max_takes_per_pass"] > 0:
        cands = []
        for r in rows:
            if r.get("crossed") or r.get("bid_c") is None or r.get("ask_c") is None: continue
            f = fair_value(r, cfg); held = inv.get(r["ticker"], {}).get("no_held", 0.0)
            if new_bids_ok and r.get("p_nbr") is not None and r.get("ask_sz"):
                cost = r["ask_c"] + fee_c(r["ask_c"], False); edge = f["fair_c"] - cost; disl = 100 * r["p_nbr"] - r["ask_c"]
                if edge >= cfg["take_edge_c"] and disl >= cfg["take_disl_c"]:
                    qty = int(min(cfg["take_clip"], r["ask_sz"], cfg["max_order_qty"], 100 * budget_left / cost if cost else 0))
                    if qty >= 1: cands.append((edge, {"type": "place", "kind": "ioc_buy_no", "ticker": r["ticker"], "price_c": r["ask_c"], "qty": qty, "why": f"take: edge {edge:.1f}¢, dislocation {disl:.1f}¢"}))
            if held >= 1 and r.get("bid_sz") and not exits_external:
                rich = r["bid_c"] - fee_c(r["bid_c"], False) - f["fair_c"]
                if rich >= cfg["take_edge_c"]:
                    qty = int(min(held, cfg["take_clip"], r["bid_sz"], cfg["max_order_qty"]))
                    if qty >= 1: cands.append((rich, {"type": "place", "kind": "ioc_sell_no", "ticker": r["ticker"], "price_c": r["bid_c"], "qty": qty, "why": f"take profit: bid {rich:.1f}¢ above fair after fee"}))
        for _e, a in sorted(cands, key=lambda x: -x[0])[:cfg["max_takes_per_pass"]]: actions.append(a); takes += 1
    notes.update(state="quoting", inv_cost_usd=inv_cost, budget_left_usd=budget_left, takes=takes, n_desired=len(desired))
    return {"actions": actions, "notes": notes}

def fills_summary(fills: list[dict], order_ids: set[str]) -> dict:
    qty = cost = fees = 0.0
    for f in fills:
        if f.get("order_id") not in order_ids: continue
        n = float(f.get("count_fp") or f.get("count") or 0)
        if f.get("no_price_dollars") is not None: p = float(f["no_price_dollars"])
        elif f.get("yes_price_dollars") is not None: p = 1 - float(f["yes_price_dollars"])
        else: continue
        qty += n; cost += n * p; fees += float(f.get("fee_cost") or f.get("fees_dollars") or 0)
    return {"qty": qty, "cost": cost, "fees": fees}

def ticker_outcome(fills: list[dict], order_ids: set[str], result: str) -> dict:
    """Net dollars on one settled market from OUR fills only. Kalshi fill schema: book_side 'ask' = we sold YES (= bought NO), 'bid' = we bought YES (= sold NO).
    YES-book cash: sold YES +n*y, bought YES -n*y; net_yes changes -n / +n; settlement pays net_yes*1{result yes}; fees from the fill. (Verified on demo fills.)"""
    cash = fees = net_yes = vol = 0.0
    for f in fills:
        if f.get("order_id") not in order_ids: continue
        n = float(f.get("count_fp") or f.get("count") or 0)
        y = float(f["yes_price_dollars"]) if f.get("yes_price_dollars") is not None else (1 - float(f["no_price_dollars"]) if f.get("no_price_dollars") is not None else None)
        bs = str(f.get("book_side") or "").lower()
        if y is None or bs not in ("ask", "bid"): continue
        vol += n; fees += float(f.get("fee_cost") or f.get("fees_dollars") or 0)
        if bs == "ask": cash += n * y; net_yes -= n
        else: cash -= n * y; net_yes += n
    payout = net_yes if result == "yes" else 0.0
    return {"contracts": vol, "cash": cash, "fees": fees, "net_yes": net_yes, "payout": payout, "net_usd": cash + payout - fees}

def pnl(summary: dict, result: str) -> float | None:
    if result not in ("yes", "no") or summary["qty"] <= 0: return None
    return (summary["qty"] if result == "no" else 0.0) - summary["cost"] - summary["fees"]
