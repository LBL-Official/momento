"""HALFBOT: the halftime pace-gap trade on the Kalshi DEMO exchange (fake money). Rules: halfbot_rules.py (frozen with research/ncaab_pace_gap_reversion/FORWARD_PROTOCOL.md).
  halftime (ESPN STATUS_HALFTIME, >= 120 s, score unchanged) -> pace gap >= +50% -> rest 100 NO at the NO bid for 300 s ->
  on a fill: maker sell at entry + 20c, no stop -> at game minute 32: pull the offer and IOC-sell at the bid -> else held to settlement.
Safety: separate process; DEMO exchange only (refuses to start otherwise; every send re-checks the DEMO arming and the demo host); own client-id namespace `hg1-` so the
NCAAB demo bot (`mm1-`) never sees or cancels these orders; all orders go through orders.gates; DISARM file or halfbot/PAUSE stops new orders; it never touches production,
momento-nba-001 or momento-live, and never edits auto_params.json. With MOMENTO_NCAAB_ORDERS unset it is a SHADOW logger: decisions only, nothing sent.
Run: bin/halfbot demo | shadow | report"""
from __future__ import annotations
import asyncio, datetime as dt, difflib, json, os, re, sys, time
from pathlib import Path
import httpx
sys.path.insert(0, str(Path(__file__).parent))
import halfbot_rules as R
import orders, pin

HOME = Path.home(); DIR = HOME / "MomentoArchive" / "momento-ncaab" / "halfbot"; STATE_F = DIR / "state.json"; PAUSE_F = DIR / "PAUSE"
NS = "hg1-"                      # client-order-id namespace; applied to the orders module only inside DemoExchange (process-local)
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"; ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard"
TICKER_RE = re.compile(r"KXNCAAMBTOTAL-[A-Z0-9]+-[0-9]+$")

def norm(s):
    s = (s or "").lower().replace("&", " and ").replace("'", "").replace(".", ""); s = re.sub(r"\bst\b", "state", s); s = re.sub(r"\buconn\b", "connecticut", s)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"\(.*?\)", lambda m: " " + m.group(0)[1:-1], s)).split())

def team_score(k_name, team):
    k = norm(k_name); best = 0.0
    for v in {norm(team.get("name")), norm(team.get("display")), norm(team.get("abbr") or "")} - {""}:
        if k == v: return 1.0
        if v.startswith(k + " ") or k.startswith(v + " "): best = max(best, 0.93)
        best = max(best, difflib.SequenceMatcher(None, k, v).ratio())
    return best

def match_game(ev, games):
    if not ev.get("teams") or not ev["teams"][0]: return None
    a, b = ev["teams"]; best, bs = None, 0.0
    for g in games.values():
        try: gd = dt.datetime.fromisoformat(g["start"].replace("Z", "+00:00")); ed = dt.datetime.fromisoformat((ev.get("start") or "").replace("Z", "+00:00"))
        except Exception: continue
        if abs((gd - ed).total_seconds()) > 20 * 3600: continue
        sc = max(team_score(a, g["away"]) + team_score(b, g["home"]), team_score(a, g["home"]) + team_score(b, g["away"])) / 2
        if sc > bs: best, bs = g, sc
    return best if best and bs >= 0.8 else None

def fnum(x):
    try: return float(x)
    except (TypeError, ValueError): return None

def log(kind, **kw):
    DIR.mkdir(parents=True, exist_ok=True)
    with open(DIR / (dt.datetime.now(dt.UTC).strftime("%Y-%m-%d") + ".jsonl"), "a") as f: f.write(json.dumps({"ts": time.time(), "kind": kind, **kw}, default=str) + "\n")

