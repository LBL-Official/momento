"""MOMENTO NBA: live NBA totals (full game + first half) ladders, game state, pace vs market-implied pace, order book, manual order ticket.
Public GETs (Kalshi market data, ESPN scoreboard). Orders go through ../momento-ncaab/orders.py: DRY unless the owner arms it; never automatic."""
from __future__ import annotations
import asyncio, datetime as dt, difflib, math, os, re, sys, time
from pathlib import Path
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "momento-ncaab"))
import calc, orders                                            # shared fee math, book walking and the hard-gated order module
LEAGUE = os.environ.get("MOMENTO_LEAGUE", "nba").lower()
CFGS = {"nba": {"label": "NBA", "port": 3761, "espn": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard", "espn_params": None, "series": {"full": "KXNBATOTAL", "h1": "KXNBA1HTOTAL"}, "game": "KXNBAGAME",
                "per_len": 12.0, "reg_per": 4, "scope": {"full": {"len": 48.0, "per": 4, "half": False}, "h1": {"len": 24.0, "per": 2, "half": True}}},
        "ncaab": {"label": "NCAAB", "port": 3771, "espn": "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard", "espn_params": {"groups": 50, "limit": 400},
                  "series": {"full": "KXNCAAMBTOTAL", "h1": "KXNCAAMB1HTOTAL"}, "game": "KXNCAAMBGAME", "per_len": 20.0, "reg_per": 2,
                  "scope": {"full": {"len": 40.0, "per": 2, "half": False}, "h1": {"len": 20.0, "per": 1, "half": True}}}}
CFG = CFGS[LEAGUE]; SERIES = CFG["series"]; SCOPE = CFG["scope"]
TICKER_RE = r"KX%s(1H)?TOTAL-[A-Z0-9]+-[0-9]+" % ("NBA" if LEAGUE == "nba" else "NCAAMB")
orders.ALLOWED_HOSTS |= {f"127.0.0.1:{CFG['port']}", f"localhost:{CFG['port']}"}

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ESPN = CFG["espn"]
ALIAS = {"NY": "NYK", "SA": "SAS", "GS": "GSW", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}
WEB = HERE / "web"
app = FastAPI(title=f"momento-{LEAGUE}")
S = {"ev": {"full": {}, "h1": {}}, "games": {}, "idx": {}, "ev2g": {}, "mcache": {}, "kx": {}, "kx_swap": {}, "hist": {}, "kalshi_ts": 0.0, "espn_ts": 0.0, "kalshi_err": None, "espn_err": None, "kx_err": None}
http: httpx.AsyncClient | None = None
_ms: dict = {}; _books: dict = {}; _dbooks: dict = {}; _mkt: dict = {}

def fnum(x):
    try: return float(x)
    except (TypeError, ValueError): return None

async def get(url, params=None):
    for attempt in range(3):
        r = await http.get(url, params=params)
        if r.status_code == 429 and attempt < 2:
            await asyncio.sleep(min(2.5, float(r.headers.get("Retry-After", 1)) + 0.2 * attempt)); continue
        r.raise_for_status(); return r.json()

def clock_elapsed(p: int, rem_min: float) -> float:
    """Game minutes played. NBA: four 12-minute quarters; NCAAB: two 20-minute halves; then 5-minute overtimes."""
    L, R = CFG["per_len"], CFG["reg_per"]
    return (p - 1) * L + (L - rem_min) if p <= R else L * R + 5 * (p - R - 1) + (5 - rem_min)

def norm(s: str) -> str:
    s = (s or "").lower().replace("&", " and ").replace("'", "").replace(".", ""); s = re.sub(r"\bst\b", "state", s); s = re.sub(r"\buconn\b", "connecticut", s)
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", re.sub(r"\(.*?\)", lambda m: " " + m.group(0)[1:-1], s)).split())

def team_score(k_name, team):
    k = norm(k_name); best = 0.0
    for v in {norm(team.get("name")), norm(team.get("display")), norm(team.get("abbr") or "")} - {""}:
        if k == v: return 1.0
        if v.startswith(k + " ") or k.startswith(v + " "): best = max(best, 0.93)
        best = max(best, difflib.SequenceMatcher(None, k, v).ratio())
    return best

