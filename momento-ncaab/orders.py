"""Order entry for MOMENTO NCAAB: post-only MAKER bids on the NO side of KXNCAAMBTOTAL markets, plus cancel. Nothing else.

Safety model (all enforced HERE, server-side; the UI only mirrors it):
  * Off unless MOMENTO_NCAAB_ORDERS=1. Sends real orders only when ALSO MOMENTO_NCAAB_LIVE=1 AND an unexpired owner-written arming
    file exists (~/.kalshi/ncaab-armed.json). Otherwise it runs DRY: the exact order body is built and logged, nothing is sent.
  * ~/.kalshi/ncaab-DISARM refuses every new order instantly (cancels stay allowed: they only reduce risk).
  * Two steps: stage (all gates, preview, 10 s ticket) then confirm (all gates again on fresh data).
  * Maker only: post_only, GTC with an exchange-side expiry, never IOC, never reduce-only, no taker path exists in this module.
  * Reuses deploy/kalshi_common.py (signed client, `man-` client ids so the portfolio attributes the order to MANUAL).
Claude never creates the arming or DISARM files; they are the owner's."""
from __future__ import annotations
import datetime as dt, json, math, os, secrets, sys, threading, time, uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import calc

HOME = Path.home()
ARMED_FILE = HOME / ".kalshi" / "ncaab-armed.json"
DISARM_FILE = HOME / ".kalshi" / "ncaab-DISARM"
AUDIT_DIR = HOME / "MomentoArchive" / "momento-ncaab" / "orders"
TOKEN = secrets.token_urlsafe(24)
NAMESPACE = "mm1-"          # this strategy's client_order_id prefix (see lots.py): mm1-<params hash>-<random>  (dots are rejected by the exchange)
ALLOWED_HOSTS = {"127.0.0.1:3751", "localhost:3751"}      # other league apps add their own host:port at import
SERIES = ("KXNCAAMBTOTAL-", "KXNCAAMB1HTOTAL-", "KXNBATOTAL-", "KXNBA1HTOTAL-")    # totals ladders this module may touch (full game and first half)
STAGE_TTL_S, EXPIRY_S = 10.0, 120
LIMITS = {"ladder_age_s": 5.0, "book_age_s": 3.0, "espn_poll_age_s": 10.0, "score_age_s": 25.0}
DEFAULT_CAPS = {"max_contracts": 5, "max_notional_usd": 5.0}        # used in DRY when no arming file exists

DEMO_HOST = "demo-api.kalshi.co"; PROD_HOST = "api.elections.kalshi.com"
DEMO_ID_FILE, DEMO_PEM_FILE = HOME / ".kalshi" / "demo-nhl.id", HOME / ".kalshi" / "demo-nhl.pem"      # the demo account's dedicated key pair (demo only)
def enabled() -> bool: return os.environ.get("MOMENTO_NCAAB_ORDERS") == "1"
def demo() -> bool: return enabled() and os.environ.get("MOMENTO_NCAAB_TARGET") == "demo"           # real orders, DEMO exchange (fake money); production unreachable
def api_base() -> str: return f"https://{DEMO_HOST if demo() else PROD_HOST}/trade-api/v2"
def live_requested() -> bool: return enabled() and os.environ.get("MOMENTO_NCAAB_LIVE") == "1"
def account_read() -> bool: return enabled() and (live_requested() or demo() or os.environ.get("MOMENTO_NCAAB_ACCOUNT") == "1")
def sends_for_real() -> bool: return live_requested() or demo()