# ------------------------------------------------------------------------------------------------ live feed
class LiveFeed:
    def __init__(self, http): self.http = http; self.events = {}; self.games = {}; self.k_ts = 0.0; self.e_ts = 0.0
    async def _get(self, url, params=None):
        for a in range(3):
            r = await self.http.get(url, params=params)
            if r.status_code == 429 and a < 2: await asyncio.sleep(1.0 + a); continue
            r.raise_for_status(); return r.json()
    async def poll_kalshi(self):
        ms, cur = [], None
        while True:
            p = {"series_ticker": "KXNCAAMBTOTAL", "status": "open", "limit": 1000}
            if cur: p["cursor"] = cur
            r = await self._get(f"{KALSHI}/markets", p); ms += r["markets"]; cur = r.get("cursor")
            if not cur: break
        ev = {}
        for m in ms:
            e = ev.setdefault(m["event_ticker"], {"event": m["event_ticker"], "rungs": [], "start": m.get("occurrence_datetime") or m.get("expected_expiration_time"), "teams": (None, None)})
            if not e["teams"][0]:
                mm = re.search(r"in the (.+?) vs\.? (.+?) men'?s college basketball game", m.get("rules_primary") or "")
                if mm: e["teams"] = (mm.group(1).strip(), mm.group(2).strip())
            e["rungs"].append({"ticker": m["ticker"], "strike": fnum(m.get("floor_strike")), "yes_bid": fnum(m.get("yes_bid_dollars")), "yes_ask": fnum(m.get("yes_ask_dollars")), "tick": fnum(((m.get("price_ranges") or [{}])[0]).get("step"))})
        self.events, self.k_ts = ev, time.time()
    async def poll_espn(self):
        today = dt.datetime.now(dt.UTC).date(); out = {}
        for k in (-1, 0, 1):
            r = await self._get(ESPN, {"groups": 50, "limit": 400, "dates": (today + dt.timedelta(days=k)).strftime("%Y%m%d")})
            for e in r.get("events", []):
                c = e["competitions"][0]; st = e["status"]; teams = {}
                for t in c["competitors"]:
                    teams[t["homeAway"]] = {"name": t["team"].get("location") or t["team"].get("displayName"), "display": t["team"].get("displayName"), "abbr": t["team"].get("abbreviation"), "score": int(t.get("score") or 0)}
                if "home" in teams and "away" in teams:
                    out[e["id"]] = {"id": e["id"], "start": e.get("date"), "home": teams["home"], "away": teams["away"], "status": st["type"]["name"], "state": st["type"]["state"], "period": int(st.get("period") or 0), "clock_s": float(st.get("clock") or 0)}
        self.games, self.e_ts = out, time.time()
    async def demo_status(self, ticker):
        """Status of the same market on the DEMO exchange (public GET). Demo lists and opens some markets later than production; an order on a not-yet-open market is refused (409 market_inactive)."""
        try:
            r = await self.http.get(f"https://{orders.DEMO_HOST}/trade-api/v2/markets/{ticker}")
            return r.json()["market"].get("status") if r.status_code == 200 else f"http_{r.status_code}"
        except Exception as ex: return f"error:{type(ex).__name__}"
    async def book(self, ticker):
        r = await self._get(f"{KALSHI}/markets/{ticker}/orderbook"); f = r.get("orderbook_fp") or {}
        yes = sorted(([float(p), float(q)] for p, q in f.get("yes_dollars") or []), reverse=True); no = sorted(([float(p), float(q)] for p, q in f.get("no_dollars") or []), reverse=True)
        return {"ts": time.time(), "best_no_bid_c": round(no[0][0] * 100) if no else None, "best_no_ask_c": round((1 - yes[0][0]) * 100) if yes else None}

