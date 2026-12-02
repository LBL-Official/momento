"""ITM Pace Trade (hosted, READ-ONLY): live totals ladders, game state, pace vs market-implied pace, order book. Public GETs only (Kalshi market data, ESPN)."""
from __future__ import annotations
import asyncio, datetime as dt, difflib, math, os, re, sys, time
from pathlib import Path
import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

HERE = Path(__file__).parent
import calc                                            # shared fee math, book walking and the hard-gated order module
LEAGUE = os.environ.get("MOMENTO_LEAGUE", "nba").lower()
CFGS = {"nba": {"label": "NBA", "port": 3761, "espn": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard", "espn_params": None, "series": {"full": "KXNBATOTAL", "h1": "KXNBA1HTOTAL"}, "game": "KXNBAGAME",
                "per_len": 12.0, "reg_per": 4, "scope": {"full": {"len": 48.0, "per": 4, "half": False}, "h1": {"len": 24.0, "per": 2, "half": True}}},
        "ncaab": {"label": "NCAAB", "port": 3771, "espn": "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard", "espn_params": {"groups": 50, "limit": 400},
                  "series": {"full": "KXNCAAMBTOTAL", "h1": "KXNCAAMB1HTOTAL"}, "game": "KXNCAAMBGAME", "per_len": 20.0, "reg_per": 2,
                  "scope": {"full": {"len": 40.0, "per": 2, "half": False}, "h1": {"len": 20.0, "per": 1, "half": True}}}}
CFG = CFGS[LEAGUE]; SERIES = CFG["series"]; SCOPE = CFG["scope"]
TICKER_RE = r"KX%s(1H)?TOTAL-[A-Z0-9]+-[0-9]+" % ("NBA" if LEAGUE == "nba" else "NCAAMB")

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

async def _get(url, params=None):
    for attempt in range(3):
        r = await http.get(url, params=params)
        if r.status_code == 429 and attempt < 2:
            await asyncio.sleep(min(2.5, float(r.headers.get("Retry-After", 1)) + 0.2 * attempt)); continue
        r.raise_for_status(); return r.json()
import itm_guard
get = itm_guard.limit(_get)               # every Kalshi / ESPN request goes through the shared token bucket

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
        await asyncio.sleep(float(os.environ.get("ITM_MARKETS_S", "4")))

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
            cands = []
            for g in list(S["games"].values()):
                e = find_event(g, "full")
                if g["state"] == "in" and e: cands.append((g, e))
            cands.sort(key=lambda ge: (S["kx"].get(ge[0]["id"]) or {}).get("rx", 0))          # round robin: the stalest live game first
            tasks = [_kx_one(g, e) for g, e in cands[:int(os.environ.get("ITM_KX_N", "3"))]]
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

async def fetch_books(tickers, ttl=float(os.environ.get("ITM_BOOK_TTL", "4.0"))):
    now = time.time(); need = [t for t in tickers if t not in _books or now - _books[t][0] > ttl]
    for i in range(0, len(need), 40):                                  # ONE batched request per 40 tickers (the per-ticker endpoint cost 14 requests per ladder refresh)
        chunk = need[i:i + 40]
        try:
            r = await get(f"{KALSHI}/markets/orderbooks", [("tickers", t) for t in chunk]); tn = time.time()
            for ob in r.get("orderbooks", []):
                f = ob.get("orderbook_fp") or {}
                _books[ob["ticker"]] = (tn, {"yes": sorted(([float(p), float(q)] for p, q in f.get("yes_dollars") or []), reverse=True), "no": sorted(([float(p), float(q)] for p, q in f.get("no_dollars") or []), reverse=True)})
        except Exception as ex: S["book_err"] = repr(ex)[:200]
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
def _game_out_base(g):
    now = time.time(); kx = g.get("kx") or {}; sa = None
    if g.get("src") == "kalshi" and kx.get("updated_ts"): sa = now - kx["updated_ts"]
    elif g["state"] == "in": sa = now - g["espn_rx"] if g.get("espn_rx") else None
    return {**{k: g[k] for k in ("id", "key", "away", "home", "state", "period", "clock", "elapsed", "start", "detail", "src")}, "score_age_s": sa, "timeout": bool(kx.get("timeout")),
            "has": {s: bool(find_event(g, s)) for s in SERIES}, "n_full": len((find_event(g, "full") or {}).get("rungs", [])), "n_h1": len((find_event(g, "h1") or {}).get("rungs", []))}