def match_event(e):
    """ESPN game id for a Kalshi event. NBA: the event ticker ends with AWAYHOME codes. NCAAB: fuzzy team names from the market rules, cached 60 s."""
    c = S["mcache"].get(e["suffix"])
    if c and time.time() - c[0] < 60 and (c[1] is None and time.time() - c[0] < 10 or c[1] in S["games"]): return c[1]
    gid = None
    if LEAGUE == "nba":
        gid = next((g["id"] for g in S["games"].values() if g["key"] == e["suffix"][-6:]), None)
    elif e.get("teams") and e["teams"][0]:
        a, b = e["teams"]; best, bs = None, 0.0
        for g in S["games"].values():
            try: gd = dt.datetime.fromisoformat(g["start"].replace("Z", "+00:00")); ed = dt.datetime.fromisoformat((e.get("start") or "").replace("Z", "+00:00"))
            except Exception: continue
            if abs((gd - ed).total_seconds()) > 20 * 3600: continue
            sc = max(team_score(a, g["away"]) + team_score(b, g["home"]), team_score(a, g["home"]) + team_score(b, g["away"])) / 2
            if sc > bs: best, bs = g, sc
        gid = best["id"] if best and bs >= 0.8 else None
    if gid or S["games"]: S["mcache"][e["suffix"]] = (time.time(), gid)          # do not cache a miss before ESPN has loaded
    return gid

def reindex():
    idx, ev2g = {}, {}
    for scope, evs in S["ev"].items():
        for e in evs.values():
            gid = match_event(e)
            if gid and (gid, scope) not in idx: idx[(gid, scope)] = e; ev2g[e["event"]] = gid
    S["idx"], S["ev2g"] = idx, ev2g

def fmt_clock(sec: float) -> str: sec = max(0.0, sec); return f"{int(sec // 60)}:{int(sec % 60):02d}"

# ------------------------------------------------------------------------------------------------ pollers
async def poll_kalshi():
    while True:
        try:
            async def _scope_markets(series):
                ms, cur = [], None
                while True:
                    p = {"series_ticker": series, "status": "open", "limit": 1000}
                    if cur: p["cursor"] = cur
                    r = await get(f"{KALSHI}/markets", p); ms += r["markets"]; cur = r.get("cursor")
                    if not cur: break
                return ms
            fetched = dict(zip(SERIES, await asyncio.gather(*(_scope_markets(sr) for sr in SERIES.values()))))      # full game and 1st half in parallel
            for scope, series in SERIES.items():
                ms = fetched[scope]
                ev = {}
                for m in ms:
                    suffix = m["event_ticker"].split("-", 1)[1]
                    e = ev.setdefault(suffix, {"event": m["event_ticker"], "suffix": suffix, "rungs": [], "start": m.get("occurrence_datetime") or m.get("expected_expiration_time"), "teams": (None, None)})
                    if not e["teams"][0]:
                        mm = re.search(r"in the (.+?) vs\.? (.+?) (?:men'?s college basketball|pro basketball|basketball) game", m.get("rules_primary") or "", re.I)
                        if mm: e["teams"] = (mm.group(1).strip(), mm.group(2).strip())
                    e["rungs"].append({"ticker": m["ticker"], "strike": fnum(m.get("floor_strike")), "yes_bid": fnum(m.get("yes_bid_dollars")), "yes_ask": fnum(m.get("yes_ask_dollars")),
                        "no_bid": fnum(m.get("no_bid_dollars")), "no_ask": fnum(m.get("no_ask_dollars")), "yes_bid_sz": fnum(m.get("yes_bid_size_fp")), "yes_ask_sz": fnum(m.get("yes_ask_size_fp")),
                        "vol": fnum(m.get("volume_fp")), "vol24": fnum(m.get("volume_24h_fp")), "tick": fnum(((m.get("price_ranges") or [{}])[0]).get("step")), "mstatus": m.get("status")})
                for e in ev.values(): e["rungs"].sort(key=lambda r: r["strike"] or 0)
                S["ev"][scope] = ev
            reindex(); S["kalshi_ts"], S["kalshi_err"] = time.time(), None
        except Exception as ex: S["kalshi_err"] = repr(ex)[:200]
        await asyncio.sleep(1)