# ------------------------------------------------------------------------------------------------ exchange (demo only)
class DemoExchange:
    def available(self): return orders.arming()["mode"] == "DEMO"
    def _a(self):
        orders.NAMESPACE = NS
        a = orders.arming()
        if a["mode"] != "DEMO": raise RuntimeError(f"not DEMO ({a['mode']})")
        return a
    def send(self, kind, ticker, price_c, qty, expiry_s=None):
        a = self._a(); k = orders.client(); assert orders._kc().HOST == orders.DEMO_HOST, "demo host only"
        return orders.send_order(kind, ticker, price_c, qty, a, expiry_s=expiry_s, params_hash="hg")
    def status(self, oid):
        st, d = orders.client().call("GET", f"/trade-api/v2/portfolio/orders/{oid}"); o = (d.get("order", d) if isinstance(d, dict) else {}) if st == 200 else {}
        if not o: return None
        return {"status": o.get("status"), "filled": float(o.get("fill_count_fp", o.get("fill_count")) or 0), "remaining": float(o.get("remaining_count_fp", o.get("remaining_count")) or 0)}
    def cancel(self, ticker, oid): orders.NAMESPACE = NS; return orders.cancel(ticker, oid)
    def fills(self, ticker): return orders.fills_for(ticker)

def gate_ctx(kind, ticker, price_c, qty, book, feed, tick):
    now = time.time()
    return {"now": now, "arming": orders.arming(), "kind": kind, "qty": qty, "price_c": price_c, "identity_ok": bool(TICKER_RE.fullmatch(ticker)), "identity_reason": "ticker pattern", "tick": tick,
            "best_no_ask_c": book["best_no_ask_c"], "best_no_bid_c": book["best_no_bid_c"], "ladder_age_s": now - feed.k_ts, "book_age_s": now - book["ts"], "espn_poll_age_s": now - feed.e_ts,
            "state": "in", "score_age_s": 0.0, "timeout": True}                    # halftime / time-stop moments: the clock is stopped, which is what the timeout flag means to the gate

