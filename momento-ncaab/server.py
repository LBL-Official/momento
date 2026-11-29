"""MOMENTO NCAAB: live college-basketball total (over/under) ladder + ESPN game state + pace dashboard.
Read-only public GETs (Kalshi market data, ESPN scoreboard). Submits nothing. Serves web/ and an SSE stream."""
from __future__ import annotations
import asyncio, difflib, json, re, time, datetime as dt
from collections import deque
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx, os, math, collections
import calc, house, scalp, dists, orders, autobot, autoreport, lots, exits, pin
import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/scoreboard"
WEB = Path(__file__).parent / "web"
ET = ZoneInfo("America/New_York")
app = FastAPI(title="momento-ncaab")
PIN = pin.Board()                              # Pinnacle totals from the divergence ingestor's board file (read-only)
S = {"events": {}, "espn": {}, "kalshi_ts": 0.0, "espn_ts": 0.0, "kalshi_err": None, "espn_err": None,
     "hist": {}, "version": 0, "book_focus": {}}
http: httpx.AsyncClient | None = None

def norm(s: str) -> str:
    s = s.lower().replace("&", " and ").replace("'", "").replace(".", "")
    s = re.sub(r"\bst\b", "state", s); s = re.sub(r"\buconn\b", "connecticut", s)
    s = re.sub(r"\(.*?\)", lambda m: " " + m.group(0)[1:-1], s)
    return re.sub(r"[^a-z0-9 ]+", " ", s).split() and " ".join(re.sub(r"[^a-z0-9 ]+", " ", s).split())

def fnum(x):
    try: return float(x)
    except (TypeError, ValueError): return None

async def get(url, params=None):
    for attempt in range(3):
        r = await http.get(url, params=params)
        if r.status_code == 429 and attempt < 2:                     # rate limited: back off briefly instead of failing the caller
            await asyncio.sleep(min(2.5, float(r.headers.get("Retry-After", 1)) + 0.2 * attempt)); continue
        r.raise_for_status(); return r.json()

def parse_teams(rules: str):
    m = re.search(r"in the (.+?) vs\.? (.+?) men'?s college basketball game", rules or "")
    return (m.group(1).strip(), m.group(2).strip()) if m else (None, None)

async def poll_kalshi():
    while True:
        try:
            ms, cur = [], None
            while True:
                p = {"series_ticker": "KXNCAAMBTOTAL", "status": "open", "limit": 1000}
                if cur: p["cursor"] = cur
                r = await get(f"{KALSHI}/markets", p); ms += r["markets"]; cur = r.get("cursor")
                if not cur: break
            ev = {}
            for m in ms:
                e = ev.setdefault(m["event_ticker"], {"event": m["event_ticker"], "rungs": [], "start": m.get("occurrence_datetime") or m.get("expected_expiration_time")})
                if not e.get("teams"): e["teams"] = parse_teams(m.get("rules_primary"))
                e["rungs"].append({"ticker": m["ticker"], "strike": fnum(m.get("floor_strike")),
                    "yes_bid": fnum(m.get("yes_bid_dollars")), "yes_ask": fnum(m.get("yes_ask_dollars")),
                    "no_bid": fnum(m.get("no_bid_dollars")), "no_ask": fnum(m.get("no_ask_dollars")),
                    "yes_bid_sz": fnum(m.get("yes_bid_size_fp")), "yes_ask_sz": fnum(m.get("yes_ask_size_fp")),
                    "last": fnum(m.get("last_price_dollars")), "vol": fnum(m.get("volume_fp")), "vol24": fnum(m.get("volume_24h_fp")),
                    "oi": fnum(m.get("open_interest_fp")), "updated": m.get("updated_time"), "tick": fnum(((m.get("price_ranges") or [{}])[0]).get("step")), "mstatus": m.get("status")})
            for e in ev.values(): e["rungs"].sort(key=lambda r: r["strike"] or 0)
            S["events"], S["kalshi_ts"], S["kalshi_err"] = ev, time.time(), None
        except Exception as ex:
            S["kalshi_err"] = repr(ex)
        await asyncio.sleep(1)

S["kx"] = {}
_ms: dict = {}
def _kx_elapsed(d):
    p = d.get("period") or 0; rem = d.get("period_remaining_time") or ""
    try: mm, ss = rem.split(":"); rm = int(mm) + int(ss) / 60
    except Exception: return None
    if p <= 0: return None
    if p <= 2: return (p - 1) * 20 + (20 - rm), (rm if True else 0) + (20 if p == 1 else 0), p, rm
    return 40 + 5 * (p - 3) + (5 - rm), rm, p, rm

S["kx_swap"] = {}
def _apply_kx(out, learn=False):
    """The exchange's own live feed (Kalshi live_data, txodds) is read every ~1.5 s. When it is AHEAD of ESPN (later clock or higher score) it
    replaces ESPN's score/clock for pricing; both ages are kept so the screen can say which source it is showing."""
    now = time.time()
    for gid, k in list(S["kx"].items()):
        g = out.get(gid)
        if not g or now - k["rx"] > 20 or g["state"] != "in": continue
        d = dict(k["d"])
        e = _kx_elapsed(d)
        if e is None: continue
        el, left, p, rem = e
        kh, ka = d.get("home_points"), d.get("away_points")
        if learn and kh is not None and ka is not None:      # Kalshi's home/away label can differ from ESPN's: orient by matching scores, keep until clearly contradicted
            d0 = abs(kh - g["home"]["score"]) + abs(ka - g["away"]["score"]); d1 = abs(ka - g["home"]["score"]) + abs(kh - g["away"]["score"])
            if d1 + 3 < d0: S["kx_swap"][gid] = True
            elif d0 + 3 < d1: S["kx_swap"][gid] = False
        if S["kx_swap"].get(gid): d["home_points"], d["away_points"] = ka, kh
        ks = (d.get("home_points") or 0) + (d.get("away_points") or 0); es = g["home"]["score"] + g["away"]["score"]
        g["kx"] = {"elapsed": el, "left": left, "home": d.get("home_points"), "away": d.get("away_points"), "period": p, "clock": f"{int(rem)}:{int(round((rem-int(rem))*60)):02d}",
                   "updated_ts": d.get("last_updated_ts"), "score_ts": d.get("score_last_updated_ts"), "timeout": bool(d.get("last_event_is_timeout")),
                   "last_play": d.get("last_play"), "rx": k["rx"]}
        ahead = (g["elapsed"] is None) or el >= g["elapsed"] - 0.02 or ks > es
        g["src"] = "espn"
        if ahead and d.get("home_points") is not None and ks >= es:
            g["home"]["score"], g["away"]["score"] = int(d["home_points"]), int(d["away_points"])
            g["elapsed"], g["left"], g["period"] = el, left, p
            g["clock"] = g["kx"]["clock"]; g["src"] = "kalshi"
            g["detail"] = f"{g['clock']} - {'1st' if p == 1 else '2nd' if p == 2 else 'OT'}"

async def kx_loop():
    while True:
        try:
            tasks = []
            for ev in list(S["events"].values()):
                g = match(ev)
                if g and g["state"] == "in": tasks.append(_kx_one(ev, g))
            if tasks: await asyncio.gather(*tasks)
            _apply_kx(S["espn"])
        except Exception as ex:
            S["kx_err"] = repr(ex)
        await asyncio.sleep(1.5)

async def _kx_one(ev, g):
    try:
        gt = ev["event"].replace("KXNCAAMBTOTAL", "KXNCAAMBGAME")
        if gt not in _ms:
            r = await get(f"{KALSHI}/milestones", {"related_event_ticker": gt, "limit": 5})
            ms = r.get("milestones") or []
            _ms[gt] = ms[0]["id"] if ms else None
        if not _ms[gt]: return
        r = await get(f"{KALSHI}/live_data/milestone/{_ms[gt]}")
        S["kx"][g["id"]] = {"d": (r.get("live_data") or {}).get("details") or {}, "rx": time.time()}
    except Exception as ex:
        S["kx_err"] = repr(ex)