def arming(now: float | None = None) -> dict:
    """{mode: OFF|DRY|LIVE|DISARMED, armed, caps, reasons}. LIVE requires env + a valid, unexpired owner-written file."""
    now = time.time() if now is None else now
    out = {"mode": "OFF", "armed": False, "caps": dict(DEFAULT_CAPS), "reasons": [], "expires_utc": None}
    if not enabled(): out["reasons"].append("orders disabled (MOMENTO_NCAAB_ORDERS is not 1)"); return out
    if DISARM_FILE.exists(): out.update(mode="DISARMED"); out["reasons"].append("DISARM file present"); return out
    if demo():     # demo exchange, fake money: no arming file, modest caps (override with MOMENTO_NCAAB_DEMO_MAX / _DEMO_NOTIONAL)
        out.update(mode="DEMO", armed=True, caps={"max_contracts": int(os.environ.get("MOMENTO_NCAAB_DEMO_MAX", 25)), "max_notional_usd": float(os.environ.get("MOMENTO_NCAAB_DEMO_NOTIONAL", 25))}); return out
    cfg = None
    try:
        cfg = json.loads(ARMED_FILE.read_text()) if ARMED_FILE.exists() else None
    except Exception:
        out["reasons"].append("arming file unreadable")
    if cfg:
        try:
            out["caps"] = {"max_contracts": int(cfg["max_contracts"]), "max_notional_usd": float(cfg["max_notional_usd"])}
            exp = dt.datetime.fromisoformat(str(cfg["expires_utc"]).replace("Z", "+00:00")).timestamp(); out["expires_utc"] = cfg["expires_utc"]
            if exp <= now: out["reasons"].append("arming file expired")
            elif out["caps"]["max_contracts"] < 1 or out["caps"]["max_notional_usd"] <= 0: out["reasons"].append("arming caps invalid")
            else: out["armed"] = True
        except Exception:
            out["reasons"].append("arming file malformed (needs max_contracts, max_notional_usd, expires_utc)")
    if live_requested():
        out["mode"] = "LIVE"
        if not out["armed"]: out["reasons"].append("LIVE requested but not armed")
    else:
        out["mode"] = "DRY"; out["armed"] = False if not cfg else out["armed"]
    return out

def gates(c: dict) -> list[str]:
    """Pure gate check. c: now, arming, qty, price_c, identity_ok, identity_reason, tick, best_no_ask_c, ladder_age_s, book_age_s, espn_poll_age_s,
    state, score_age_s, timeout. Returns the list of failing-gate reasons (empty = OK). Called at stage AND at confirm."""
    r, a = [], c["arming"]
    if a["mode"] == "OFF": return a["reasons"] or ["orders disabled"]
    if a["mode"] == "DISARMED": return ["DISARM file present: all new orders refused"]
    if a["mode"] == "LIVE" and not a["armed"]: r += a["reasons"] or ["not armed"]
    q, p = c.get("qty"), c.get("price_c")
    if not isinstance(q, int) or q < 1: r.append("quantity must be a whole number ≥ 1")
    elif q > a["caps"]["max_contracts"]: r.append(f"quantity {q} exceeds the cap of {a['caps']['max_contracts']} contracts")
    if not isinstance(p, int) or not 1 <= p <= 99: r.append("price must be a whole number of cents, 1–99")
    elif c.get("kind", "maker_buy_no") in ("maker_buy_no", "ioc_buy_no") and isinstance(q, int) and q >= 1 and q * p / 100 > a["caps"]["max_notional_usd"] + 1e-9: r.append(f"notional ${q*p/100:.2f} exceeds the cap of ${a['caps']['max_notional_usd']:.2f}")
    if not c.get("identity_ok"): r.append("identity check failed: " + str(c.get("identity_reason")))
    if c.get("tick") is None or abs(float(c["tick"]) - 0.01) > 1e-9: r.append(f"market tick is {c.get('tick')}, only 0.01 supported")
    ba, bb, kind = c.get("best_no_ask_c"), c.get("best_no_bid_c"), c.get("kind", "maker_buy_no")
    if kind != "maker_buy_no" and a["mode"] != "DEMO": r.append(f"{kind} is only allowed on the demo target")
    if kind == "maker_buy_no":
        if ba is None:
            if a["mode"] != "DEMO": r.append("no NO ask in the book: cannot verify the bid will not cross")     # an empty demo book has nothing to cross
        elif isinstance(p, int) and p >= ba - 1e-9: r.append(f"bid {p}¢ would cross the NO ask {ba:.0f}¢ (post-only refuses taker fills)")
    elif kind == "maker_sell_no":
        if bb is not None and isinstance(p, int) and p <= bb + 1e-9: r.append(f"offer {p}¢ would cross the NO bid {bb:.0f}¢ (post-only)")
    elif kind == "ioc_buy_no":
        if ba is None or p != ba: r.append(f"taker buy must equal the current NO ask ({ba}¢), got {p}¢")
        if (c.get("book_age_s") or 99) > 1.5: r.append("book too old for a taker order (>1.5 s)")
    elif kind == "ioc_sell_no":
        if bb is None or p != bb: r.append(f"taker sell must equal the current NO bid ({bb}¢), got {p}¢")
        if (c.get("book_age_s") or 99) > 1.5: r.append("book too old for a taker order (>1.5 s)")
    else: r.append(f"unknown order kind {kind}")
    is_exit = kind in ("maker_sell_no", "ioc_sell_no")
    for k, lim, lab in (("ladder_age_s", LIMITS["ladder_age_s"], "Kalshi ladder"), ("book_age_s", LIMITS["book_age_s"], "order book"), ("espn_poll_age_s", LIMITS["espn_poll_age_s"], "ESPN poll")):
        if is_exit and k != "book_age_s": continue
        v = c.get(k)
        if v is None or v > lim: r.append(f"{lab} data is {'missing' if v is None else f'{v:.1f}s old'} (limit {lim:g}s)")
    st = c.get("state")
    if st == "post": r.append("game is final")
    elif st == "in" and not is_exit:
        sa = c.get("score_age_s")
        if sa is None: r.append("score/clock source age unknown")
        elif sa > LIMITS["score_age_s"] and not c.get("timeout"): r.append(f"score/clock is {sa:.0f}s old (limit {LIMITS['score_age_s']:g}s outside a timeout)")
    return r