async def poll_espn():
    while True:
        try:
            out = {}; days = [None] if LEAGUE == "nba" else [(dt.datetime.now(dt.UTC).date() + dt.timedelta(days=k)).strftime("%Y%m%d") for k in (-1, 0, 1)]
            evs = []
            def _pr(dd):
                pr = dict(CFG["espn_params"] or {})
                if dd: pr["dates"] = dd
                return pr or None
            for r_ in await asyncio.gather(*(get(ESPN, _pr(dd)) for dd in days)): evs += r_.get("events", [])        # the three NCAAB days in parallel
            for e in evs:
                c = e["competitions"][0]; st = e["status"]; state = st["type"]["state"]; p = int(st.get("period") or 0); sec = float(st.get("clock") or 0)
                teams = {}
                for t in c["competitors"]:
                    ab = t["team"].get("abbreviation") or ""; teams[t["homeAway"]] = {"abbr": ALIAS.get(ab, ab) if LEAGUE == "nba" else ab, "name": t["team"].get("location") or t["team"].get("displayName"), "display": t["team"].get("displayName"), "score": int(t.get("score") or 0),
                        "logo": t["team"].get("logo"), "lines": [int(float(x.get("value") or 0)) for x in (t.get("linescores") or [])]}
                if "home" not in teams or "away" not in teams: continue
                halftime = st["type"].get("name") == "STATUS_HALFTIME"
                el = 0.0 if state == "pre" else (CFG["per_len"] * (CFG["reg_per"] / 2)) if halftime else clock_elapsed(p, sec / 60) if p >= 1 else 0.0
                g = {"id": e["id"], "key": teams["away"]["abbr"] + teams["home"]["abbr"], "away": teams["away"], "home": teams["home"], "state": state, "period": p, "clock": fmt_clock(sec) if state == "in" else "",
                     "elapsed": el, "start": e.get("date"), "halftime": halftime, "detail": st["type"].get("shortDetail"), "src": "espn", "espn_rx": time.time()}
                out[g["id"]] = g
                h = S["hist"].setdefault(g["id"], []); pts = teams["home"]["score"] + teams["away"]["score"]
                if state == "in" and (not h or h[-1][1] != pts or abs(h[-1][0] - el) >= 0.25): h.append((round(el, 3), pts, round(time.time(), 1)))
            old = S["games"]
            for gid, g in out.items():                                   # keep the Kalshi-merged fields between polls only if ESPN is not ahead
                if gid in old and old[gid].get("kx"): g["kx"] = old[gid]["kx"]
            S["games"], S["espn_ts"], S["espn_err"] = out, time.time(), None
            reindex(); _apply_kx(learn=False)
        except Exception as ex: S["espn_err"] = repr(ex)[:200]
        await asyncio.sleep(2)

def find_event(g: dict, scope: str): return S["idx"].get((g["id"], scope))

def _apply_kx(learn=False):
    """Kalshi's own live feed (read every ~1.5 s) replaces ESPN's score/clock when it is AHEAD; both ages stay visible."""
    now = time.time()
    for gid, k in list(S["kx"].items()):
        g = S["games"].get(gid)
        if not g or now - k["rx"] > 20 or g["state"] != "in": continue
        d = dict(k["d"]); p = d.get("period") or 0; rem = d.get("period_remaining_time") or ""
        try: mm, ss = rem.split(":"); rm = int(mm) + int(ss) / 60
        except Exception: continue
        if p <= 0: continue
        el = clock_elapsed(p, rm); kh, ka = d.get("home_points"), d.get("away_points")
        if kh is None or ka is None: continue
        d0 = abs(kh - g["home"]["score"]) + abs(ka - g["away"]["score"]); d1 = abs(ka - g["home"]["score"]) + abs(kh - g["away"]["score"])
        if d1 + 3 < d0: S["kx_swap"][gid] = True
        elif d0 + 3 < d1: S["kx_swap"][gid] = False
        if S["kx_swap"].get(gid): kh, ka = ka, kh
        es = g["home"]["score"] + g["away"]["score"]; ks = kh + ka
        g["kx"] = {"updated_ts": d.get("last_updated_ts"), "timeout": bool(d.get("last_event_is_timeout")), "rx": k["rx"]}
        if el >= g["elapsed"] - 0.02 or ks > es:
            if ks >= es:
                g["home"]["score"], g["away"]["score"], g["elapsed"], g["period"] = int(kh), int(ka), el, p
                g["clock"] = f"{int(rm)}:{int(round((rm - int(rm)) * 60)):02d}"; g["src"] = "kalshi"
                h = S["hist"].setdefault(gid, [])
                if not h or h[-1][1] != ks or abs(h[-1][0] - el) >= 0.25: h.append((round(el, 3), ks, round(now, 1)))