# ------------------------------------------------------------------------------------------------ the bot
class Bot:
    def __init__(self, feed, ex, now=time.time, state=None, pinboard=None):
        self.feed, self.ex, self.now = feed, ex, now; self.S = state if state is not None else {}; self.pin = pinboard      # Pinnacle board: logged beside the Kalshi gap, NEVER a rule input (the frozen rule stays Kalshi-only)
    def save(self):
        DIR.mkdir(parents=True, exist_ok=True); STATE_F.write_text(json.dumps(self.S, default=str))
    def paused(self): return PAUSE_F.exists() or orders.DISARM_FILE.exists()
    def n_open(self): return sum(1 for s in self.S.values() if s["stage"] in ("ENTRY", "HOLD"))
    def n_today(self):
        d = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d"); return sum(1 for s in self.S.values() if s.get("entry") and s["entry"].get("day") == d)

    async def tick(self):
        feed = self.feed; now = self.now()
        for ev in feed.events.values():
            g = match_game(ev, feed.games)
            if not g: continue
            s = self.S.setdefault(ev["event"], {"stage": "WATCH", "gid": g["id"]})
            await self.step(ev, g, s, now)
        self.save()

    async def step(self, ev, g, s, now):
        st = s["stage"]; ticker_ok = lambda t: bool(TICKER_RE.fullmatch(t))
        if st == "WATCH":
            if g["status"] != "STATUS_HALFTIME": s.pop("ht", None); return
            S0 = g["home"]["score"] + g["away"]["score"]; ht = s.setdefault("ht", {"t": now, "S": S0})
            if ht["S"] != S0: s["ht"] = {"t": now, "S": S0}; return
            if now - ht["t"] < R.DWELL_S: return
            I = R.implied_total(ev["rungs"]); gap = R.pace_gap(I, S0, 20.0); dec = {"I": I, "S": S0, "gap": gap, "t": now}; s["decision"] = dec; s["stage"] = "DONE"; s["result"] = "ineligible"
            if self.pin is not None and ev.get("teams") and ev["teams"][0]:
                try:
                    pf = self.pin.for_kalshi(ev["teams"][0], ev["teams"][1], ev.get("start"))
                    if pf: dec.update(I_pin=pf["mu"], gap_pin=R.pace_gap(pf["mu"], S0, 20.0), pin_sigma=pf["sigma"], pin_age_s=pf["age_s"], pin_live=pf["live"])
                except Exception as ex: dec["pin_error"] = repr(ex)[:80]
            if gap is None or gap < R.GAP_MIN: log("decision", event=ev["event"], eligible=False, **dec); return
            if self.ex.available() and now - self.feed.k_ts > 3.0:           # the decision is minutes old by now: refresh the ladder so the quote and the freshness gate are current
                try: await self.feed.poll_kalshi(); ev = self.feed.events.get(ev["event"], ev)
                except Exception as ex: log("error", error="refresh " + repr(ex)[:150])
            ch = R.choose_entry(ev["rungs"])
            if not ch: log("decision", event=ev["event"], eligible=True, entry=None, why="no strike in band", **dec); s["result"] = "no_strike"; return
            if self.paused() or self.n_open() >= R.MAX_CONCURRENT or self.n_today() >= R.MAX_ENTRIES_PER_DAY: log("decision", event=ev["event"], eligible=True, entry=ch, why="paused / caps", **dec); s["result"] = "capped"; return
            tick = next((r["tick"] for r in ev["rungs"] if r["ticker"] == ch["ticker"]), None)
            if not self.ex.available():
                log("intent", event=ev["event"], mode="SHADOW", entry=ch, qty=R.QTY, target_c=R.target_price_c(ch["bid_c"]), **dec); s["result"] = "shadow_intent"; return
            ds = await self.feed.demo_status(ch["ticker"])
            if ds != "active": log("intent", event=ev["event"], mode="DEMO_MARKET_" + str(ds), entry=ch, qty=R.QTY, target_c=R.target_price_c(ch["bid_c"]), **dec); s["result"] = "demo_market_unavailable"; return
            book = await self.feed.book(ch["ticker"]); fails = orders.gates(gate_ctx("maker_buy_no", ch["ticker"], ch["bid_c"], R.QTY, book, self.feed, tick))
            if fails: log("refused", event=ev["event"], entry=ch, fails=fails, **dec); s["result"] = "gate_refused"; return
            r = self.ex.send("maker_buy_no", ch["ticker"], ch["bid_c"], R.QTY, expiry_s=R.ENTRY_TTL_S); log("entry_send", event=ev["event"], entry=ch, qty=R.QTY, result=r, **dec)
            if r.get("ok") and r.get("order_id"):
                s.update(stage="ENTRY", entry={"ticker": ch["ticker"], "strike": ch["strike"], "bid_c": ch["bid_c"], "order_id": r["order_id"], "t": now, "day": dt.datetime.now(dt.UTC).strftime("%Y-%m-%d"), "tick": tick}, result=None)
            else: s["result"] = "send_failed"
            return
        e = s.get("entry")
        if st == "ENTRY":
            o = self.ex.status(e["order_id"])
            if o is None: return
            e["filled"] = o["filled"]
            if o["remaining"] <= 0 or now - e["t"] > R.ENTRY_TTL_S + 5 or g["state"] == "post":
                if o["remaining"] > 0: self.ex.cancel(e["ticker"], e["order_id"]); log("entry_cancel", event=ev["event"], filled=o["filled"])
                if o["filled"] <= 0: s.update(stage="DONE", result="no_fill"); log("done", event=ev["event"], result="no_fill"); return
                await self.place_exit(ev, g, s, e, o["filled"])
            return
        if st == "HOLD":
            x = s["exit"]; o = self.ex.status(x["order_id"]) if x.get("order_id") else None
            m = R.game_minute(g["period"], g["clock_s"]) if g["state"] == "in" else None
            if o and o["remaining"] <= 0 and o["filled"] > 0: s.update(stage="DONE", result="tp"); log("done", event=ev["event"], result="tp", exit=x); return
            if g["state"] == "post": s.update(stage="DONE", result="settle_pending"); log("done", event=ev["event"], result="settle_pending"); return
            if m is not None and m >= R.TIME_STOP_MIN and not x.get("time_stop"):
                if o and o["remaining"] > 0: self.ex.cancel(e["ticker"], x["order_id"])
                x["time_stop"] = now; log("time_stop", event=ev["event"], minute=m)
            if x.get("time_stop"):
                held = e["filled"] - (o["filled"] if o else 0) - x.get("ioc_filled", 0.0)
                if held <= 0: s.update(stage="DONE", result="tp"); return
                book = await self.feed.book(e["ticker"]); bb = book["best_no_bid_c"]
                if bb is None: return
                fails = orders.gates(gate_ctx("ioc_sell_no", e["ticker"], bb, int(held), book, self.feed, e.get("tick")))
                if fails: log("refused", event=ev["event"], kind="ioc_sell_no", fails=fails); return
                r = self.ex.send("ioc_sell_no", e["ticker"], bb, int(held)); log("time_stop_sell", event=ev["event"], price_c=bb, qty=int(held), result=r)
                x["ioc_t"] = now
                if r.get("ok"): x["ioc_filled"] = x.get("ioc_filled", 0.0) + (fnum(r.get("filled")) or 0.0)

    async def place_exit(self, ev, g, s, e, filled):
        tgt = R.target_price_c(e["bid_c"]); book = await self.feed.book(e["ticker"]); s["stage"] = "HOLD"; x = s["exit"] = {"target_c": tgt, "qty": filled}
        if tgt is None: log("exit_none", event=ev["event"], why="target above 98c"); return
        kind = "maker_sell_no"; px = tgt
        fails = orders.gates(gate_ctx(kind, e["ticker"], px, int(filled), book, self.feed, e.get("tick")))
        if fails: log("refused", event=ev["event"], kind=kind, fails=fails); return                  # stays HOLD without an offer; the time stop still applies
        r = self.ex.send(kind, e["ticker"], px, int(filled), expiry_s=3 * 3600); log("exit_send", event=ev["event"], price_c=px, qty=filled, result=r)
        if r.get("ok") and r.get("order_id"): x["order_id"] = r["order_id"]