def preview(price_c: int, qty: int) -> dict:
    fee = calc.fee(qty, price_c / 100, maker=True); cost = price_c * qty / 100 + fee
    return {"side": "NO", "price_c": price_c, "qty": qty, "maker_fee": fee, "all_in_c": 100 * cost / qty, "cost_if_filled": cost,
            "win_net": qty - cost, "lose_net": -cost, "note": "post-only maker bid: rests until a seller hits it; may not fill; expires on the exchange in %d s" % EXPIRY_S}

def order_body(ticker: str, price_c: int, qty: int, expires: int) -> dict:
    """The Create-V2 body kalshi_common.send_limit builds for this order (parity asserted in tests). Buying NO at p = ASK on the YES book at 100-p."""
    return {"ticker": ticker, "client_order_id": f"man-{uuid.uuid4()}", "side": "ask", "count": f"{qty:.2f}", "price": f"0.{100 - price_c:02d}00",
            "time_in_force": "good_till_canceled", "self_trade_prevention_type": "taker_at_cross", "post_only": True, "reduce_only": False, "expiration_time": int(expires)}

KINDS = {"maker_buy_no": ("ask", "good_till_canceled", True, False), "maker_sell_no": ("bid", "good_till_canceled", True, False),
         "ioc_buy_no": ("ask", "immediate_or_cancel", False, False), "ioc_sell_no": ("bid", "immediate_or_cancel", False, True)}      # book_side, tif, post_only, reduce_only
def order_body_kind(kind: str, ticker: str, price_c: int, qty: int, expires: int, client_id: str | None = None) -> dict:
    """Create-V2 body for the bot's order kinds. NO price p is always YES price 100-p; buying NO = ask, selling NO = bid. Taker kinds are IOC (never rest)."""
    side, tif, post, ro = KINDS[kind]
    b = {"ticker": ticker, "client_order_id": client_id or f"man-{uuid.uuid4()}", "side": side, "count": f"{qty:.2f}", "price": f"0.{100 - price_c:02d}00", "time_in_force": tif,
         "self_trade_prevention_type": "taker_at_cross", "post_only": post, "reduce_only": ro}
    if tif == "good_till_canceled": b["expiration_time"] = int(expires)
    return b