def _pace_summary(g):
    """Per-game market pace spread for the sidebar: market-implied scoring rate minus the observed rate, in points per game length."""
    e = find_event(g, "full")
    if not e: return None
    rungs = [r for r in e["rungs"] if r["strike"] is not None]
    try: pb = pace_block(g, "full", rungs)
    except Exception: return None
    L = SCOPE["full"]["len"]; ir, orr = pb.get("implied_rate"), pb.get("obs_rate")
    return {"implied": pb.get("implied_total"), "gap_pts": pb.get("gap_pts"), "gap_perL": (ir - orr) * L if ir is not None and orr else None, "obs_rate": orr, "left": pb.get("left")}

def game_out(g):
    o = _game_out_base(g); o["pace"] = _pace_summary(g); return o

ENGINE = {"url": os.environ.get("ITM_ENGINE_URL", "http://127.0.0.1:3772/engine"), "up": False, "ts": 0.0}
async def engine_up():
    """NCAAB only: the quant engine (momento-ncaab :3751) hosts the house model, distributions, evidence and the demo bot; its views are embedded in the Quant and Bot tabs."""
    if LEAGUE != "ncaab": return False
    if time.time() - ENGINE["ts"] > 5:
        try: r = await http.get(ENGINE["url"] + "/api/state", timeout=1.5); ENGINE["up"] = r.status_code == 200
        except Exception: ENGINE["up"] = False
        ENGINE["ts"] = time.time()
    return ENGINE["up"]

@app.get("/api/state")
async def state():
    now = time.time(); gs = sorted((game_out(g) for g in S["games"].values() if find_event(g, "full") or find_event(g, "h1")), key=lambda g: ({"in": 0, "pre": 1, "post": 2}[g["state"]] if g["state"] in ("in", "pre", "post") else 3, g["start"] or ""))
    return {"now": now, "games": gs, "kalshi_age_s": now - S["kalshi_ts"] if S["kalshi_ts"] else None, "espn_age_s": now - S["espn_ts"] if S["espn_ts"] else None,
            "errors": {k: S[k] for k in ("kalshi_err", "espn_err", "kx_err") if S[k]}, "mode": "READ-ONLY", "league": CFG["label"], "scopes": SCOPE, "engine": {"url": ENGINE["url"], "up": await engine_up()} if LEAGUE == "ncaab" else {"url": "", "up": True, "native": True} if LEAGUE == "nba" else None}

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

import edges
PINB = None                                                      # no sportsbook data in the hosted build
@app.get("/api/edges")
async def edges_ep(gid: str, scope: str = "full", qty: int = 100):
    """Per-strike O/U edges. Market-only everywhere; plus house/historical for the NCAAB full game when the quant engine is up."""
    g = S["games"].get(gid); e = find_event(g, scope) if g and scope in SCOPE else None
    if not e: raise HTTPException(404, "unknown game or scope")
    qty = max(1, min(int(qty), 5000))
    pfit = None
    out = {"scope": scope, "qty": qty, "market": edges.market_rows([r for r in e["rungs"] if r["strike"] is not None], qty, pfit), "engine": None,
           "pin": None}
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
async def decision_js(): return FileResponse(WEB / "decision.js", headers={"Cache-Control": "no-store"})   # one shared, tested module for both league apps

@app.get("/quant")
async def quant_page(): return FileResponse(WEB / "quant.html", headers={"Cache-Control": "no-store"})

@app.get("/")
async def index(): return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})
app.mount("/static", StaticFiles(directory=WEB), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=CFG["port"], log_level="warning")