async def kx_loop():
    while True:
        try:
            tasks = []
            for g in list(S["games"].values()):
                e = find_event(g, "full")
                if g["state"] == "in" and e: tasks.append(_kx_one(g, e))
            if tasks: await asyncio.gather(*tasks)
            _apply_kx(learn=True)
        except Exception as ex: S["kx_err"] = repr(ex)[:200]
        await asyncio.sleep(1.5)

async def _kx_one(g, e):
    try:
        gt = CFG["game"] + "-" + e["suffix"]
        if gt not in _ms:
            r = await get(f"{KALSHI}/milestones", {"related_event_ticker": gt, "limit": 5}); ms = r.get("milestones") or []; _ms[gt] = ms[0]["id"] if ms else None
        if not _ms[gt]: return
        r = await get(f"{KALSHI}/live_data/milestone/{_ms[gt]}"); S["kx"][g["id"]] = {"d": (r.get("live_data") or {}).get("details") or {}, "rx": time.time()}
    except Exception as ex: S["kx_err"] = repr(ex)[:200]

@app.on_event("startup")
async def _start():
    global http
    http = httpx.AsyncClient(timeout=15, headers={"User-Agent": "momento-nba/0.1 (public data)"})
    for f in (poll_kalshi, poll_espn, kx_loop): asyncio.create_task(f())

# ------------------------------------------------------------------------------------------------ books
async def _fetch_book(t, base=KALSHI):
    cache = _books if base == KALSHI else _dbooks
    try:
        r = await get(f"{base}/markets/{t}/orderbook"); f = r.get("orderbook_fp") or {}
        cache[t] = (time.time(), {"yes": sorted(([float(p), float(q)] for p, q in f.get("yes_dollars") or []), reverse=True), "no": sorted(([float(p), float(q)] for p, q in f.get("no_dollars") or []), reverse=True)})
    except Exception: pass

async def fetch_books(tickers, ttl=2.0):
    now = time.time(); need = [t for t in tickers if t not in _books or now - _books[t][0] > ttl]
    if need: await asyncio.gather(*[_fetch_book(t) for t in need[:14]])
    return {t: _books[t] for t in tickers if t in _books}

def book_view(t, c):
    ts, b = c; no_bids = b["no"]; no_asks = [[round(1 - p, 4), q] for p, q in b["yes"]]          # NO asks = YES bids flipped
    yb = b["yes"][0][0] if b["yes"] else None; nb = no_bids[0][0] if no_bids else None
    return {"ticker": t, "ts": ts, "age_s": time.time() - ts, "yes_bids": b["yes"], "no_bids": no_bids, "no_asks": no_asks,
            "yes_ask": round(1 - nb, 4) if nb is not None else None, "yes_bid": yb}

def find_contract(t):
    for scope, evs in S["ev"].items():
        for e in evs.values():
            for r in e["rungs"]:
                if r["ticker"] == t: return scope, e, r
    return None, None, None

def game_for(e): return S["games"].get(S["ev2g"].get(e["event"]))

# ------------------------------------------------------------------------------------------------ API
def game_out(g):
    now = time.time(); kx = g.get("kx") or {}; sa = None
    if g.get("src") == "kalshi" and kx.get("updated_ts"): sa = now - kx["updated_ts"]
    elif g["state"] == "in": sa = now - g["espn_rx"] if g.get("espn_rx") else None
    return {**{k: g[k] for k in ("id", "key", "away", "home", "state", "period", "clock", "elapsed", "start", "detail", "src")}, "score_age_s": sa, "timeout": bool(kx.get("timeout")),
            "has": {s: bool(find_event(g, s)) for s in SERIES}, "n_full": len((find_event(g, "full") or {}).get("rungs", [])), "n_h1": len((find_event(g, "h1") or {}).get("rungs", []))}