def send_order(kind: str, ticker: str, price_c: int, qty: int, a: dict, expiry_s: int | None = None, params_hash: str | None = None) -> dict:
    """The bot's only sender. DEMO real, otherwise DRY (body logged). Taker and sell kinds refuse anything but the DEMO target."""
    if kind not in KINDS: raise ValueError("unknown kind")
    if kind != "maker_buy_no" and a["mode"] not in ("DEMO", "DRY"): return {"ok": False, "message": f"{kind} only on the demo target"}
    expires = int(time.time()) + (expiry_s or EXPIRY_S)
    if a["mode"] not in ("LIVE", "DEMO"):
        body = order_body_kind(kind, ticker, price_c, qty, expires); audit("dry_send", kind=kind, body=body); return {"ok": True, "dry": True, "body": body}
    k = client(); assert _kc().HOST == DEMO_HOST or a["mode"] != "DEMO"
    cid = f"{NAMESPACE}{params_hash or 'x'}-{uuid.uuid4().hex[:20]}"; body = order_body_kind(kind, ticker, price_c, qty, expires, cid); t0 = time.perf_counter()
    st, d = k.call("POST", "/trade-api/v2/portfolio/events/orders", body); ms = (time.perf_counter() - t0) * 1000; o = d.get("order", d) if isinstance(d, dict) else {}
    ok = st in (200, 201); oid = o.get("order_id") if ok else None
    filled = o.get("fill_count_fp", o.get("fill_count")); rem = o.get("remaining_count_fp", o.get("remaining_count"))
    audit("live_send", kind=kind, ticker=ticker, price_c=price_c, qty=qty, order_id=oid, client_order_id=cid, status=st, ms=round(ms), filled=filled, remaining=rem, response=None if ok else d)
    return {"ok": ok, "dry": False, "order_id": oid, "client_order_id": cid, "status": st, "filled": filled, "remaining": rem, "ms": ms, "messages": [{"ok": ok, "text": f"{kind} {qty} @ {price_c}¢ -> {st} filled {filled} resting {rem} ({ms:.0f} ms)" + ("" if ok else f" {json.dumps(d)[:160]}")}]}

def positions_by_event(event_ticker: str) -> dict:
    """{ticker: {no_held, yes_held, cost_usd}} from the account's positions on one event (signed GET)."""
    kc = _kc(); k = client(); st, d = k.call("GET", f"/trade-api/v2/portfolio/positions?event_ticker={event_ticker}&limit=100")
    if st != 200: raise RuntimeError(f"positions read refused ({st})")
    out = {}
    for r in d.get("market_positions", []):
        pos = float(kc.qty(r.get("position_fp") or r.get("position") or 0)); exp = float(kc.qty(r.get("market_exposure_dollars") or 0))
        out[r.get("ticker")] = {"no_held": max(0.0, -pos), "yes_held": max(0.0, pos), "cost_usd": exp}
    return out

# ---------------------------------------------------------------- stage store, rate limit, audit
_lock = threading.Lock(); _stages: dict = {}; _sent: list = []
def audit(event: str, **kw):
    try:
        AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        with open(AUDIT_DIR / (dt.datetime.now(dt.UTC).strftime("%Y-%m-%d") + ".jsonl"), "a") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "event": event, **kw}, default=str) + "\n")
    except Exception: pass

def new_stage(req: dict, pv: dict, snapshot: dict, now: float | None = None) -> str:
    now = time.time() if now is None else now
    with _lock:
        for k in [k for k, v in _stages.items() if now - v["t"] > 60]: _stages.pop(k, None)
        sid = secrets.token_urlsafe(12); _stages[sid] = {"t": now, "req": req, "preview": pv}
    audit("stage", stage_id=sid, req=req, preview=pv, gates_snapshot=snapshot); return sid