async def _stamp_last_play(games):
    """Age of the newest play ESPN has published per live game (the real data age: the scoreboard poll age says nothing about event age)."""
    async def one(g):
        try:
            d = await cached(_sum_cache, g["id"], 3, lambda: get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary", {"event": g["id"]}))
            pl = d.get("plays") or []
            wcs = [p.get("wallclock") for p in pl[-12:] if p.get("wallclock")]
            if wcs:
                g["last_play_wc"] = max(dt.datetime.fromisoformat(w.replace("Z", "+00:00")).timestamp() for w in wcs)
                g["last_play_text"] = (pl[-1].get("text") or "")[:60]
        except Exception: pass
    await asyncio.gather(*(one(g) for g in games))

def elapsed_left(status: dict):
    t = status.get("type", {}); st = t.get("state"); period = status.get("period") or 0
    clock = status.get("clock") or 0.0; mins = clock / 60.0
    if st == "pre": return 0.0, 40.0, st
    if st == "post": return None, 0.0, st
    if t.get("name") == "STATUS_HALFTIME": return 20.0, 20.0, st
    if period <= 2: el = (period - 1) * 20 + (20 - mins); return el, 40 - el, st
    return 40 + 5 * (period - 3) + (5 - mins), mins, st   # overtime: left = OT clock

async def poll_espn():
    while True:
        try:
            today = dt.datetime.now(ET).date()
            days = [today - dt.timedelta(days=1), today, today + dt.timedelta(days=1)]
            out = {}
            resps = await asyncio.gather(*(get(ESPN, {"groups": 50, "limit": 400, "dates": d.strftime("%Y%m%d")}) for d in days))      # three days in parallel, not one after another
            for r in resps:
                for ev in r.get("events", []):
                    c = ev["competitions"][0]; cs = {x["homeAway"]: x for x in c["competitors"]}
                    el, left, st = elapsed_left(ev["status"])
                    def side(x):
                        t = x["team"]; return {"id": t["id"], "name": t.get("location") or t["displayName"], "abbr": t.get("abbreviation"),
                            "display": t["displayName"], "score": int(x.get("score") or 0),
                            "rank": (x.get("curatedRank") or {}).get("current"), "logo": t.get("logo")}
                    out[ev["id"]] = {"id": ev["id"], "date": ev["date"], "home": side(cs["home"]), "away": side(cs["away"]),
                        "state": st, "detail": ev["status"]["type"].get("shortDetail"), "period": ev["status"].get("period"),
                        "clock": ev["status"].get("displayClock"), "elapsed": el, "left": left, "venue": (c.get("venue") or {}).get("fullName"),
                        "broadcast": ", ".join(b for x in c.get("broadcasts", []) for b in x.get("names", []))}
            for gid, g in out.items():                       # keep each game's last-play age across polls: it is refreshed by its own loop, so it never blanks and reloads game by game
                o = S["espn"].get(gid)
                if o and o.get("last_play_wc"): g["last_play_wc"], g["last_play_text"] = o["last_play_wc"], o.get("last_play_text")
            _apply_kx(out, learn=True)
            S["espn"], S["espn_ts"], S["espn_err"] = out, time.time(), None
        except Exception as ex:
            S["espn_err"] = repr(ex)
        await asyncio.sleep(2)

async def stamp_loop():
    """Refresh every live game's last-play age concurrently (cached summaries, 3 s) on its own clock; the scoreboard poll no longer waits for 12 summary fetches."""
    while True:
        try: await _stamp_last_play([g for g in list(S["espn"].values()) if g["state"] == "in"][:40])
        except Exception: pass
        await asyncio.sleep(1.5)

def keys(team: dict):
    return {norm(team["name"]), norm(team["display"]), norm(team["abbr"] or "")} - {""}

def team_score(k_name: str, team: dict):
    k = norm(k_name); best = 0.0
    for v in keys(team):
        if k == v: return 1.0
        if v.startswith(k + " ") or k.startswith(v + " "): best = max(best, 0.93)
        best = max(best, difflib.SequenceMatcher(None, k, v).ratio())
    return best

_mcache: dict = {}
def match(ev):
    """ESPN game for a Kalshi event. The expensive fuzzy search is cached 60 s per event; the game dict itself is always read fresh."""
    c = _mcache.get(ev["event"])
    if c and time.time() - c[0] < 60 and c[1] in S["espn"]: return S["espn"][c[1]]
    g = _match_uncached(ev)
    if g: _mcache[ev["event"]] = (time.time(), g["id"])
    return g

def _match_uncached(ev):
    a, b = ev["teams"]
    if not a: return None
    best, bs = None, 0.0
    for g in S["espn"].values():
        try: gd = dt.datetime.fromisoformat(g["date"].replace("Z", "+00:00")); ed = dt.datetime.fromisoformat(ev["start"].replace("Z", "+00:00"))
        except Exception: continue
        if abs((gd - ed).total_seconds()) > 20 * 3600: continue
        s = max(team_score(a, g["away"]) + team_score(b, g["home"]), team_score(a, g["home"]) + team_score(b, g["away"])) / 2
        if s > bs: best, bs = g, s
    return best if bs >= 0.8 else None

def snapshot():
    games, matched = [], set()
    for ev in S["events"].values():
        g = match(ev)
        row = {"event": ev["event"], "kalshi_teams": ev["teams"], "start": ev["start"], "rungs": ev["rungs"], "espn": g}
        if g:
            matched.add(g["id"]); pts = g["home"]["score"] + g["away"]["score"]
            h = S["hist"].setdefault(g["id"], deque(maxlen=900))
            if g["state"] == "in" and g["elapsed"] is not None and (not h or h[-1][1] != pts or abs(h[-1][0] - g["elapsed"]) >= 0.25):
                h.append((round(g["elapsed"], 3), pts, round(time.time(), 1)))
            row["hist"] = list(h)
        games.append(row)
    return {"games": games, "kalshi_age": time.time() - S["kalshi_ts"] if S["kalshi_ts"] else None,
            "espn_age": time.time() - S["espn_ts"] if S["espn_ts"] else None,
            "errors": {"kalshi": S["kalshi_err"], "espn": S["espn_err"]}, "now": time.time()}

@app.on_event("startup")
async def _start():
    global http
    http = httpx.AsyncClient(timeout=15, headers={"User-Agent": "momento-ncaab/0.1 (public data, read-only)"})
    asyncio.create_task(poll_kalshi()); asyncio.create_task(poll_espn()); asyncio.create_task(stamp_loop()); asyncio.create_task(logger_loop()); asyncio.create_task(kx_loop()); asyncio.create_task(auto_loop())

@app.get("/api/state")
async def state(): return snapshot()

@app.get("/api/stream")
async def stream():
    async def gen():
        last = None
        while True:
            snap = snapshot(); body = json.dumps({k: v for k, v in snap.items() if k not in ("now", "kalshi_age", "espn_age")})
            if body != last:
                last = body
            yield f"data: {json.dumps(snap)}\n\n"
            await asyncio.sleep(1)
    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@app.get("/api/book/{ticker}")
async def book(ticker: str):
    if not re.fullmatch(r"KXNCAAMBTOTAL-[A-Z0-9]+-[0-9]+", ticker): raise HTTPException(400, "bad ticker")
    r = await get(f"{KALSHI}/markets/{ticker}/orderbook")
    ob = r.get("orderbook_fp") or {}
    yes = sorted(([float(p), float(q)] for p, q in ob.get("yes_dollars") or []), reverse=True)   # YES bids, best first
    no = sorted(([float(p), float(q)] for p, q in ob.get("no_dollars") or []), reverse=True)     # NO bids, best first
    yb = yes[0][0] if yes else None; nb = no[0][0] if no else None
    ya = round(1 - nb, 4) if nb is not None else None; na = round(1 - yb, 4) if yb is not None else None
    mid = round((yb + ya) / 2, 4) if yb is not None and ya is not None else None
    # asks to buy YES = 1 - NO bid prices (the NO bids are resting liquidity to SELL YES / sell... shown as YES asks)
    _ev, _r = find_contract(ticker)
    return {"ticker": ticker, "strike": _r["strike"] if _r else None, "yes_bids": yes, "no_bids": no, "yes_asks": [[round(1 - p, 4), q] for p, q in no],
            "no_asks": [[round(1 - p, 4), q] for p, q in yes], "yes_bid": yb, "yes_ask": ya, "no_bid": nb, "no_ask": na,
            "mid": mid, "spread": round(ya - yb, 4) if mid is not None else None, "ts": time.time()}


# ----------------------------------------------------------------------------------------------- signals
import math, statistics as stt
HIST = json.loads((Path(__file__).parent / "hist" / "games.json").read_text()) if (Path(__file__).parent / "hist" / "games.json").exists() else []
for _r in HIST: _r["D"] = _r["s2"] - _r["f1"]; _r["am"] = abs(_r["hm"])

def _q(vals, qs):
    v = sorted(vals); return [v[min(len(v) - 1, int(len(v) * q))] for q in qs]
def _defs():
    inf = 1e9
    f1e = _q([r["f1"] for r in HIST], [1/3, 2/3]); ve = _q([r["vol1"] for r in HIST], [1/3, 2/3])
    pe = _q([r["pt"] for r in HIST if r["pt"]], [.2, .4, .6, .8])
    def mk(edges, fmt, lo=-inf, hi=inf):
        e = [lo] + edges + [hi]; return [(fmt(e[i], e[i+1]), e[i], e[i+1]) for i in range(len(e) - 1)]
    def rg(a, b):
        return (f"<{b:g}" if a <= -1e8 else f"{a:g}+" if b >= 1e8 else f"{a:g}–{b:g}")
    return {
     "am": ("Halftime margin", [("0–3", 0, 4), ("4–6", 4, 7), ("7–9", 7, 10), ("10–12", 10, 13), ("13+", 13, inf)]),
     "pt": ("Pregame closing total", mk(pe, rg)),
     "vol1": ("1H path volatility", [(l.replace("<", "low <").replace("+", "+ high"), a, b) if False else (l, a, b) for l, a, b in mk(ve, rg)]),
     "lc1": ("1H lead changes", [("0–1", 0, 2), ("2–3", 2, 4), ("4–5", 4, 6), ("6+", 6, inf)]),
     "f1": ("1H total points", mk(f1e, rg))}
DEFS = _defs() if HIST else {}

def _ols(rows, xs):
    n = len(xs) + 1; A = [[0.0] * n for _ in range(n)]; b = [0.0] * n
    for r in rows:
        x = [1.0] + [r[k] for k in xs]; y = r["D"]
        for i in range(n):
            b[i] += x[i] * y
            for j in range(n): A[i][j] += x[i] * x[j]
    for i in range(n):  # gauss
        p = max(range(i, n), key=lambda k: abs(A[k][i])); A[i], A[p] = A[p], A[i]; b[i], b[p] = b[p], b[i]
        for k in range(i + 1, n):
            f = A[k][i] / A[i][i]
            for j in range(i, n): A[k][j] -= f * A[i][j]
            b[k] -= f * b[i]
    c = [0.0] * n
    for i in reversed(range(n)): c[i] = (b[i] - sum(A[i][j] * c[j] for j in range(i + 1, n))) / A[i][i]
    res = [r["D"] - c[0] - sum(c[i + 1] * r[k] for i, k in enumerate(xs)) for r in rows]
    return c, stt.pstdev(res)
if HIST:
    MODEL_F = _ols(HIST, ["f1"]); _pt = [r for r in HIST if r["pt"]]; MODEL_FP = _ols(_pt, ["f1", "pt"])
    _s = lambda k: sum(r[k] for r in HIST)
    SHARE = {"3pa": (_s("h2_3pa") + _s("a2_3pa")) / (_s("h1_3pa") + _s("a1_3pa") + _s("h2_3pa") + _s("a2_3pa")),
             "fta": (_s("h2_fta") + _s("a2_fta")) / (_s("h1_fta") + _s("a1_fta") + _s("h2_fta") + _s("a2_fta")),
             "pf": (_s("h2_pf") + _s("a2_pf")) / (_s("h1_pf") + _s("a1_pf") + _s("h2_pf") + _s("a2_pf"))}
    _f7 = [r[f"{s}2_f7"] for r in HIST for s in "ha" if r[f"{s}2_f7"] is not None]; _f10 = [r[f"{s}2_f10"] for r in HIST for s in "ha" if r[f"{s}2_f10"] is not None]
    BONUS = {"f7_med_min": stt.median(_f7) / 60, "f7_share": len(_f7) / (2 * len(HIST)), "f10_med_min": stt.median(_f10) / 60, "f10_share": len(_f10) / (2 * len(HIST))}

def bidx(key, x):
    if x is None: return None
    for i, (_, lo, hi) in enumerate(DEFS[key][1]):
        if lo <= x < hi: return i
    return None

@app.get("/api/hist")
async def hist():
    dims = []
    for k, (title, bs) in DEFS.items():
        bl = []
        for lab, lo, hi in bs:
            D = sorted(r["D"] for r in HIST if r.get(k) is not None and lo <= r[k] < hi)
            bl.append({"label": lab, "n": len(D), "D": D})
        dims.append({"key": k, "title": title, "buckets": bl, "note": "2025-26 only" if k == "pt" else "2024-26"})
    return {"dims": dims, "n": len(HIST), "model_f": {"c": MODEL_F[0], "sd": MODEL_F[1]}, "model_fp": {"c": MODEL_FP[0], "sd": MODEL_FP[1], "n": len(_pt)},
            "share": SHARE, "bonus": BONUS, "mean_D": stt.mean(r["D"] for r in HIST), "scope": "P5-vs-P5 games, 2024-25 + 2025-26 (local ESPN archive)"}

_sum_cache, _team_cache = {}, {}
async def cached(cache, key, ttl, fn):
    v = cache.get(key)
    if v and time.time() - v[0] < ttl: return v[1]
    val = await fn(); cache[key] = (time.time(), val); return val

def flat_stats(o, out):
    if isinstance(o, dict):
        if "name" in o and "value" in o and isinstance(o["value"], (int, float)): out.setdefault(o["name"], o["value"])
        for v in o.values(): flat_stats(v, out)
    elif isinstance(o, list):
        for v in o: flat_stats(v, out)
    return out

async def team_season(tid):
    async def f():
        d = await get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/teams/{tid}/statistics")
        s = flat_stats(d, {}); g = s.get("gamesPlayed") or 0
        return {"gp": g, "ppg": s.get("avgPoints"), "tpa": s.get("avgThreePointFieldGoalsAttempted"), "tp_pct": s.get("threePointFieldGoalPct"),
                "fta": s.get("avgFreeThrowsAttempted"), "ft_pct": s.get("freeThrowPct"), "pf": s.get("avgFouls"), "fga": s.get("avgFieldGoalsAttempted")}
    try: return await cached(_team_cache, tid, 600, f)
    except Exception: return None

def live_facts(d, hid, aid):
    rows, seen = [], set()
    for i, p in enumerate(d.get("plays") or []):
        if p["id"] in seen: continue
        seen.add(p["id"]); t = (p.get("team") or {}).get("id")
        rows.append(dict(i=i, wc=p.get("wallclock"), txt=p.get("text"), per=p["period"]["number"], clk=_clk(p["clock"]["displayValue"]), type=p["type"]["text"], hs=int(p["homeScore"]), as_=int(p["awayScore"]),
                         side="h" if t == hid else "a" if t == aid else None, sv=1 if p.get("scoringPlay") else 0, pa=p.get("pointsAttempted") or 0))
    rows.sort(key=lambda r: (r["per"], -r["clk"], r["i"]))
    grp = {}
    for r in rows: grp.setdefault((r["per"], r["clk"]), []).append(r)
    for v in grp.values():
        h, a = max(x["hs"] for x in v), max(x["as_"] for x in v)
        for x in v: x["hs"], x["as_"] = h, a
    p1 = [r for r in rows if r["per"] == 1]; p2 = [r for r in rows if r["per"] == 2]
    out = {"ok": False}
    if not p1: return out
    half_done = bool(p2) or any(r["type"] == "End Period" and r["per"] == 1 for r in p1)
    h1, a1 = p1[-1]["hs"], p1[-1]["as_"]
    ms = []
    for m in range(0, 21):
        b = (0, 0)
        for r in p1:
            if 1200 - r["clk"] <= m * 60: b = (r["hs"], r["as_"])
            else: break
        ms.append(b[0] - b[1])
    diffs = [ms[i + 1] - ms[i] for i in range(20)]; lead, lc = 0, 0
    for r in p1:
        s = (r["hs"] > r["as_"]) - (r["hs"] < r["as_"])
        if s:
            if lead and s != lead: lc += 1
            lead = s
    out.update(ok=True, half_done=half_done, f1=h1 + a1, hm=h1 - a1, am=abs(h1 - a1), lc1=lc, vol1=round(stt.pstdev(diffs), 3), maxlead1=max(abs(x) for x in ms))
    for pk in d.get("pickcenter") or []:
        if pk.get("overUnder"): out["pt"] = float(pk["overUnder"]); break
    def half(ps, side):
        q = [r for r in ps if r["side"] == side]; fl = [r["clk"] for r in q if r["type"] == "PersonalFoul"]
        return {"tpa": sum(1 for r in q if r["pa"] == 3), "tpm": sum(1 for r in q if r["pa"] == 3 and r["sv"] == 1),
                "fta": sum(1 for r in q if r["type"] == "MadeFreeThrow"), "ftm": sum(1 for r in q if r["type"] == "MadeFreeThrow" and r["sv"] == 1),
                "pf": len(fl), "f7": fl[6] / 60 if len(fl) >= 7 else None, "f10": fl[9] / 60 if len(fl) >= 10 else None}
    out["half"] = {s: {"h1": half(p1, s), "h2": half(p2, s)} for s in ("h", "a")}
    out["cur"] = {k: bidx(k, out.get(k)) for k in DEFS}
    lp = rows[-1]; out["last_play"] = {"text": lp["txt"], "period": lp["per"], "clock": lp["clk"], "wallclock": lp["wc"], "type": lp["type"]}
    out["events"] = [{"type": r["type"], "per": r["per"], "clk": r["clk"], "wc": r["wc"]} for r in rows[-80:] if "TimeOut" in r["type"] or r["type"] == "MadeFreeThrow" or "Foul" in r["type"]][-40:]
    out["bonus"] = {sd: {"h2_pf": sum(1 for r in p2 if r["side"] == sd and r["type"] == "PersonalFoul")} for sd in ("h", "a")}
    return out

def _clk(s):
    s = str(s)
    if ":" in s: a, b = s.split(":"); return int(a) * 60 + float(b)
    return float(s)

@app.get("/api/live/{gid}")
async def live(gid: str):
    g = S["espn"].get(gid)
    if not g: raise HTTPException(404, "unknown game")
    d = await cached(_sum_cache, gid, 3, lambda: get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary", {"event": gid}))
    f = live_facts(d, g["home"]["id"], g["away"]["id"])
    if f.get("ok"):
        cur = f["cur"]; mi, fi = cur.get("am"), cur.get("f1")
        f["joint_mf"] = sorted(r["D"] for r in HIST if bidx("am", r["am"]) == mi and bidx("f1", r["f1"]) == fi) if mi is not None else []
        f["joint_all"] = sorted(r["D"] for r in HIST if all(bidx(k, r.get(k)) == cur.get(k) for k in ("am", "f1", "vol1", "lc1")))
    ts = {}
    for side in ("home", "away"):
        ts[side] = await team_season(g[side]["id"])
    f["season"] = ts
    return f


# ----------------------------------------------------------------------------------------------- position card
LOGDIR = Path.home() / "MomentoArchive" / "momento-ncaab" / "ladder"
_resid: dict = {}      # (side, clock bucket, spread bucket) -> [(ts, d_cents)]
_last_log: dict = {}
def _bucket(clock_left, spread):
    cb = int(clock_left // 5) if clock_left is not None else -1
    sb = 0 if spread is None else 1 if spread <= .02 else 2 if spread <= .05 else 3
    return cb, sb

async def logger_loop():
    """Archive live-game ladder snapshots (for later replay) and neighbor residuals (for the sigma-in-cents baseline). Read-only."""
    LOGDIR.mkdir(parents=True, exist_ok=True)
    while True:
        await asyncio.sleep(2)
        try:
            now = time.time()
            if now - S["kalshi_ts"] > 10: continue
            for ev in S["events"].values():
                g = match(ev)
                if not g or g["state"] != "in": continue
                snap = {"ts": round(now, 2), "event": ev["event"], "gid": g["id"], "period": g["period"], "clock": g["clock"], "elapsed": g["elapsed"],
                        "home": g["home"]["score"], "away": g["away"]["score"], "espn_age": round(now - S["espn_ts"], 2),
                        "rungs": [[r["ticker"], r["strike"], r["yes_bid"], r["yes_ask"], r["no_bid"], r["no_ask"], r["yes_bid_sz"], r["yes_ask_sz"], r["updated"]] for r in ev["rungs"]]}
                with open(LOGDIR / (dt.datetime.utcnow().strftime("%Y-%m-%d") + ".jsonl"), "a") as f: f.write(json.dumps(snap) + "\n")
                left = g["left"]
                await asyncio.to_thread(scalp.observe, now, left, ev["rungs"])
                for r in ev["rungs"]:
                    if now - _last_log.get(r["ticker"], 0) < 5: continue
                    d = calc.dislocation(ev["rungs"], r["ticker"])
                    if d.get("bid_c") is None: continue
                    nb, na = r.get("no_bid"), (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
                    k = _bucket(left, (na - nb) if na is not None and nb is not None else None)
                    _resid.setdefault(("bid",) + k, []).append((now, d["bid_c"])); _resid.setdefault(("ask",) + k, []).append((now, d["ask_c"]))
                    _last_log[r["ticker"]] = now
        except Exception as ex:
            S["log_err"] = repr(ex)

def zscore(side, left, spread, d_c, now):
    k = (side,) + _bucket(left, spread); xs = [v for t, v in _resid.get(k, []) if now - t > 30]
    if d_c is None or len(xs) < 30: return {"z": None, "n": len(xs), "reason": "baseline needs >=30 earlier samples in this clock/spread bucket"}
    mu = sum(xs) / len(xs); sd = (sum((x - mu) ** 2 for x in xs) / (len(xs) - 1)) ** .5
    return {"z": (d_c - mu) / sd if sd > 1e-9 else None, "n": len(xs), "center_c": mu, "scale_c": sd, "reason": None if sd > 1e-9 else "undefined scale"}

def find_contract(ticker):
    for ev in S["events"].values():
        for r in ev["rungs"]:
            if r["ticker"] == ticker: return ev, r
    return None, None

@app.get("/api/card/{ticker}")
async def card(ticker: str, gid: str, strike: float | None = None, qty: float = 0, avg: float | None = None, orders: str = ""):
    if not re.fullmatch(r"KXNCAAMBTOTAL-[A-Z0-9]+-[0-9]+", ticker): raise HTTPException(400, "bad ticker")
    now = time.time(); ev, rung = find_contract(ticker)
    ident = {"ticker": ticker, "side": "NO", "gid": gid, "ok": True, "reason": None}
    if not rung: ident.update(ok=False, reason="ticker no longer listed")
    else:
        g = match(ev); ident["strike"] = rung["strike"]; ident["event"] = ev["event"]
        if not g or g["id"] != gid: ident.update(ok=False, reason=f"ticker belongs to a different game ({g['id'] if g else 'unmatched'})")
        elif strike is not None and abs(strike - rung["strike"]) > 1e-9: ident.update(ok=False, reason=f"strike mismatch: selected {strike}, exchange {rung['strike']}")
    if not ident["ok"]: return {"identity": ident}
    r = await get(f"{KALSHI}/markets/{ticker}/orderbook"); ob = r.get("orderbook_fp") or {}
    book_ts = time.time()
    nob = sorted(([float(p), float(q)] for p, q in ob.get("no_dollars") or []), reverse=True)
    yb = sorted(([float(p), float(q)] for p, q in ob.get("yes_dollars") or []), reverse=True)
    K = rung["strike"]; e = g
    S_ = e["home"]["score"] + e["away"]["score"]; period = e.get("period") or 0
    live = e["state"] == "in"; m = e["left"] if (live and period <= 2) else (40.0 if e["state"] == "pre" else 0.0)
    pt = None
    try:
        d = await cached(_sum_cache, gid, 3, lambda: get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary", {"event": gid}))
        for pk in d.get("pickcenter") or []:
            if pk.get("overUnder"): pt = float(pk["overUnder"]); break
        plays = d.get("plays") or []
        lp = plays[-1] if plays else None
        last_play = {"text": lp.get("text"), "wallclock": lp.get("wallclock"), "clock": lp["clock"]["displayValue"], "period": lp["period"]["number"]} if lp else None
    except Exception: last_play = None
    sc = calc.scoring(K, S_, m, period)
    hz = house.forecast(S_, m, e["home"]["score"] - e["away"]["score"], pt, [K]) if live and period <= 2 and 0 < m < 40 else {"ok": False, "reason": "house model needs live regulation (2 to 40 min played)"}
    if hz.get("ok"): sc["r_house"] = hz["r_house"]; sc["gap"] = sc["r_required"] - hz["r_house"]; sc["gap_pts"] = sc["points_needed_over"] - hz["E_R_reg"]; sc["house_per40"] = hz["r_house"] * 40
    disl = calc.dislocation(ev["rungs"], ticker)
    na = (1 - rung["yes_bid"]) if rung.get("yes_bid") is not None else None; nb = rung.get("no_bid")
    spread = (na - nb) if na is not None and nb is not None else None
    if disl.get("fair") is not None:
        disl["z_bid"] = zscore("bid", e["left"], spread, disl["bid_c"], now); disl["z_ask"] = zscore("ask", e["left"], spread, disl["ask_c"], now)
        ages = {}
        for t in (disl.get("below"), disl.get("above")):
            rr = next((x for x in ev["rungs"] if x["ticker"] == t), None)
            if rr and rr.get("updated"):
                try: ages[t] = now - dt.datetime.fromisoformat(rr["updated"].replace("Z", "+00:00")).timestamp()
                except Exception: pass
        disl["neighbor_ages_s"] = ages; disl["ladder_age_s"] = now - S["kalshi_ts"]
        if disl["ladder_age_s"] > 10: disl = {"fair": None, "reason": "ladder quotes stale (>10 s)"}
    out = {"identity": ident, "score": {"home": e["home"]["score"], "away": e["away"]["score"], "clock": e["clock"], "period": period, "state": e["state"], "elapsed": e["elapsed"], "left": e["left"]},
           "scoring": sc, "house": hz, "neighbor": disl, "bid_ladder_no": nob[:25], "yes_bids": yb[:10],
           "quote": {"no_bid": nb, "no_ask": na, "spread": spread}, "pt": pt,
           "timestamps": {"now": now, "espn_poll_age_s": now - S["espn_ts"] if S["espn_ts"] else None, "kalshi_poll_age_s": now - S["kalshi_ts"], "book_ts": book_ts, "last_play": last_play,
                          "last_play_age_s": None}}
    if last_play and last_play.get("wallclock"):
        try: out["timestamps"]["last_play_age_s"] = now - dt.datetime.fromisoformat(last_play["wallclock"].replace("Z", "+00:00")).timestamp()
        except Exception: pass
    # open orders are kept SEPARATE from held inventory
    ords = []
    for part in [x for x in orders.split(",") if "@" in x]:
        try: q_, p_ = part.split("@"); ords.append({"qty": float(q_), "price": float(p_) / 100})
        except ValueError: pass
    out["orders"] = ords
    if qty > 0:
        sizes = [100, 400, 800]
        out["trims"] = calc.trim_table([tuple(x) for x in nob], sizes, qty)
        out["position"] = {"qty": qty, "avg": avg, "cost": qty * avg if avg is not None else None,
                           "win_net": qty - qty * avg if avg is not None else None, "lose_net": -qty * avg if avg is not None else None}
        ph = hz["strikes"][K]["p_under"] if hz.get("ok") else None
        if avg is not None:
            out["decision"] = calc.decision(qty, qty * avg, ph, [tuple(x) for x in nob])
            out["ev_settle_c"] = calc.ev_settle_cents(ph, qty * avg, qty); out["target_c"] = 1.25
    out["scalp"] = {"available": False, "reason": "no replay evidence yet: scalp fill/exit economics need archived order-book tape for NCAAB totals; the recorder started with this build (ladder snapshots)"}
    return out

@app.get("/api/house_backtest")
async def house_bt(): return house.backtest()


# ----------------------------------------------------------------------------------------------- decision ladder
_books: dict = {}; _dbooks: dict = {}
async def fetch_books(tickers, base=None):
    """Batch order books (cached 2 s). Returns ticker -> {yes:[(p,q)], no:[(p,q)]} best-first. base=None: production; pass orders.api_base() for the demo exchange."""
    base = base or KALSHI; cache = _books if base == KALSHI else _dbooks
    now = time.time(); need = [t for t in tickers if t not in cache or now - cache[t][0] > 2]
    for i in range(0, len(need), 40):
        chunk = need[i:i + 40]
        try:
            r = await get(f"{base}/markets/orderbooks", [("tickers", t) for t in chunk])
            for ob in r.get("orderbooks", []):
                f = ob.get("orderbook_fp") or {}
                cache[ob["ticker"]] = (now, {"yes": sorted(([float(p), float(q)] for p, q in f.get("yes_dollars") or []), reverse=True),
                                              "no": sorted(([float(p), float(q)] for p, q in f.get("no_dollars") or []), reverse=True)})
        except Exception as ex:
            S["book_err"] = repr(ex)
    return {t: cache[t][1] for t in tickers if t in cache}

def sd_if_supported(d):
    w68 = (d.q(.84) - d.q(.16)) / 2
    sym = abs((d.q(.84) - d.q(.5)) - (d.q(.5) - d.q(.16))) <= 0.25 * w68
    return d.sd if sym and d.ess >= 200 else None

@app.get("/api/ladder/{gid}")
async def ladder(gid: str, qty: float = 100, event: str | None = None, held: str | None = None, hqty: float = 0):
    g = S["espn"].get(gid)
    if not g: raise HTTPException(404, "unknown game")
    now = time.time()
    evs = [e for e in S["events"].values() if (m_ := match(e)) and m_["id"] == gid and (event is None or e["event"] == event)]
    if not evs: return {"ok": False, "reason": "no Kalshi totals ladder for this game"}
    ev = max(evs, key=lambda e: len(e["rungs"])); rungs = ev["rungs"]
    S_ = g["home"]["score"] + g["away"]["score"]; period = g.get("period") or 0; live = g["state"] == "in"
    m = g["left"] if (live and period <= 2) else (40.0 if g["state"] == "pre" else 0.0); el = g["elapsed"]
    margin = g["home"]["score"] - g["away"]["score"]; pt = None
    try:
        d = await cached(_sum_cache, gid, 3, lambda: get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary", {"event": gid}))
        for pk in d.get("pickcenter") or []:
            if pk.get("overUnder"): pt = float(pk["overUnder"]); break
    except Exception: pass
    dist = (await asyncio.to_thread(house.distribution, S_, m, margin, pt)) if live and period <= 2 and 0 < m < 40 else None
    r_obs = S_ / el if (live and el and el > 0 and period <= 2) else None
    hist_p, hist_ess, hist_n = None, None, None
    if dist and 2 <= el <= 39:
        jj = int(min(39, max(2, round(el)))); cur0 = {"margin": margin, "pt": pt}
        hc_o, hist_p, _ = await asyncio.to_thread(dists.curve, jj, S_, cur0, ["margin", "pt"] if pt else ["margin"]); hist_ess, hist_n = hc_o["ess"], hc_o["n"]
    r_house = (dist.E_R_reg / m) if dist else None
    cand = [r for r in rungs if r["strike"] is not None and ((r.get("yes_bid") or 0) > 0 or (r.get("no_bid") or 0) > 0)]
    cand.sort(key=lambda r: r["strike"])
    books = await fetch_books([r["ticker"] for r in cand][:60])
    curve = calc.market_curve(rungs)
    mq = {"q16": calc.curve_quantile(curve, .16), "q50": calc.curve_quantile(curve, .5), "q84": calc.curve_quantile(curve, .84)}
    msum = calc.spread_summary(mq["q16"], mq["q50"], mq["q84"]); msum["sd"] = None
    hsum = None; shift = None; ratio = None
    pfit = PIN.for_kalshi(ev["teams"][0], ev["teams"][1], ev.get("start")) if ev.get("teams") and ev["teams"][0] else None
    if dist:
        hq = {"q16": dist.q(.16), "q50": dist.q(.5), "q84": dist.q(.84)}; hsum = {**hq, "w68": (hq["q84"] - hq["q16"]) / 2, "mean": dist.mean, "sd": sd_if_supported(dist),
              "sd_note": None if sd_if_supported(dist) else "not shown: skewed / OT tail or small effective sample", "p_ot": dist.p_ot, "ess": dist.ess}
        if msum.get("w68"): shift = msum["median"] - hq["q50"]; ratio = msum["w68"] / hsum["w68"] if hsum["w68"] else None
    rows = []; prev = None
    for r in cand:
        K = r["strike"]; fl = math.floor(K); ht = calc.hurdle_text(K, S_, m if m > 0 else 0, period if live else 1)
        bk = books.get(r["ticker"]); asks = calc.no_ask_levels(bk["yes"]) if bk else []
        bc = calc.buy_cost(asks, qty) if asks else None
        crossed = ht["state"] == "CROSSED"
        p_h = 0.0 if crossed else (dist.p_le(fl) if dist else None)
        nf = calc.neighbor_fair(rungs, r["ticker"])["p"]
        row = {"ticker": r["ticker"], "strike": K, "floor": fl, "hurdle": ht, "r_required": ht.get("r_required"),
               "g_observed": (ht["r_required"] - r_obs) if ht.get("r_required") is not None and r_obs is not None else None,
               "g_house": (ht["r_required"] - r_house) if ht.get("r_required") is not None and r_house is not None else None,
               "p_house": p_h, "p_market_excl": nf, "no_bid": r.get("no_bid"), "no_ask_top": (asks[0][0] if asks else None),
               "buy": bc, "no_bid_sz": r.get("yes_ask_sz"), "no_ask_sz": r.get("yes_bid_sz"), "depth_ok": bool(bc and bc["depth_ok"]), "cost_c": bc["cost_c"] if bc else None, "crossed": crossed}
        if crossed: row["cost_c"] = None
        row["edge_c"] = calc.edge_c(p_h, row["cost_c"]) if row["depth_ok"] else None
        row["p_hist"] = (0.0 if crossed else hist_p(fl)) if hist_p else None
        row["edge_hist_c"] = calc.edge_c(row["p_hist"], row["cost_c"]) if row["depth_ok"] else None
        if pfit:                                                    # Pinnacle de-vigged fair P(under) at this strike, the edge vs the all-in cost and the highest maker bid that still clears fee + 1c
            row["p_pin"] = 0.0 if crossed else pin.p_under(pfit, K); row["edge_pin_c"] = calc.edge_c(row["p_pin"], row["cost_c"]) if row["depth_ok"] else None
            row["pin_bid_c"] = pin.max_maker_bid_c(row["p_pin"], qty) if not crossed else None
        row["breakeven_p"] = row["cost_c"] / 100 if row["cost_c"] is not None else None
        row["need_p_125"] = (row["cost_c"] + 1.25) / 100 if row["cost_c"] is not None else None
        row["exit"] = calc.exit_capacity([tuple(x) for x in bk["no"]], qty, 1) if bk else None          # displayed exit depth within 1c of the best bid, at the intended size
        row["edge_usd"] = row["edge_c"] * (bc["filled"] if bc else 0) / 100 if row["edge_c"] is not None else None
        row["roc"] = row["edge_c"] / row["cost_c"] if row["edge_c"] is not None and row["cost_c"] else None
        row["mkt_gap_c"] = 100 * (p_h - nf) if p_h is not None and nf is not None else None   # house under minus neighbor-implied under
        if dist and shift is not None and ratio:
            pc = dist.p_le(fl - shift); pw = dist.p_le(hq["q50"] + (fl - msum["median"]) / ratio)
            row["why"] = {"center_c": 100 * (pc - p_h), "width_c": 100 * (pw - pc), "local_c": (100 * (nf - pw)) if nf is not None else None}
        # upgrade vs the next lower strike with a usable ask (adjacent row) and any pair via /api/upgrade
        if prev and row["depth_ok"] and prev["depth_ok"] and p_h is not None and prev["p_house"] is not None:
            row["upgrade"] = calc.upgrade(prev["strike"], K, prev["p_house"], p_h, calc.no_ask_levels(books[prev["ticker"]]["yes"]), asks, qty)
        # scalp view: maker bid conditional on fill + quote dynamics (cents)
        nb, na = r.get("no_bid"), (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
        spr = (na - nb) if nb is not None and na is not None else None
        sc = {"bid_c": nb * 100 if nb is not None else None, "bid_ask_spread_c": spr * 100 if spr is not None else None,
              "maker_fee_c": 100 * calc.fee(qty, nb, True) / qty if nb is not None else None,
              "bid_vs_neighbor_c": 100 * (nb - nf) if nb is not None and nf is not None else None}
        sc["settle_edge_if_filled_c"] = (100 * p_h - 100 * nb - sc["maker_fee_c"]) if p_h is not None and nb is not None else None
        sc["dyn"] = {h: scalp.now_state(r["ticker"], h, g["left"], (nb + na) / 2 if spr is not None else None, spr, now) for h in scalp.HORIZONS}
        row["scalp"] = sc; rows.append(row)
        if row["depth_ok"] and not crossed: prev = row
    sw = None
    if held and hqty > 0:
        hr = next((r for r in rows if r["ticker"] == held), None); hb = books.get(held) if hr else None
        if hr and hb and hr["p_house"] is not None:
            sell = calc.walk_bids([tuple(x) for x in hb["no"]], hqty, hqty)
            sw = {"held": held, "strike": hr["strike"], "qty": hqty, "sell_net": sell["net"], "sell_executable": sell["executable"], "full_depth": sell["executable"] >= hqty}
            for r in rows:
                if r["ticker"] == held or not r["depth_ok"] or r["p_house"] is None or not sw["full_depth"]: continue
                bcq = calc.buy_cost([(p_, q_) for p_, q_ in calc.no_ask_levels(books[r["ticker"]]["yes"])], hqty)
                if not bcq["depth_ok"]: continue
                total = bcq["gross"] + bcq["fees"]
                r["switch"] = {"buy_total": total, "sell_net": sell["net"], "cash_cost": total - sell["net"], "value_change": hqty * (r["p_house"] - hr["p_house"]) - (total - sell["net"]),
                               "value_change_hist": (hqty * (r["p_hist"] - hr["p_hist"]) - (total - sell["net"])) if r.get("p_hist") is not None and hr.get("p_hist") is not None else None}
    ok_rows = [r for r in rows if r["edge_c"] is not None]
    best = max(ok_rows, key=lambda r: r["edge_c"]) if ok_rows else None
    gaps = [r for r in rows if r["g_observed"] is not None]
    raw_gap = max(gaps, key=lambda r: r["g_observed"]) if gaps else None
    # center / width / local diagnosis
    diag = None
    wy = [r["why"] for r in rows if r.get("why") and r["why"]["local_c"] is not None]
    if wy:
        mc = sum(abs(w["center_c"]) for w in wy) / len(wy); mw = sum(abs(w["width_c"]) for w in wy) / len(wy)
        loc = sorted(((abs(r["why"]["local_c"]), r["strike"]) for r in rows if r.get("why") and r["why"]["local_c"] is not None), reverse=True)
        if loc and loc[0][0] >= 3 and loc[0][0] >= 2 * (loc[1][0] if len(loc) > 1 else 0): diag = {"main": "one local strike", "strike": loc[0][1], "cents": loc[0][0]}
        else: diag = {"main": "center" if mc >= mw else "width", "mean_center_c": mc, "mean_width_c": mw}
    elif msum.get("w68") is None: diag = {"main": None, "note": "insufficient ladder coverage for market median / width"}
    return {"ok": True, "gid": gid, "event": ev["event"], "qty": qty, "ts": now, "ladder_age_s": now - S["kalshi_ts"], "S": S_, "m": m if m > 0 else 0, "period": period, "state": g["state"],
            "r_observed": r_obs, "r_house_reg": r_house, "pt": pt, "house": hsum, "market": msum, "shift_pts": shift, "width_ratio": ratio, "diagnosis": diag,
            "house_source": "house-v0 (exploratory; empirical, pregame-anchored regression; not calibrated vs market)" if dist else None,
            "house_unavailable": None if dist else "house needs live regulation play (2-40 min elapsed)", "rows": rows,
            "switch": sw, "hist_ess": hist_ess, "hist_n": hist_n, "best_hold": best["strike"] if best else None, "biggest_raw_gap": raw_gap["strike"] if raw_gap else None,
            "all_negative": bool(ok_rows) and all(r["edge_c"] < 0 for r in ok_rows), "target_c": 1.25,
            "pin": ({k: pfit[k] for k in ("mu", "sigma", "age_s", "board_age_s", "live", "pin_game", "n", "resid_pp")} if pfit else None), "pin_unavailable": None if pfit else "no Pinnacle total for this game (not on the board, or board stale)",
            "scalp_unavailable": ["pre-resting vs reactive order comparison (queue, latency, partial fills, exit depth)", "fill probability", "15/30/60 s executable exits", "matched-control test"]}


# ----------------------------------------------------------------------------------------------- third distribution
def _prep_rows(d, hid, aid):
    rows, seen = [], set()
    for i, p in enumerate(d.get("plays") or []):
        if p["id"] in seen: continue
        seen.add(p["id"]); t = (p.get("team") or {}).get("id")
        rows.append(dict(i=i, per=p["period"]["number"], clk=_clk(p["clock"]["displayValue"]), hs=int(p["homeScore"]), as_=int(p["awayScore"])))
    rows.sort(key=lambda r: (r["per"], -r["clk"], r["i"])); grp = {}
    for r in rows: grp.setdefault((r["per"], r["clk"]), []).append(r)
    for v in grp.values():
        h, a = max(x["hs"] for x in v), max(x["as_"] for x in v)
        for x in v: x["hs"], x["as_"] = h, a
    return [r for r in rows if r["per"] <= 2]

def live_path(d, hid, aid, upto_min):
    """Cumulative total and margin at each whole game minute up to `upto_min` (same construction as the historical paths)."""
    reg = _prep_rows(d, hid, aid); tp, mg, j, cur = [], [], 0, (0, 0)
    for m in range(0, int(upto_min) + 1):
        while j < len(reg) and (reg[j]["per"] - 1) * 1200 + (1200 - reg[j]["clk"]) <= m * 60: cur = (reg[j]["hs"], reg[j]["as_"]); j += 1
        tp.append(cur[0] + cur[1]); mg.append(cur[0] - cur[1])
    return tp, mg

def live_features(S, margin, pt, tp, mg, j):
    sg = [x for x in np.sign(mg[:j + 1]) if x != 0]
    diffs = np.diff(mg[:j + 1]) if j > 1 else np.array([0.0])
    return {"margin": margin, "pt": pt, "score_dev": (S - pt * j / 40) if pt else None, "rec5": S - tp[max(0, j - 5)],
            "vol": float(np.std(diffs)), "lc": int((np.diff(sg) != 0).sum()) if len(sg) > 1 else 0}

def _grid(fs, cw, step=2, lo=60, hi=240):
    xs = np.arange(lo, hi + step, step); cdf = np.array([cw[np.searchsorted(fs, x, side="right") - 1] if x >= fs[0] else 0.0 for x in xs])
    return xs.tolist(), cdf.tolist()

@app.get("/api/dists/{gid}")
async def dists_ep(gid: str):
    g = S["espn"].get(gid)
    if not g: raise HTTPException(404, "unknown game")
    period = g.get("period") or 0
    if g["state"] != "in" or period > 2 or not (2 <= g["elapsed"] <= 39): return {"ok": False, "reason": "needs live regulation play between minute 2 and 39"}
    S_ = g["home"]["score"] + g["away"]["score"]; margin = g["home"]["score"] - g["away"]["score"]; m = g["left"]; j = int(min(39, max(2, round(40 - m))))
    d = await cached(_sum_cache, gid, 3, lambda: get("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/summary", {"event": gid}))
    pt = None
    for pk in d.get("pickcenter") or []:
        if pk.get("overUnder"): pt = float(pk["overUnder"]); break
    tp, mg = live_path(d, g["home"]["id"], g["away"]["id"], j)
    cur = live_features(S_, margin, pt, tp, mg, j)
    base_use = ["margin", "pt"] if pt else ["margin"]
    hb, hp, (hfs, hcw) = await asyncio.to_thread(dists.curve, j, S_, cur, base_use)
    sens = {}
    for mult in (1.0, 1.5, 2.0, 3.0):
        o, p, _ = await asyncio.to_thread(dists.curve, j, S_, cur, base_use, None, mult); sens[str(mult)] = {k: o[k] for k in ("ess", "q16", "q50", "q84", "p_ot")}
    feat_use = [k for k in ("margin", "pt", "score_dev", "rec5", "vol", "lc") if cur.get(k) is not None]
    hf, hpf, _ = await asyncio.to_thread(dists.curve, j, S_, cur, feat_use)
    hz = await asyncio.to_thread(house.distribution, S_, m, margin, pt)
    ev = next((e for e in S["events"].values() if (mm := match(e)) and mm["id"] == gid), None)
    curve = calc.market_curve(ev["rungs"]) if ev else []
    mq = {k: calc.curve_quantile(curve, q) for k, q in (("q16", .16), ("q50", .5), ("q84", .84))}
    xs, hcdf = _grid(hfs, hcw); _, zcdf = _grid(hz.fs, hz.cw)
    mk = [calc.curve_p(curve, x) for x in xs] if curve else []
    strikes = []
    for r in (ev["rungs"] if ev else []):
        K = r["strike"]
        if K is None or K < S_: continue
        fl = math.floor(K); nb = r.get("no_bid"); na = (1 - r["yes_bid"]) if r.get("yes_bid") is not None else None
        strikes.append({"strike": K, "p_hist": hp(fl), "p_house": hz.p_le(fl), "p_hist_features": hpf(fl), "p_market_mid": (nb + na) / 2 if nb is not None and na is not None else None})
    strikes.sort(key=lambda x: x["strike"])
    return {"ok": True, "gid": gid, "minute": j, "S": S_, "m": m, "margin": margin, "pt": pt, "features_now": cur,
            "hist": {**hb, "label": "How games like this finished (" + "+".join(base_use) + ")", "features": base_use, "reg_only": {"q16": hb["reg_q16"], "q50": hb["reg_q50"], "q84": hb["reg_q84"]}},
            "hist_features": {**hf, "features": feat_use}, "broaden": sens,
            "house": {"q16": hz.q(.16), "q50": hz.q(.5), "q84": hz.q(.84), "mean": hz.mean, "p_ot": hz.p_ot, "ess": hz.ess, "label": "house-v0 (exploratory)"},
            "market": {**mq, "w68": ((mq["q84"] - mq["q16"]) / 2) if mq["q16"] is not None and mq["q84"] is not None else None, "note": None if mq["q16"] is not None and mq["q84"] is not None else "insufficient ladder coverage"},
            "grid": {"x": xs, "hist_cdf": hcdf, "house_cdf": zcdf, "market_cdf": mk}, "strikes": strikes,
            "available_now": dists.AVAILABLE_NOW, "not_available": dists.NOT_AVAILABLE,
            "validation_note": "Chronological test (hist/validation.json): adding volatility, recent scoring, lead changes or score-vs-pace did not beat margin + pregame total."}

_evid_cache: dict = {}
@app.get("/api/evidence")
async def evidence_ep():
    if _evid_cache.get("v") and time.time() - _evid_cache["t"] < 300: return _evid_cache["v"]
    base = Path(__file__).parent / "hist"; out = {}
    pe = base / "policy_eval.json"
    if pe.exists():
        j = json.loads(pe.read_text()); out["policy"] = {k: j[k] for k in ("scope", "accuracy_all_eligible_strikes", "calibration_all_eligible_strikes", "selected_policy_economics", "baselines", "top_ranked_calibration_house")}
    rp = base / "replay_vamarq.json"
    if rp.exists():
        j = json.loads(rp.read_text())
        out["replay"] = {"event": j["event"], "hour": j["hour"], "n_episodes": j["n_episodes"], "labels": j["labels"], "beta_note": j["beta_note"], "episodes": j["episodes"],
                         "summary": [r for r in j["summary"] if r["qty"] in (25, 100, 800) and r["exit"] in ("rebound", "timeout")]}
    _evid_cache.update(v=out, t=time.time())
    return out

@app.get("/api/validation")
async def validation_ep():
    p = Path(__file__).parent / "hist" / "validation.json"
    return json.loads(p.read_text()) if p.exists() else {"ok": False}

@app.get("/api/upgrade")
async def upgrade_pair(gid: str, k1: str, k2: str, qty: float = 100):
    L = await ladder(gid, qty)
    if not L.get("ok"): return L
    a = next((r for r in L["rows"] if r["ticker"] == k1), None); b = next((r for r in L["rows"] if r["ticker"] == k2), None)
    if not a or not b or a["strike"] >= b["strike"]: return {"ok": False, "reason": "pick a lower then a higher strike"}
    if not (a["depth_ok"] and b["depth_ok"]): return {"ok": False, "reason": "insufficient depth at this size"}
    bk = await fetch_books([k1, k2])
    u = calc.upgrade(a["strike"], b["strike"], a["p_house"], b["p_house"], calc.no_ask_levels(bk[k1]["yes"]), calc.no_ask_levels(bk[k2]["yes"]), qty)
    return {"ok": True, **(u or {}), "k1": a["strike"], "k2": b["strike"]}


# ----------------------------------------------------------------------------------------------- order ticket (maker NO bids + cancel)
def _guard(request: Request, need_token: bool = True):
    h = request.headers
    if need_token:
        if not orders.origin_ok(h.get("host", ""), h.get("origin", ""), h.get("x-ticket-token", "")): raise HTTPException(403, "refused: not from this page")
    elif h.get("host", "") not in orders.ALLOWED_HOSTS: raise HTTPException(403, "refused: bad host")

def _is_int(x): return isinstance(x, int) and not isinstance(x, bool)

_mkt_cache: dict = {}
async def _fetch_one_book(t, base):
    cache = _books if base == KALSHI else _dbooks
    try:
        r = await get(f"{base}/markets/{t}/orderbook"); f = r.get("orderbook_fp") or {}
        cache[t] = (time.time(), {"yes": sorted(([float(p), float(q)] for p, q in f.get("yes_dollars") or []), reverse=True), "no": sorted(([float(p), float(q)] for p, q in f.get("no_dollars") or []), reverse=True)})
    except Exception as ex: S["book_err"] = repr(ex)

async def _order_ctx(req: dict, fresh: bool = False) -> dict:
    """Fresh, server-side facts for the gates. Nothing here is taken from the browser except what the user asked for."""
    now = time.time(); t = req["ticker"]; ev, rung = find_contract(t); g = match(ev) if ev else None
    ident_ok, why = True, None
    if not rung or not g: ident_ok, why = False, "ticker no longer listed or game unmatched"
    elif g["id"] != req["gid"]: ident_ok, why = False, f"ticker belongs to game {g['id']}, not {req['gid']}"
    elif abs(req["strike"] - rung["strike"]) > 1e-9: ident_ok, why = False, f"strike mismatch: selected {req['strike']}, exchange {rung['strike']}"
    elif rung.get("mstatus") not in (None, "active"): ident_ok, why = False, f"market status {rung.get('mstatus')}"
    best_ask_c = None; best_bid_c = None; book_age = None; dtick = rung.get("tick") if rung else None
    if rung and orders.demo():          # DEMO: the order goes to the demo exchange, so identity, tick and crossing are checked against the DEMO market and book
        try:
            mc = _mkt_cache.get(t)
            if mc and time.time() - mc[0] < 30: dm = mc[1]
            else: dm = (await get(f"{orders.api_base()}/markets/{t}")).get("market") or {}; _mkt_cache[t] = (time.time(), dm)
            if not dm: ident_ok, why = False, "ticker is not listed on the demo exchange"
            elif abs((dm.get("floor_strike") or -1) - rung["strike"]) > 1e-9: ident_ok, why = False, f"demo strike {dm.get('floor_strike')} != {rung['strike']}"
            elif dm.get("status") not in (None, "active"): ident_ok, why = False, f"demo market status {dm.get('status')}"
            dtick = fnum(((dm.get("price_ranges") or [{}])[0]).get("step"))
        except Exception as ex:
            ident_ok, why = False, f"demo market lookup failed: {ex!r}"[:120]
    if rung:
        base = orders.api_base(); cache = _books if base == KALSHI else _dbooks; c0 = cache.get(t)
        if fresh or not c0 or time.time() - c0[0] > 1.0: await _fetch_one_book(t, base)
        c0 = cache.get(t); f = {"yes_dollars": [[p, q] for p, q in (c0[1]["yes"] if c0 else [])], "no_dollars": [[p, q] for p, q in (c0[1]["no"] if c0 else [])]}
        yb = sorted((float(p) for p, _q in f["yes_dollars"]), reverse=True)
        best_ask_c = round(100 * (1 - yb[0])) if yb else None; book_age = (time.time() - c0[0]) if c0 else None
        nbids = sorted((float(p) for p, _q in f["no_dollars"]), reverse=True); best_bid_c = round(100 * nbids[0]) if nbids else None
    score_age, timeout = None, False
    if g:
        kx = g.get("kx") or {}; timeout = bool(kx.get("timeout"))
        if g.get("src") == "kalshi" and kx.get("updated_ts"): score_age = now - kx["updated_ts"]
        elif g.get("last_play_wc"): score_age = now - g["last_play_wc"]
    return {"now": now, "arming": orders.arming(now), "qty": req["qty"], "price_c": req["price_c"], "identity_ok": ident_ok, "identity_reason": why,
            "tick": dtick, "best_no_ask_c": best_ask_c, "best_no_bid_c": best_bid_c, "ladder_age_s": now - S["kalshi_ts"] if S["kalshi_ts"] else None,
            "book_age_s": book_age, "espn_poll_age_s": now - S["espn_ts"] if S["espn_ts"] else None, "state": g["state"] if g else None, "score_age_s": score_age, "timeout": timeout}

def _parse_order(b: dict) -> dict:
    if not isinstance(b, dict) or not isinstance(b.get("ticker"), str) or not isinstance(b.get("gid"), str): raise HTTPException(400, "bad request")
    if not re.fullmatch(r"KXNCAAMBTOTAL-[A-Z0-9]+-[0-9]+", b["ticker"]): raise HTTPException(400, "only KXNCAAMBTOTAL tickers")
    if not _is_int(b.get("price_c")) or not _is_int(b.get("qty")) or not isinstance(b.get("strike"), (int, float)): raise HTTPException(400, "price_c and qty must be whole numbers")
    return {"ticker": b["ticker"], "gid": b["gid"], "strike": float(b["strike"]), "price_c": b["price_c"], "qty": b["qty"]}

@app.get("/api/order/status")
async def order_status(request: Request):
    _guard(request, need_token=False); a = orders.arming()
    return {"token": orders.TOKEN, "mode": a["mode"], "armed": a["armed"], "caps": a["caps"], "reasons": a["reasons"], "expires_utc": a["expires_utc"],
            "stage_ttl_s": orders.STAGE_TTL_S, "expiry_s": orders.EXPIRY_S, "account": orders.account_read(), "demo": orders.demo(), "host": orders.DEMO_HOST if orders.demo() else orders.PROD_HOST}

@app.post("/api/order/stage")
async def order_stage(request: Request):
    _guard(request); req = _parse_order(await request.json()); ctx = await _order_ctx(req); why = orders.gates(ctx)
    if why: orders.audit("stage_refused", req=req, reasons=why); return {"ok": False, "reasons": why, "mode": ctx["arming"]["mode"]}
    pv = orders.preview(req["price_c"], req["qty"]); snap = {k: v for k, v in ctx.items() if k != "arming"}; snap["mode"] = ctx["arming"]["mode"]
    sid = orders.new_stage(req, pv, snap)
    return {"ok": True, "stage_id": sid, "ttl_s": orders.STAGE_TTL_S, "preview": pv, "mode": ctx["arming"]["mode"], "best_no_ask_c": ctx["best_no_ask_c"]}

@app.post("/api/order/confirm")
async def order_confirm(request: Request):
    _guard(request); b = await request.json(); sid = b.get("stage_id") if isinstance(b, dict) else None
    stage, why = orders.take_stage(sid or "")
    if not stage: orders.audit("confirm_refused", stage_id=sid, reasons=[why]); return {"ok": False, "reasons": [why]}
    req = stage["req"]; ctx = await _order_ctx(req); reasons = orders.gates(ctx)         # every gate again, on fresh data
    ok, rwhy = orders.rate_ok()
    if not ok: reasons.append(rwhy)
    if orders.DISARM_FILE.exists(): reasons.append("DISARM file present")
    if reasons: orders.audit("confirm_refused", stage_id=sid, req=req, reasons=reasons); return {"ok": False, "reasons": reasons}
    try:
        res = await asyncio.to_thread(orders.send_maker_no_bid, req["ticker"], req["price_c"], req["qty"], ctx["arming"])
    except Exception as ex:      # unknown state: never retry blindly
        orders.audit("send_error", req=req, error=repr(ex))
        return {"ok": False, "reasons": [f"send failed with an unknown state ({ex!r}). Do NOT retry: check the Orders strip / Kalshi first."], "unknown_state": True}
    return {"ok": res.get("ok", False), **res, "preview": stage["preview"]}

@app.post("/api/order/cancel")
async def order_cancel(request: Request):
    _guard(request); b = await request.json()
    if not isinstance(b, dict) or not isinstance(b.get("ticker"), str) or not isinstance(b.get("order_id"), str): raise HTTPException(400, "bad request")
    return await asyncio.to_thread(orders.cancel, b["ticker"], b["order_id"])

@app.post("/api/order/cancel_all")
async def order_cancel_all(request: Request):
    _guard(request); return await asyncio.to_thread(orders.cancel_all_totals)

_acct_cache: dict = {}
@app.get("/api/orders")
async def orders_ep(request: Request, ticker: str | None = None):
    _guard(request, need_token=False); a = orders.arming()
    if not orders.account_read(): return {"connected": False, "mode": a["mode"], "orders": [], "position": None}
    c = _acct_cache.get(ticker or "")
    if c and time.time() - c[0] < 2.5: return c[1]
    try:
        out = await asyncio.to_thread(orders.list_orders); out.update(connected=True, mode=a["mode"], position=None)
        if ticker and re.fullmatch(r"KXNCAAMBTOTAL-[A-Z0-9]+-[0-9]+", ticker): out["position"] = await asyncio.to_thread(orders.position, ticker)
    except Exception as ex:
        out = {"connected": False, "mode": a["mode"], "orders": [], "position": None, "error": repr(ex)[:200]}
    _acct_cache[ticker or ""] = (time.time(), out); return out


# ----------------------------------------------------------------------------------------------- demo market maker (autobot.py, rule NCAAB_TOTALS_MM_V1)
AUTO = {"enabled": os.environ.get("MOMENTO_NCAAB_AUTO") == "1" and orders.demo(), "paused": False, "hash": None, "cfg": None, "orders": [], "day": None, "n_today": 0,
        "decisions": collections.deque(maxlen=60), "stale_cancelled": False, "err": None, "last_log": {}, "stats": {}, "last_pass": None, "loaded": False, "games": {}}

AUTO.update({"legacy": set(), "meta": {}, "snap": {}, "active": set(), "lifecycle": {}, "pending": {}, "last_taker": {}, "unexecuted": {}})

def _load_legacy():
    """Explicit reconciliation of earlier segments: order ids our own order logs recorded (man- namespace) are this strategy's; manual-ticket orders are NOT."""
    try:
        for f in sorted(autobot.LOG_DIR.glob("order-*.jsonl")):
            for line in f.read_text().splitlines():
                r = json.loads(line)
                if r.get("order_id"):
                    AUTO["legacy"].add(r["order_id"]); AUTO["active"].add(r["ticker"]); AUTO["meta"][r["order_id"]] = {"hash": r.get("hash"), "signal": r.get("why")}
    except Exception: pass

def _stat(h): return AUTO["stats"].setdefault(h, {"orders": 0, "takes": 0, "cancels": 0, "refused": 0, "filled_qty": 0.0, "settled_tickers": 0, "net_usd": 0.0})

async def auto_loop():
    if not AUTO["enabled"]: return
    _load_legacy()
    while True:
        try:
            cfg0 = autobot.load_params()["params"]
            await (_auto_pass_v2() if cfg0.get("exit_controller") else _auto_pass()); AUTO["err"] = None
        except Exception as ex: AUTO["err"] = repr(ex)[:240]
        await asyncio.sleep((AUTO["cfg"] or {}).get("loop_s", 4))

def _game_rows(ev, L):
    mp = {r["ticker"]: r for r in (L.get("rows") or [])}; rows = []
    for r in ev["rungs"]:
        if r.get("strike") is None or r.get("no_bid") is None or r.get("yes_bid") is None: continue
        m = mp.get(r["ticker"], {})
        rows.append({"ticker": r["ticker"], "strike": r["strike"], "bid_c": round(100 * r["no_bid"]), "ask_c": round(100 * (1 - r["yes_bid"])), "bid_sz": r.get("yes_ask_sz"), "ask_sz": r.get("yes_bid_sz"),
                     "p_house": m.get("p_house"), "p_hist": m.get("p_hist"), "p_nbr": m.get("p_market_excl"), "crossed": bool(m.get("crossed"))})
    return rows

async def _auto_pass():
    lp = autobot.load_params(); cfg, h = lp["params"], lp["hash"]
    if h != AUTO["hash"]: autobot.log("params_active", {"hash": h, "params": cfg}); AUTO["hash"] = h; AUTO["cfg"] = cfg
    now = time.time(); a = orders.arming(now); AUTO["last_pass"] = now
    AUTO["paused"] = autobot.PAUSE_FILE.exists() or a["mode"] != "DEMO"
    await _auto_resolve(now)
    day = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    if AUTO["day"] != day: AUTO["day"], AUTO["n_today"] = day, 0
    resting_all = (await asyncio.to_thread(orders.list_orders))["orders"]
    if AUTO["paused"]:
        return
    kage = now - S["kalshi_ts"] if S["kalshi_ts"] else 999; eage = now - S["espn_ts"] if S["espn_ts"] else 999
    if kage > 8 or eage > 12:             # feeds stale: pull our resting orders once and wait
        if resting_all and not AUTO["stale_cancelled"]:
            res = await asyncio.to_thread(orders.cancel_all_totals); autobot.log("cancel_stale", {"kalshi_age": kage, "espn_age": eage, "result": res, "hash": h})
        AUTO["stale_cancelled"] = True; return
    AUTO["stale_cancelled"] = False
    for ev in list(S["events"].values()):
        g = match(ev)
        if not g or g["state"] != "in": continue
        if AUTO["n_today"] >= cfg["daily_order_cap"]: break
        L = await ladder(g["id"], 1, ev["event"])
        if not L.get("ok"): continue
        rows = _game_rows(ev, L)
        try: inv = await asyncio.to_thread(orders.positions_by_event, ev["event"])
        except Exception as ex: AUTO["err"] = f"positions: {ex!r}"[:200]; continue
        resting = [{**o, "fair0": AUTO.get("fair0", {}).get(o["order_id"])} for o in resting_all if o["ticker"].rsplit("-", 1)[0] == ev["event"]]
        pl = autobot.plan({"gid": g["id"], "elapsed": g.get("elapsed"), "period": g.get("period") or 1}, rows, inv, resting, cfg, now)
        note = {"gid": g["id"], "game": f"{g['away']['abbr']}@{g['home']['abbr']}", "score": f"{g['away']['score']}-{g['home']['score']}", "clock": g.get("clock"), "elapsed": g.get("elapsed"),
                "n_actions": len(pl["actions"]), "state": pl["notes"].get("state"), "inv_cost_usd": pl["notes"].get("inv_cost_usd"), "budget_left_usd": pl["notes"].get("budget_left_usd"), "hash": h}
        AUTO["games"][g["id"]] = {**note, "quotes": pl["notes"].get("quotes"), "t": now}
        AUTO["decisions"].appendleft({**note, "t": now})
        if pl["actions"] or now - AUTO["last_log"].get(g["id"], 0) > 30:
            autobot.log("plan", {**note, "actions": pl["actions"][:20], "quotes": pl["notes"].get("quotes")}); AUTO["last_log"][g["id"]] = now
        await _auto_execute(g, ev, pl["actions"][:14], cfg, h, now)

async def _auto_execute(g, ev, actions, cfg, h, now):
    ctxs = {}
    for a_ in actions:
        if a_["type"] == "cancel":
            res = await asyncio.to_thread(orders.cancel, a_.get("ticker") or ev["rungs"][0]["ticker"], a_["order_id"]); _stat(h)["cancels"] += 1
            autobot.log("cancel", {**a_, "ok": res.get("ok"), "hash": h}); continue
        t = a_["ticker"]; rung = next((r for r in ev["rungs"] if r["ticker"] == t), None)
        if not rung: continue
        if t not in ctxs: ctxs[t] = await _order_ctx({"ticker": t, "gid": g["id"], "strike": rung["strike"], "price_c": a_["price_c"], "qty": a_["qty"]})
        ctx = {**ctxs[t], "kind": a_["kind"], "qty": a_["qty"], "price_c": a_["price_c"]}; why = orders.gates(ctx)
        if why: _stat(h)["refused"] += 1; autobot.log("refused", {**a_, "reasons": why, "hash": h}); continue
        ok, rwhy = orders.rate_ok(per_min=cfg["max_orders_per_min"], gap_s=0.2)
        if not ok: break
        try: res = await asyncio.to_thread(orders.send_order, a_["kind"], t, a_["price_c"], a_["qty"], ctx["arming"], cfg["order_expiry_s"])
        except Exception as ex: autobot.log("send_error", {**a_, "error": repr(ex), "hash": h}); continue
        AUTO["n_today"] += 1; s_ = _stat(h); s_["orders"] += 1; s_["takes"] += 1 if a_["kind"].startswith("ioc") else 0
        if res.get("order_id"): AUTO.setdefault("fair0", {})[res["order_id"]] = a_.get("fair0")
        autobot.log("order", {**a_, "gid": g["id"], "order_id": res.get("order_id"), "ok": res.get("ok"), "messages": res.get("messages"), "elapsed": g.get("elapsed"), "hash": h})
        if res.get("order_id") or a_["kind"].startswith("ioc"): AUTO["orders"].append({"order_id": res.get("order_id"), "ticker": t, "event": ev["event"], "kind": a_["kind"], "price_c": a_["price_c"], "qty": a_["qty"], "ts": time.time(), "hash": h})

async def _auto_resolve(now):
    """When a game's markets settle, compute net dollars per ticker from OUR fills (cash flows + payout - fees) and log it."""
    if now - AUTO.get("last_resolve", 0) < 60: return
    AUTO["last_resolve"] = now; k = await asyncio.to_thread(orders.client); done = AUTO.setdefault("settled", set())
    for t in {o["ticker"] for o in AUTO["orders"]} - done:
        m = (await get(f"{orders.api_base()}/markets/{t}")).get("market") or {}
        if (m.get("result") or "") not in ("yes", "no"): continue
        st_, d = await asyncio.to_thread(k.call, "GET", f"/trade-api/v2/portfolio/fills?ticker={t}&limit=500")
        if st_ != 200: continue
        ids = {o["order_id"] for o in AUTO["orders"] if o["ticker"] == t and o.get("order_id")}
        o_ = autobot.ticker_outcome(d.get("fills", []), ids, m["result"]); done.add(t); h = next((o["hash"] for o in AUTO["orders"] if o["ticker"] == t), None)
        s_ = _stat(h); s_["settled_tickers"] += 1; s_["net_usd"] += o_["net_usd"]; s_["filled_qty"] += o_["contracts"]
        autobot.log("outcome", {"ticker": t, "result": m["result"], **o_, "hash": h})


# ---- V2: lifecycle exit controller on bot-OWNED lots (exit_controller = 1) -------------------------------------------------
async def _owned_snapshot(t, force=False):
    c = AUTO["snap"].get(t)
    if c and not force and time.time() - c[0] < 6: return c[1], c[2], c[3]
    hist = await asyncio.to_thread(orders.order_history, t); fl = await asyncio.to_thread(orders.fills_for, t)
    ids = {o["order_id"] for o in hist if lots.owned(o["client_order_id"], o["order_id"], AUTO["legacy"])}
    ls = lots.rebuild(fl, ids, {i: AUTO["meta"].get(i, {}) for i in ids}).get(t, {"lots": [], "owned_qty": 0.0, "cost_usd": 0.0, "basis_c": None, "closed": [], "sold_qty": 0.0, "realized_usd": 0.0, "first_ts": None, "fills": 0})
    resting = [o for o in hist if o["status"] == "resting" and o["order_id"] in ids]
    AUTO["snap"][t] = (time.time(), ls, resting, hist); return ls, resting, hist

def _pending_sell(t, now):
    AUTO["pending"][t] = [(q, ts) for q, ts in AUTO["pending"].get(t, []) if now - ts < 6]; return sum(q for q, _ts in AUTO["pending"][t])

async def _place(kind, g, ev, t, price_c, qty, cfg, h, now, why, ctx=None, fair0=None):
    rung = next((r for r in ev["rungs"] if r["ticker"] == t), None)
    if not rung: return None
    ctx = ctx if (ctx and not kind.startswith("ioc")) else await _order_ctx({"ticker": t, "gid": g["id"], "strike": rung["strike"], "price_c": price_c, "qty": qty}, fresh=kind.startswith("ioc"))
    bk_key = (t, kind, price_c, qty)
    if now - AUTO.setdefault("backoff", {}).get(bk_key, 0) < 20: return None                  # the exchange refused this exact order recently: do not hammer it
    why_not = orders.gates({**ctx, "kind": kind, "qty": qty, "price_c": price_c})
    if why_not:
        _stat(h)["refused"] += 1; AUTO["unexecuted"][t] = {"kind": kind, "qty": qty, "price_c": price_c, "reasons": why_not, "ts": now}
        autobot.log("refused", {"kind": kind, "ticker": t, "price_c": price_c, "qty": qty, "reasons": why_not, "hash": h, "why": why}); return None
    ok, _w = orders.rate_ok(per_min=cfg["max_orders_per_min"], gap_s=0.2)
    if not ok: return None
    res = await asyncio.to_thread(orders.send_order, kind, t, price_c, qty, ctx["arming"], cfg["order_expiry_s"], h)
    AUTO["n_today"] += 1; st_ = _stat(h); st_["orders"] += 1; st_["takes"] += 1 if kind.startswith("ioc") else 0; AUTO["active"].add(t)
    if res.get("order_id"): AUTO["meta"][res["order_id"]] = {"hash": h, "signal": why}; AUTO.setdefault("fair0", {})[res["order_id"]] = fair0
    if kind in ("ioc_sell_no", "maker_sell_no") and res.get("ok"): AUTO["pending"].setdefault(t, []).append((qty, now))
    if kind == "ioc_sell_no": AUTO["last_taker"][t] = now
    AUTO["snap"].pop(t, None)                                                   # force a fresh read of fills/orders next pass
    if not res.get("ok"): AUTO["backoff"][bk_key] = now
    if not res.get("ok"): AUTO["unexecuted"][t] = {"kind": kind, "qty": qty, "price_c": price_c, "reasons": [str(res.get("messages"))[:160]], "ts": now}
    else: AUTO["unexecuted"].pop(t, None)
    autobot.log("order", {"kind": kind, "ticker": t, "price_c": price_c, "qty": qty, "order_id": res.get("order_id"), "client_order_id": res.get("client_order_id"), "ok": res.get("ok"), "filled": res.get("filled"),
                          "remaining": res.get("remaining"), "why": why, "hash": h, "elapsed": g.get("elapsed"), "messages": res.get("messages")})
    return res

async def _exit_pass(ev, g, cfg, h, now, flags):
    """Exits first. For every ticker where this strategy owns inventory: capabilities -> exit_plan -> execute (cancels, then placements)."""
    mine = [r["ticker"] for r in ev["rungs"] if r["ticker"] in AUTO["active"]]
    if not mine: return
    busy = []
    for t in mine:
        ls_, rs_, _h = await _owned_snapshot(t)
        if ls_["owned_qty"] >= 1e-9 or rs_ or ls_.get("sold_qty", 0) > 1e-9: busy.append(t)
    books = await fetch_books(busy, base=orders.api_base()) if busy else {}
    for t in mine:
        ls, resting, hist = await _owned_snapshot(t); bk = books.get(t)
        rung = next(r for r in ev["rungs"] if r["ticker"] == t)
        if ls["owned_qty"] < 1e-9 and not resting:                               # nothing owned, nothing working: no further API calls for this ticker
            if ls.get("sold_qty", 0) > 1e-9:
                AUTO["lifecycle"][t] = {"ticker": t, "strike": rung["strike"], "game": f"{g['away']['abbr']}@{g['home']['abbr']}", "state": "flat", "owned_qty": 0.0, "basis_c": None, "cost_usd": 0.0, "realized_usd": ls["realized_usd"],
                                        "sold_qty": ls["sold_qty"], "target_c": cfg["tp_target_c"], "next": "flat (all owned lots sold)", "offers": [], "cap_reason": [], "t": now}
            else: AUTO["lifecycle"].pop(t, None)
            continue
        offers = [o for o in resting if o["kind"] == "offer"]; bids_r = [o for o in resting if o["kind"] == "bid"]
        bids = [(p, q) for p, q in (bk["no"] if bk else [])]; ybs = (bk["yes"] if bk else [])
        best_bid_c = round(100 * bids[0][0]) if bids else None; best_ask_c = round(100 * (1 - ybs[0][0])) if ybs else None
        ctx = await _order_ctx({"ticker": t, "gid": g["id"], "strike": rung["strike"], "price_c": best_bid_c or 50, "qty": 1})
        kage = now - S["kalshi_ts"] if S["kalshi_ts"] else 999; eage = now - S["espn_ts"] if S["espn_ts"] else 999
        sa = ctx.get("score_age_s"); score_stale = (sa is None or sa > orders.LIMITS["score_age_s"]) and not ctx.get("timeout")
        cap = exits.capabilities(paused=AUTO["paused"] and not orders.DISARM_FILE.exists(), disarmed=orders.DISARM_FILE.exists(), score_stale=score_stale, ladder_stale=kage > 8 or eage > 12,
                                 book_stale=(ctx.get("book_age_s") or 99) > orders.LIMITS["book_age_s"], market_ok=bool(ctx.get("identity_ok")), allow_new_bids=bool(cfg["allow_new_bids"]),
                                 allow_maker_exits=bool(cfg["allow_maker_exits"]), allow_taker_exits=bool(cfg["allow_reduce_only_taker_exits"]))
        pend = _pending_sell(t, now)
        pl = exits.exit_plan(ticker=t, lots=ls, bids=bids, best_bid_c=best_bid_c, best_ask_c=best_ask_c, resting_offers=offers, pending_sell_qty=pend, pending_cancel_ids=set(),
                             elapsed=g.get("elapsed"), period=g.get("period") or 1, cap=cap, cfg=cfg, now=now)
        info = pl["info"]; lt = AUTO["last_taker"].get(t)
        AUTO["lifecycle"][t] = {"ticker": t, "strike": rung["strike"], "game": f"{g['away']['abbr']}@{g['home']['abbr']}", "state": exits.lifecycle(ls["owned_qty"], len(bids_r), sum(o["remaining"] for o in offers), ls.get("sold_qty", 0.0), lt, now),
                                "owned_qty": ls["owned_qty"], "basis_c": ls.get("basis_c"), "cost_usd": ls.get("cost_usd"), "realized_usd": ls.get("realized_usd", 0.0), "sold_qty": ls.get("sold_qty", 0.0),
                                "liq_net_usd": info.get("liq_net_usd"), "liq_depth_qty": info.get("liq_depth_qty"), "shortfall": info.get("shortfall"), "target_c": cfg["tp_target_c"], "hold_s": info.get("hold_s"),
                                "next": info.get("next"), "offers": [{"price_c": o["price_c"], "remaining": o["remaining"]} for o in offers], "bids_resting": len(bids_r), "caps": {k: v for k, v in cap.items() if k != "reason"},
                                "cap_reason": cap["reason"], "unexecuted": AUTO["unexecuted"].get(t), "prod_best_bid_c": round(100 * rung["no_bid"]) if rung.get("no_bid") is not None else None,
                                "demo_best_bid_c": best_bid_c, "demo_best_ask_c": best_ask_c, "t": now}
        if cap["cancel_bids"]:
            for o in bids_r:
                res = await asyncio.to_thread(orders.cancel, t, o["order_id"]); _stat(h)["cancels"] += 1; autobot.log("cancel", {"ticker": t, "order_id": o["order_id"], "why": "capability: " + ",".join(cap["reason"]), "ok": res.get("ok"), "hash": h})
        for a_ in sorted(pl["actions"], key=lambda a: (a["type"] != "cancel", a.get("prio", 9))):
            if a_["type"] == "cancel":
                res = await asyncio.to_thread(orders.cancel, t, a_["order_id"]); _stat(h)["cancels"] += 1; autobot.log("cancel", {**a_, "ok": res.get("ok"), "hash": h})
            else:
                await _place(a_["kind"], g, ev, t, a_["price_c"], a_["qty"], cfg, h, now, a_["why"], ctx)
        if pl["actions"] or now - AUTO["last_log"].get(t, 0) > 30:
            autobot.log("exit_plan", {"ticker": t, "info": info, "actions": pl["actions"], "caps": cap, "hash": h, "books": {"prod_best_bid_c": AUTO["lifecycle"][t]["prod_best_bid_c"], "demo_best_bid_c": best_bid_c, "demo_best_ask_c": best_ask_c}})
            AUTO["last_log"][t] = now

async def _auto_pass_v2():
    lp = autobot.load_params(); cfg, h = lp["params"], lp["hash"]
    if h != AUTO["hash"]: autobot.log("params_active", {"hash": h, "params": cfg}); AUTO["hash"] = h; AUTO["cfg"] = cfg
    now = time.time(); a = orders.arming(now); AUTO["last_pass"] = now
    AUTO["paused"] = autobot.PAUSE_FILE.exists() or a["mode"] not in ("DEMO",)
    day = dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    if AUTO["day"] != day: AUTO["day"], AUTO["n_today"] = day, 0
    await _auto_resolve_v2(now)
    kage = now - S["kalshi_ts"] if S["kalshi_ts"] else 999; eage = now - S["espn_ts"] if S["espn_ts"] else 999
    for ev in list(S["events"].values()):
        g = match(ev)
        if not g or g["state"] != "in": continue
        await _exit_pass(ev, g, cfg, h, now, None)                                  # exits first, always
        stale = kage > 8 or eage > 12
        if AUTO["paused"] or stale or not cfg["allow_new_bids"] or AUTO["n_today"] >= cfg["daily_order_cap"]:
            rest = [o for t in {r["ticker"] for r in ev["rungs"]} & AUTO["active"] for o in (AUTO["snap"].get(t) or (0, 0, [], []))[2] if o["kind"] == "bid"]
            for o in rest: await asyncio.to_thread(orders.cancel, o["ticker"], o["order_id"]); _stat(h)["cancels"] += 1
            continue
        L = await ladder(g["id"], 1, ev["event"])
        if not L.get("ok"): continue
        rows = _game_rows(ev, L); inv = {}; resting = []
        for t in [r["ticker"] for r in ev["rungs"] if r["ticker"] in AUTO["active"]]:
            ls, rs, _h = await _owned_snapshot(t); inv[t] = {"no_held": ls["owned_qty"], "cost_usd": ls.get("cost_usd", 0.0)}; resting += [{**o_, "fair0": AUTO.get("fair0", {}).get(o_["order_id"])} for o_ in rs]
        pl = autobot.plan({"gid": g["id"], "elapsed": g.get("elapsed"), "period": g.get("period") or 1}, rows, inv, resting, cfg, now, exits_external=True)
        note = {"gid": g["id"], "game": f"{g['away']['abbr']}@{g['home']['abbr']}", "score": f"{g['away']['score']}-{g['home']['score']}", "clock": g.get("clock"), "elapsed": g.get("elapsed"), "n_actions": len(pl["actions"]),
                "state": pl["notes"].get("state"), "inv_cost_usd": pl["notes"].get("inv_cost_usd"), "budget_left_usd": pl["notes"].get("budget_left_usd"), "hash": h}
        AUTO["games"][g["id"]] = {**note, "quotes": pl["notes"].get("quotes"), "t": now}; AUTO["decisions"].appendleft({**note, "t": now})
        if pl["actions"] or now - AUTO["last_log"].get(g["id"], 0) > 30: autobot.log("plan", {**note, "actions": pl["actions"][:20], "quotes": pl["notes"].get("quotes")}); AUTO["last_log"][g["id"]] = now
        for a_ in pl["actions"][:14]:
            if a_["type"] == "cancel":
                res = await asyncio.to_thread(orders.cancel, a_.get("ticker"), a_["order_id"]); _stat(h)["cancels"] += 1; autobot.log("cancel", {**a_, "ok": res.get("ok"), "hash": h})
            else: await _place(a_["kind"], g, ev, a_["ticker"], a_["price_c"], a_["qty"], cfg, h, now, a_["why"], fair0=a_.get("fair0"))

async def _auto_resolve_v2(now):
    """Settlement: realized round trips (spread capture) + the settlement of any lot still open (carry) from OUR fills, once the market has a result."""
    if now - AUTO.get("last_resolve", 0) < 60: return
    AUTO["last_resolve"] = now; done = AUTO.setdefault("settled", set())
    for t in list(AUTO["active"] - done):
        m = (await get(f"{orders.api_base()}/markets/{t}")).get("market") or {}
        res = m.get("result") or ""
        if res not in ("yes", "no"): continue
        ls, _r, _h = await _owned_snapshot(t, force=True)
        carry = sum(l["remaining"] * ((100 - l["price_c"] - l["fee_per_c"]) if res == "no" else -(l["price_c"] + l["fee_per_c"])) / 100 for l in ls["lots"] if l["remaining"] > 1e-9)
        h = next((l.get("strategy") for l in ls["lots"] if l.get("strategy")), None); s_ = _stat(h); done.add(t)
        s_["settled_tickers"] += 1; s_["net_usd"] += ls["realized_usd"] + carry; s_["filled_qty"] += sum(l["qty0"] for l in ls["lots"])
        autobot.log("outcome", {"ticker": t, "result": res, "bought_qty": sum(l["qty0"] for l in ls["lots"]), "sold_qty": ls.get("sold_qty", 0.0), "realized_roundtrips_usd": ls["realized_usd"], "settlement_carry_usd": carry,
                                "net_usd": ls["realized_usd"] + carry, "fees_model_usd": sum(l["fee_usd"] for l in ls["lots"]), "hash": h})

@app.get("/api/auto/lots")
async def auto_lots(request: Request):
    _guard(request, need_token=False)
    return {"lots": sorted(AUTO["lifecycle"].values(), key=lambda x: -x["t"]), "unexecuted": AUTO["unexecuted"], "legacy_orders": len(AUTO["legacy"]), "namespace": orders.NAMESPACE}

def _auto_status():
    cfg = AUTO["cfg"] or (autobot.load_params()["params"] if autobot.PARAMS_FILE.exists() else {})
    return {"enabled": AUTO["enabled"], "mode": orders.arming()["mode"], "paused": AUTO["paused"] or autobot.PAUSE_FILE.exists(), "params_hash": AUTO["hash"] or (autobot.params_hash(cfg) if cfg else None),
            "orders_today": AUTO["n_today"], "last_pass_age_s": (time.time() - AUTO["last_pass"]) if AUTO["last_pass"] else None, "error": AUTO["err"], "stats_by_params": AUTO["stats"],
            "games": [{k: v for k, v in g_.items() if k != "quotes"} for g_ in AUTO["games"].values()][:12], "decisions": list(AUTO["decisions"])[:15]}

async def _example():
    cfg = AUTO["cfg"] or autobot.load_params()["params"]; pickg = None
    for ev in list(S["events"].values()):
        g = match(ev)
        if g and g["state"] == "in" and (g.get("period") or 0) <= 2 and g.get("elapsed") is not None and cfg["min_elapsed"] <= g["elapsed"] <= cfg["max_elapsed"]:
            if pickg is None or len(ev["rungs"]) > len(pickg[0]["rungs"]): pickg = (ev, g)
    if not pickg: return None
    ev, g = pickg; L = await ladder(g["id"], 1, ev["event"]); rows = _game_rows(ev, L)
    pl = autobot.plan({"gid": g["id"], "elapsed": g["elapsed"], "period": g.get("period") or 1}, rows, {}, [], cfg)
    first = next((a_ for a_ in pl["actions"] if a_["type"] == "place"), None); body, gates_ = None, []
    if first:
        body = orders.order_body_kind(first["kind"], first["ticker"], first["price_c"], first["qty"], int(time.time()) + cfg["order_expiry_s"])
        rung = next(r for r in ev["rungs"] if r["ticker"] == first["ticker"])
        ctx = await _order_ctx({"ticker": first["ticker"], "gid": g["id"], "strike": rung["strike"], "price_c": first["price_c"], "qty": first["qty"]})
        gates_ = orders.gates({**ctx, "kind": first["kind"], "qty": first["qty"], "price_c": first["price_c"]})
    return {"when": dt.datetime.now(dt.UTC).strftime("%H:%M:%S UTC"), "game": f"{g['away']['name']} @ {g['home']['name']}", "score": f"{g['away']['score']}-{g['home']['score']}", "elapsed": g["elapsed"],
            "left": g["left"], "quotes": pl["notes"].get("quotes", []), "actions": pl["actions"][:12], "body": body, "gates": gates_, "budget_left": pl["notes"].get("budget_left_usd")}

@app.get("/api/auto")
async def auto_status(request: Request):
    _guard(request, need_token=False); cfg = AUTO["cfg"] or autobot.load_params()["params"]
    return {**_auto_status(), "params": cfg, "doc": autobot.PARAM_DOC, "bounds": {k: [v[0], v[1]] for k, v in autobot.BOUNDS.items()}, "token": orders.TOKEN}

@app.post("/api/auto/params")
async def auto_set_params(request: Request):
    _guard(request)
    if not orders.demo(): raise HTTPException(403, "parameters can only be edited in demo mode")
    try: out = autobot.save_params(await request.json(), by="dashboard")
    except ValueError as ex: return {"ok": False, "error": str(ex)}
    return {"ok": True, **out}

@app.post("/api/auto/pause")
async def auto_pause(request: Request):
    _guard(request)
    if not orders.demo(): raise HTTPException(403, "demo mode only")
    paused = bool((await request.json()).get("paused"))
    try:
        if paused: autobot.PAUSE_FILE.parent.mkdir(parents=True, exist_ok=True); autobot.PAUSE_FILE.write_text("paused from the dashboard\n")
        elif autobot.PAUSE_FILE.exists(): autobot.PAUSE_FILE.unlink()
    except OSError as ex: return {"ok": False, "error": repr(ex)}
    autobot.log("pause", {"paused": paused}); return {"ok": True, "paused": paused}

async def _report_md():
    lp = autobot.load_params(); cfg = AUTO["cfg"] or lp["params"]
    try: ex = await _example()
    except Exception: ex = None
    try: ev = (await evidence_ep()).get("policy")
    except Exception: ev = None
    return autoreport.render(cfg, lp["hash"], ex, _auto_status(), ev)

@app.get("/api/auto/report")
async def auto_report(request: Request):
    _guard(request, need_token=False); return {"markdown": await _report_md()}

@app.get("/api/auto/report.md")
async def auto_report_md(request: Request):
    from fastapi.responses import PlainTextResponse
    _guard(request, need_token=False); return PlainTextResponse(await _report_md(), media_type="text/markdown")

@app.get("/")
async def index(): return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})
app.mount("/static", StaticFiles(directory=WEB), name="static")

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=3751, log_level="warning")