ENGINE = {"url": "http://127.0.0.1:3751", "up": False, "ts": 0.0}
async def engine_up():
    """NCAAB only: the quant engine (momento-ncaab :3751) hosts the house model, distributions, evidence and the demo bot; its views are embedded in the Quant and Bot tabs."""
    if LEAGUE != "ncaab": return False
    if time.time() - ENGINE["ts"] > 5:
        try: r = await http.get(ENGINE["url"] + "/api/order/status", timeout=1.5); ENGINE["up"] = r.status_code == 200
        except Exception: ENGINE["up"] = False
        ENGINE["ts"] = time.time()
    return ENGINE["up"]

@app.get("/api/state")
async def state():
    now = time.time(); gs = sorted((game_out(g) for g in S["games"].values() if find_event(g, "full") or find_event(g, "h1")), key=lambda g: ({"in": 0, "pre": 1, "post": 2}[g["state"]] if g["state"] in ("in", "pre", "post") else 3, g["start"] or ""))
    return {"now": now, "games": gs, "kalshi_age_s": now - S["kalshi_ts"] if S["kalshi_ts"] else None, "espn_age_s": now - S["espn_ts"] if S["espn_ts"] else None,
            "errors": {k: S[k] for k in ("kalshi_err", "espn_err", "kx_err") if S[k]}, "mode": orders.arming()["mode"], "league": CFG["label"], "scopes": SCOPE, "engine": {"url": ENGINE["url"], "up": await engine_up()} if LEAGUE == "ncaab" else {"url": "", "up": True, "native": True} if LEAGUE == "nba" else None}

def pace_block(g, scope, rows):
    sc = SCOPE[scope]; L = sc["len"]; el = g["elapsed"]; live = g["state"] == "in" and g["period"] <= sc["per"] and el < L - 1e-6
    S_ = g["home"]["score"] + g["away"]["score"]; left = max(0.0, L - el) if live else (L if g["state"] == "pre" else 0.0)
    obs = S_ / el if live and el >= 2 else None
    h = S["hist"].get(g["id"], []); rec = None
    if live and h and el >= 6:
        j = max((i for i, x in enumerate(h) if x[0] <= el - 5), default=None)
        if j is not None and el - h[j][0] > 0: rec = (S_ - h[j][1]) / (el - h[j][0])
    imp = None; pts = [(r["strike"], (r["yes_bid"] + r["yes_ask"]) / 2) for r in rows if r["yes_bid"] is not None and r["yes_ask"] is not None and r["yes_ask"] > r["yes_bid"] and r["yes_ask"] - r["yes_bid"] <= 0.15]
    for (k1, p1), (k2, p2) in zip(pts, pts[1:]):
        if p1 >= 0.5 >= p2 and p1 != p2: imp = k1 + (k2 - k1) * (p1 - 0.5) / (p1 - p2); break
    out = {"scope": scope, "len": L, "S": S_, "elapsed": el, "left": left, "live": live, "obs_rate": obs, "rec_rate": rec, "implied_total": imp, "proj_total": S_ + obs * left if obs is not None else None}
    if imp is not None and live and left > 0.01:
        out["implied_rate"] = (imp - S_) / left
        if obs: out["gap_pts"] = imp - out["proj_total"]
        if obs and left >= 2: out["gap_pct"] = 100 * (out["implied_rate"] / obs - 1)          # a rate ratio is meaningless in the last two minutes of the window
    if imp is not None and g["state"] == "pre": out["implied_rate"] = imp / L
    return out