def take_stage(sid: str, now: float | None = None):
    """Single use. Returns (stage|None, reason)."""
    now = time.time() if now is None else now
    with _lock:
        s = _stages.pop(sid, None)
    if not s: return None, "unknown or already used stage"
    if now - s["t"] > STAGE_TTL_S: return None, f"stage expired ({now - s['t']:.0f}s > {STAGE_TTL_S:g}s): stage again"
    return s, None

def rate_ok(now: float | None = None, per_min: int = 20, gap_s: float = 1.0) -> tuple[bool, str | None]:
    now = time.time() if now is None else now
    with _lock:
        _sent[:] = [t for t in _sent if now - t < 60]
        if _sent and now - _sent[-1] < gap_s: return False, f"minimum {gap_s:g}s between orders"
        if len(_sent) >= per_min: return False, f"{per_min} orders per minute cap"
        _sent.append(now); return True, None

def origin_ok(host: str, origin: str, token: str) -> bool:
    return host in ALLOWED_HOSTS and origin in {f"http://{h}" for h in ALLOWED_HOSTS} and secrets.compare_digest(token or "", TOKEN)

# ---------------------------------------------------------------- the only code that can touch the exchange
_K = {"k": None, "kc": None}
def _kc():
    if _K["kc"] is None:
        import kalshi_common as kc
        _K["kc"] = kc
    return _K["kc"]
def client():
    """Production: the owner's desk key (transfer.env). DEMO: the demo key pair against demo-api.kalshi.co ONLY (host asserted before every use)."""
    if _K["k"] is None:
        kc = _kc(); kc.DRY = False
        if demo():
            kid = DEMO_ID_FILE.read_text().strip(); kc.HOST = DEMO_HOST
            kc.RECENT_FILE = HOME / ".kalshi" / "ncaab-demo-recent.json"          # keep demo orders out of the production desk's overlay file
            k = kc.Kalshi(kid, str(DEMO_PEM_FILE)); st, _d = k.call("GET", "/trade-api/v2/portfolio/balance")
            if st != 200: raise RuntimeError(f"demo exchange refused the demo key ({st})")
            _K["k"] = k
        else:
            kc.HOST = PROD_HOST; _K["k"] = kc.connect(awake=False)
    if demo(): assert _kc().HOST == DEMO_HOST, "demo mode must only talk to the demo host"
    return _K["k"]

def send_maker_no_bid(ticker: str, price_c: int, qty: int, a: dict) -> dict:
    """DRY: build + log the body, send nothing. LIVE (env + armed file): kalshi_common.send_limit with post_only. Never retries."""
    expires = int(time.time()) + EXPIRY_S
    if a["mode"] not in ("LIVE", "DEMO"):
        body = order_body(ticker, price_c, qty, expires); audit("dry_send", body=body); return {"ok": True, "dry": True, "body": body, "message": "DRY RUN: nothing was sent"}
    kc = _kc(); k = client(); msgs = []
    old = kc.status; kc.status = lambda text, ok=True, *_a, **_k: msgs.append({"ok": ok, "text": text})
    try:
        oid = kc.send_limit(k, ticker, "ask", 100 - price_c, qty, False, f"MAKER BUY {qty} NO {ticker.rsplit('-', 1)[-1]} @ {price_c}¢", tif="good_till_canceled", post_only=True, expires=expires)
    finally:
        kc.status = old
    audit("live_send", ticker=ticker, price_c=price_c, qty=qty, order_id=oid, messages=msgs)
    return {"ok": bool(oid), "dry": False, "order_id": oid, "messages": msgs}