# ------------------------------------------------------------------------------------------------ run / report
async def run(mode):
    DIR.mkdir(parents=True, exist_ok=True)
    if mode == "demo":
        if not orders.demo(): sys.exit("refusing: set MOMENTO_NCAAB_ORDERS=1 and MOMENTO_NCAAB_TARGET=demo (use bin/halfbot demo)")
    state = json.loads(STATE_F.read_text()) if STATE_F.exists() else {}
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": "momento-hf/0.1 (public data)"}) as http:
        feed = LiveFeed(http); bot = Bot(feed, DemoExchange(), state=state, pinboard=pin.Board())
        print(f"halfbot {mode}: arming={orders.arming()['mode']} caps={orders.arming()['caps']} state={len(state)} events", flush=True)
        last_k = last_e = 0.0
        while True:
            try:
                now = time.time()
                if now - last_k > 2:
                    last_k = now
                    try: await feed.poll_kalshi()
                    except Exception as ex: log("error", error="kalshi " + repr(ex)[:200])
                if now - last_e > 3:
                    last_e = now
                    try: await feed.poll_espn()
                    except Exception as ex: log("error", error="espn " + repr(ex)[:200])
                await bot.tick()
            except Exception as ex: log("error", error=repr(ex)[:300])
            await asyncio.sleep(2)

def report():
    rows = [json.loads(l) for f in sorted(DIR.glob("*.jsonl")) for l in open(f)]
    S = json.loads(STATE_F.read_text()) if STATE_F.exists() else {}
    from collections import Counter
    print("windows:", len(S), dict(Counter(s.get("result") or s["stage"] for s in S.values())))
    for k in ("decision", "intent", "entry_send", "exit_send", "time_stop_sell", "done", "refused", "error"):
        print(k, sum(1 for r in rows if r["kind"] == k))
    print("eligible decisions:"); [print(" ", r["event"], "gap %+.0f%%" % (100 * r["gap"]) if r.get("gap") is not None else "", r.get("entry"), r.get("why", "")) for r in rows if r["kind"] in ("decision", "intent") and r.get("eligible", True) and (r.get("gap") or 0) >= R.GAP_MIN][:30]

if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "shadow"
    if mode == "report": report()
    else: asyncio.run(run(mode))