@app.get("/api/ladder")
async def ladder(gid: str, scope: str = "full", qty: int = 100):
    g = S["games"].get(gid)
    if not g or scope not in SCOPE: raise HTTPException(404, "unknown game or scope")
    e = find_event(g, scope)
    if not e: return {"ok": False, "reason": f"no {scope} totals market listed for this game", "scope": scope}
    rungs = [r for r in e["rungs"] if r["strike"] is not None]; pb = pace_block(g, scope, rungs); now = time.time()
    sc = SCOPE[scope]; live = pb["live"]; mids = {r["ticker"]: (r["yes_bid"] + r["yes_ask"]) / 2 for r in rungs if r["yes_bid"] is not None and r["yes_ask"] is not None}
    near = sorted(mids, key=lambda t: abs(mids[t] - 0.5))[:10]; books = await fetch_books(near)
    rows = []
    for r in rungs:
        t = r["ticker"]; H = math.floor(r["strike"]) + 1 - pb["S"]; c = lambda x: None if x is None else round(100 * x)
        row = {"ticker": t, "strike": r["strike"], "no_bid": c(r["no_bid"]), "no_ask": c(r["no_ask"]), "yes_bid": c(r["yes_bid"]), "yes_ask": c(r["yes_ask"]), "yes_bid_sz": r["yes_bid_sz"], "yes_ask_sz": r["yes_ask_sz"],
               "over": None if t not in mids else round(100 * mids[t], 1), "spread": None if r["yes_bid"] is None or r["yes_ask"] is None else round(100 * (r["yes_ask"] - r["yes_bid"])),
               "vol24": r["vol24"], "need": H, "need_rate": H / pb["left"] if live and pb["left"] > 0 and H > 0 else None, "crossed": H <= 0, "status": r["mstatus"]}
        if row["need_rate"] and pb["obs_rate"]: row["vs_pace"] = 100 * (row["need_rate"] / pb["obs_rate"] - 1)
        if t in books and qty > 0: row["exit"] = calc.exit_capacity(books[t][1]["no"], qty, 1)
        rows.append(row)
    return {"ok": True, "scope": scope, "event": e["event"], "rows": rows, "pace": pb, "kalshi_age_s": now - S["kalshi_ts"], "qty": qty, "scope_len": sc["len"]}

@app.get("/api/book/{ticker}")
async def book(ticker: str):
    if not re.fullmatch(TICKER_RE, ticker): raise HTTPException(400, "bad ticker")
    await _fetch_book(ticker); c = _books.get(ticker)
    if not c: raise HTTPException(502, "book unavailable")
    scope, e, r = find_contract(ticker)
    return {**book_view(ticker, c), "strike": r["strike"] if r else None}

# ------------------------------------------------------------------------------------------------ order ticket (maker NO bids + cancel; DRY unless the owner arms it)
def _guard(request: Request, need_token: bool = True):
    h = request.headers
    if need_token:
        if not orders.origin_ok(h.get("host", ""), h.get("origin", ""), h.get("x-ticket-token", "")): raise HTTPException(403, "refused: not from this page")
    elif h.get("host", "") not in orders.ALLOWED_HOSTS: raise HTTPException(403, "refused: bad host")

def _is_int(x): return isinstance(x, int) and not isinstance(x, bool)
def _parse_order(b):
    if not isinstance(b, dict) or not isinstance(b.get("ticker"), str) or not isinstance(b.get("gid"), str): raise HTTPException(400, "bad request")
    if not re.fullmatch(TICKER_RE, b["ticker"]): raise HTTPException(400, f"only {CFG['label']} totals tickers")
    if not _is_int(b.get("price_c")) or not _is_int(b.get("qty")) or not isinstance(b.get("strike"), (int, float)): raise HTTPException(400, "price_c and qty must be whole numbers")
    return {"ticker": b["ticker"], "gid": b["gid"], "strike": float(b["strike"]), "price_c": b["price_c"], "qty": b["qty"]}