def list_orders() -> dict:
    """Resting orders on KXNCAAMBTOTAL markets (read-only signed GETs). Bot orders are excluded by kalshi_common."""
    kc = _kc(); k = client(); rest = kc.my_resting_tickers(k)
    if rest is None: raise RuntimeError("Kalshi refused the resting-orders read")
    out = []
    for t, os_ in rest.items():
        if not str(t).startswith(SERIES): continue
        for o in os_:
            if not str(o.get("client_order_id", "")).startswith(("man-", NAMESPACE)): continue          # other bots' orders are never listed or cancellable here
            sign = kc.order_sign(o); yp = kc.yes_px_of(o)
            out.append({"kind": "bid" if sign == -1 else "offer", "price_c": int(100 - yp), "order_id": o.get("order_id"), "ticker": t, "action": o.get("action"), "book_side": o.get("book_side") or o.get("side"), "yes_price": o.get("yes_price_dollars"),
                        "remaining": o.get("remaining_count_fp", o.get("remaining_count")), "created": o.get("created_time"), "expires": o.get("expiration_time"), "client_order_id": o.get("client_order_id")})
    return {"orders": out}

def order_history(ticker: str) -> list:
    """Every order (any status) on a ticker with its client_order_id: ownership is decided from the EXCHANGE record, so a restart reconstructs it."""
    kc = _kc(); k = client(); st, d = k.call("GET", f"/trade-api/v2/portfolio/orders?ticker={ticker}&limit=200")
    if st != 200: raise RuntimeError(f"orders read refused ({st})")
    out = []
    for o in d.get("orders", []):
        try: sign = kc.order_sign(o); yp = kc.yes_px_of(o)
        except Exception: sign, yp = 0, 50
        out.append({"order_id": o.get("order_id"), "client_order_id": o.get("client_order_id"), "status": o.get("status"), "ticker": ticker, "kind": "bid" if sign == -1 else "offer", "price_c": int(100 - yp),
                    "remaining": float(o.get("remaining_count_fp", o.get("remaining_count")) or 0), "created": o.get("created_time"), "expires": o.get("expiration_time")})
    return out

def fills_for(ticker: str) -> list:
    k = client(); st, d = k.call("GET", f"/trade-api/v2/portfolio/fills?ticker={ticker}&limit=500")
    if st != 200: raise RuntimeError(f"fills read refused ({st})")
    return d.get("fills", [])

def position(ticker: str) -> dict:
    kc = _kc(); st = kc.ticker_state(client(), ticker)
    mine = float(st["mine"]); return {"ticker": ticker, "yes_net": mine, "no_held": max(0.0, -mine), "yes_held": max(0.0, mine), "cost_dollars": float(st["cost"]), "fees_dollars": float(st["fees"]),
                                       "resting": len(st["resting"])}

def cancel(ticker: str, order_id: str) -> dict:
    if not str(ticker).startswith(SERIES): return {"ok": False, "message": "only totals-ladder orders can be cancelled here"}
    if not sends_for_real(): audit("dry_cancel", ticker=ticker, order_id=order_id); return {"ok": True, "dry": True, "message": "DRY RUN: nothing was cancelled"}   # cancels stay allowed when DISARMED / expired: they only reduce risk
    kc = _kc(); k = client(); rest = kc.my_resting_tickers(k)
    if rest is None: return {"ok": False, "message": "could not read resting orders; nothing cancelled"}
    mine = {o.get("order_id") for o in rest.get(ticker, []) if str(o.get("client_order_id", "")).startswith(("man-", NAMESPACE))}
    if order_id not in mine: return {"ok": False, "message": "order is not one of this account's resting manual orders on that ticker"}
    msgs = []; old = kc.status; kc.status = lambda text, ok=True, *_a, **_k: msgs.append({"ok": ok, "text": text})
    try: kc.cancel_all(k, ticker, [{"order_id": order_id}])
    finally: kc.status = old
    audit("live_cancel", ticker=ticker, order_id=order_id, messages=msgs); return {"ok": all(m["ok"] for m in msgs) if msgs else True, "messages": msgs}

def cancel_all_totals() -> dict:
    if not sends_for_real(): audit("dry_cancel_all"); return {"ok": True, "dry": True, "message": "DRY RUN: nothing was cancelled"}
    res = []
    for o in list_orders()["orders"]: res.append(cancel(o["ticker"], o["order_id"]))
    audit("live_cancel_all", results=res); return {"ok": all(r["ok"] for r in res), "cancelled": len(res), "results": res}