async def _order_ctx(req, fresh=False):
    now = time.time(); t = req["ticker"]; scope, e, rung = find_contract(t); g = game_for(e) if e else None
    ok, why = True, None
    if not rung or not g: ok, why = False, "ticker no longer listed or game unmatched"
    elif g["id"] != req["gid"]: ok, why = False, f"ticker belongs to game {g['id']}, not {req['gid']}"
    elif abs(req["strike"] - rung["strike"]) > 1e-9: ok, why = False, f"strike mismatch: selected {req['strike']}, exchange {rung['strike']}"
    elif rung.get("mstatus") not in (None, "active"): ok, why = False, f"market status {rung.get('mstatus')}"
    elif scope == "h1" and g["period"] > 2: ok, why = False, "first half is over"
    tick = rung.get("tick") if rung else None
    if rung and orders.demo():
        try:
            mc = _mkt.get(t)
            if mc and now - mc[0] < 30: dm = mc[1]
            else: dm = (await get(f"{orders.api_base()}/markets/{t}")).get("market") or {}; _mkt[t] = (now, dm)
            if not dm: ok, why = False, "ticker is not listed on the demo exchange"
            elif abs((dm.get("floor_strike") or -1) - rung["strike"]) > 1e-9: ok, why = False, f"demo strike {dm.get('floor_strike')} != {rung['strike']}"
            elif dm.get("status") not in (None, "active"): ok, why = False, f"demo market status {dm.get('status')}"
            tick = fnum(((dm.get("price_ranges") or [{}])[0]).get("step"))
        except Exception as ex: ok, why = False, f"demo market lookup failed: {ex!r}"[:120]
    ba = bb = bage = None
    if rung:
        base = orders.api_base(); cache = _books if base == KALSHI else _dbooks; c0 = cache.get(t)
        if fresh or not c0 or time.time() - c0[0] > 1.0: await _fetch_book(t, base)
        c0 = cache.get(t)
        if c0:
            yb = [p for p, _q in c0[1]["yes"]]; nb = [p for p, _q in c0[1]["no"]]
            ba = round(100 * (1 - max(yb))) if yb else None; bb = round(100 * max(nb)) if nb else None; bage = time.time() - c0[0]
    sa, to = None, False
    if g:
        go = game_out(g); sa, to = go["score_age_s"], go["timeout"]
    return {"now": now, "arming": orders.arming(now), "qty": req["qty"], "price_c": req["price_c"], "identity_ok": ok, "identity_reason": why, "tick": tick, "best_no_ask_c": ba, "best_no_bid_c": bb,
            "ladder_age_s": now - S["kalshi_ts"] if S["kalshi_ts"] else None, "book_age_s": bage, "espn_poll_age_s": now - S["espn_ts"] if S["espn_ts"] else None,
            "state": g["state"] if g else None, "score_age_s": sa, "timeout": to}

@app.get("/api/order/status")
async def order_status(request: Request):
    _guard(request, need_token=False); a = orders.arming()
    return {"token": orders.TOKEN, "mode": a["mode"], "armed": a["armed"], "caps": a["caps"], "reasons": a["reasons"], "expires_utc": a["expires_utc"], "stage_ttl_s": orders.STAGE_TTL_S,
            "expiry_s": orders.EXPIRY_S, "account": orders.account_read(), "demo": orders.demo(), "host": orders.DEMO_HOST if orders.demo() else orders.PROD_HOST}

@app.post("/api/order/stage")
async def order_stage(request: Request):
    _guard(request); req = _parse_order(await request.json()); ctx = await _order_ctx(req); why = orders.gates(ctx)
    if why: orders.audit("stage_refused", req=req, reasons=why, app="nba"); return {"ok": False, "reasons": why, "mode": ctx["arming"]["mode"]}
    pv = orders.preview(req["price_c"], req["qty"]); snap = {k: v for k, v in ctx.items() if k != "arming"}; snap["mode"] = ctx["arming"]["mode"]
    return {"ok": True, "stage_id": orders.new_stage(req, pv, snap), "ttl_s": orders.STAGE_TTL_S, "preview": pv, "mode": ctx["arming"]["mode"], "best_no_ask_c": ctx["best_no_ask_c"]}

@app.post("/api/order/confirm")
async def order_confirm(request: Request):
    _guard(request); b = await request.json(); sid = b.get("stage_id") if isinstance(b, dict) else None
    stage, why = orders.take_stage(sid or "")
    if not stage: orders.audit("confirm_refused", stage_id=sid, reasons=[why], app="nba"); return {"ok": False, "reasons": [why]}
    req = stage["req"]; ctx = await _order_ctx(req); reasons = orders.gates(ctx); ok, rwhy = orders.rate_ok()
    if not ok: reasons.append(rwhy)
    if orders.DISARM_FILE.exists(): reasons.append("DISARM file present")
    if reasons: orders.audit("confirm_refused", stage_id=sid, req=req, reasons=reasons, app="nba"); return {"ok": False, "reasons": reasons}
    try: res = await asyncio.to_thread(orders.send_maker_no_bid, req["ticker"], req["price_c"], req["qty"], ctx["arming"])
    except Exception as ex:
        orders.audit("send_error", req=req, error=repr(ex), app="nba")
        return {"ok": False, "reasons": [f"send failed with an unknown state ({ex!r}). Do NOT retry: check the orders list / Kalshi first."], "unknown_state": True}
    return {"ok": res.get("ok", False), **res, "preview": stage["preview"]}

@app.post("/api/order/cancel")
async def order_cancel(request: Request):
    _guard(request); b = await request.json()
    if not isinstance(b, dict) or not isinstance(b.get("ticker"), str) or not isinstance(b.get("order_id"), str): raise HTTPException(400, "bad request")
    return await asyncio.to_thread(orders.cancel, b["ticker"], b["order_id"])

@app.post("/api/order/cancel_all")
async def order_cancel_all(request: Request):
    _guard(request); return await asyncio.to_thread(orders.cancel_all_totals)

_acct: dict = {}
@app.get("/api/orders")
async def orders_ep(request: Request, ticker: str | None = None):
    _guard(request, need_token=False); a = orders.arming()
    if not orders.account_read(): return {"connected": False, "mode": a["mode"], "orders": [], "position": None}
    c = _acct.get(ticker or "")
    if c and time.time() - c[0] < 2.5: return c[1]
    try:
        out = await asyncio.to_thread(orders.list_orders); out.update(connected=True, mode=a["mode"], position=None)
        if ticker and re.fullmatch(TICKER_RE, ticker): out["position"] = await asyncio.to_thread(orders.position, ticker)
    except Exception as ex: out = {"connected": False, "mode": a["mode"], "orders": [], "position": None, "error": repr(ex)[:200]}
    _acct[ticker or ""] = (time.time(), out); return out

import edges, pin as _pinmod
PINB = _pinmod.Board()                                           # Pinnacle totals (divergence ingestor board file, read-only)
import maker as _maker
_maker.register(app, S, get, find_event, PINB, _pinmod, calc, KALSHI, LEAGUE, SCOPE)         # /api/maker: the per-strike maker panel
@app.get("/api/edges")
async def edges_ep(gid: str, scope: str = "full", qty: int = 100):
    """Per-strike O/U edges. Market-only everywhere; plus house/historical for the NCAAB full game when the quant engine is up."""
    g = S["games"].get(gid); e = find_event(g, scope) if g and scope in SCOPE else None
    if not e: raise HTTPException(404, "unknown game or scope")
    qty = max(1, min(int(qty), 5000))
    import pin as _pin
    pfit = PINB.for_kalshi(e["teams"][0], e["teams"][1], e.get("start"), league="NBA" if LEAGUE == "nba" else "NCAA", period="num_0" if scope == "full" else "num_1") if e.get("teams") and e["teams"][0] else None
    out = {"scope": scope, "qty": qty, "market": edges.market_rows([r for r in e["rungs"] if r["strike"] is not None], qty, pfit), "engine": None,
           "pin": ({k: pfit[k] for k in ("mu", "sigma", "age_s", "board_age_s", "live", "pin_game", "n", "resid_pp")} if pfit else None)}
    if LEAGUE == "ncaab" and scope == "full" and await engine_up(): out["engine"] = await edges.engine_rows(http, ENGINE["url"], gid, qty)
    elif LEAGUE == "nba" and scope == "full" and getattr(app.state, "nba_ladder", None):
        try: out["engine"] = nba_quant.edges_shape(await app.state.nba_ladder(gid, qty), qty)
        except Exception as ex: out["engine"] = {"unavailable": repr(ex)[:120], "rows": {}}
    return out

if LEAGUE == "nba":                                                 # native NBA quant engine (house / historical comparable / pregame-line anchor / validation); NCAAB uses the :3751 engine
    import nba_quant
    def _full_rungs(gid):
        g = S["games"].get(gid); e = find_event(g, "full") if g else None
        return e, [r for r in (e or {}).get("rungs", []) if r["strike"] is not None]
    nba_quant.register(app, S, get, fetch_books, _full_rungs)

@app.get("/static/decision.js")
async def decision_js(): return FileResponse(HERE.parent / "momento-ncaab" / "web" / "decision.js", headers={"Cache-Control": "no-store"})   # one shared, tested module for both league apps

@app.get("/")
async def index(): return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})
app.mount("/static", StaticFiles(directory=WEB), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=CFG["port"], log_level="warning")
