"""Public-hosting layer for the read-only ITM Pace Trade desks (one process per league).

* shared upstream token buckets per request class for EVERY Kalshi / ESPN request in the process (desk + embedded engine): markets, live_data, order books (ITM_RPS_*), ESPN; 10 s cool-down on 429;
  only those two hosts are reachable
* API response cache with request coalescing (per path + query), numeric query clamps, unknown query parameters dropped
* per-IP and global rate limits; GET / HEAD only (every other method is 405: no write endpoint); URL length limit; no CORS headers
* Cache-Control: API short, static 5 min, index no-store; security headers
"""
from __future__ import annotations
import asyncio, os, re, time
from collections import OrderedDict, defaultdict
from urllib.parse import parse_qsl, urlencode
import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response


class Bucket:
    def __init__(self, rate, burst):
        self.rate, self.burst, self.tokens, self.t, self.cool_until = rate, burst, burst, time.monotonic(), 0.0

    def take(self, n=1.0):
        now = time.monotonic(); self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate); self.t = now
        if self.tokens >= n: self.tokens -= n; return True
        return False

    async def acquire(self):
        while True:
            now = time.monotonic()
            if now < self.cool_until: await asyncio.sleep(min(1.0, self.cool_until - now)); continue
            if self.take(): return
            await asyncio.sleep(0.5 / self.rate)


BUCKETS = {"markets": Bucket(float(os.environ.get("ITM_RPS_MARKETS", "0.5")), 2.0), "live": Bucket(float(os.environ.get("ITM_RPS_LIVE", "0.1")), 2.0),
           "books": Bucket(float(os.environ.get("ITM_RPS_BOOKS", "0.35")), 3.0), "espn": Bucket(float(os.environ.get("ITM_RPS_ESPN", "1.0")), 2.0)}
STATS = {"upstream": defaultdict(int), "cache_hits": 0, "cache_miss": 0, "limited": 0, "t0": time.time()}


def _klass(url):
    host = url.split("/")[2]
    if host == "site.api.espn.com": return "espn"
    if host != "api.elections.kalshi.com": return None                      # nothing but Kalshi public REST and ESPN is ever contacted
    if "orderbook" in url: return "books"
    if "/live_data/" in url or "/milestones" in url: return "live"
    return "markets"


def limit(fn):
    """Wrap a module's async get(url, params) so it goes through the shared per-class buckets."""
    async def limited(url, params=None):
        k = _klass(url); b = BUCKETS.get(k)
        if b is None: raise RuntimeError("upstream host not allowed: " + url.split("/")[2])
        await b.acquire(); STATS["upstream"][k] += 1
        try: return await fn(url, params)
        except httpx.HTTPStatusError as ex:
            if ex.response.status_code == 429: b.cool_until = time.monotonic() + 10.0
            raise
    return limited


TTL = [(r"/api/state$", 1.0), (r"/api/ladder", 2.0), (r"/api/edges", 2.0), (r"/api/book/", 2.0), (r"/api/card/", 2.0), (r"/api/live/", 5.0), (r"/api/dists/", 5.0), (r"/api/upgrade", 3.0),
       (r"/api/q/ladder", 3.0), (r"/api/q/evidence", 60.0), (r"/api/q/validation", 600.0), (r"/api/evidence", 60.0), (r"/api/validation", 600.0), (r"/api/hist", 60.0), (r"/api/house_backtest", 600.0)]
ALLOWED_Q = {"qty", "event", "held", "hqty", "strike", "avg", "gid", "k1", "k2", "scope", "ticker"}
CLAMP = {"qty": (0.0, 5000.0), "hqty": (0.0, 5000.0), "avg": (0.0, 1.0), "strike": (0.0, 400.0)}
PER_IP_RPS, PER_IP_BURST, GLOBAL_RPS, MAX_URL, MAX_CACHE = 20.0, 60.0, 250.0, 600, 400


def install(app, label="itm"):
    cache: "OrderedDict[str, tuple]" = OrderedDict(); locks: dict = {}
    ip_b: dict = defaultdict(lambda: Bucket(PER_IP_RPS, PER_IP_BURST)); glob = Bucket(GLOBAL_RPS, GLOBAL_RPS)
    ttl_re = [(re.compile(p), t) for p, t in TTL]

    @app.get("/api/guard")
    async def guard_stats():
        return {"league": label, "upstream_requests": dict(STATS["upstream"]), "uptime_s": round(time.time() - STATS["t0"]), "cache_hits": STATS["cache_hits"], "cache_miss": STATS["cache_miss"],
                "rate_limited": STATS["limited"], "cache_entries": len(cache)}

    def client_ip(req):
        xf = req.headers.get("x-forwarded-for")
        return xf.split(",")[0].strip() if xf else (req.client.host if req.client else "?")

    @app.middleware("http")
    async def public_guard(req: Request, call_next):
        if req.method not in ("GET", "HEAD"): return JSONResponse({"error": "read-only"}, status_code=405, headers={"Allow": "GET, HEAD"})
        if len(str(req.url)) > MAX_URL: return JSONResponse({"error": "url too long"}, status_code=414)
        ip = client_ip(req)
        if len(ip_b) > 5000: ip_b.clear()
        if not (ip_b[ip].take() and glob.take()):
            STATS["limited"] += 1; return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "2"})
        path = req.url.path; t = next((tt for rx, tt in ttl_re if rx.search(path)), None)
        if t is None or path.endswith("/api/guard") or path.endswith("/api/stream"):
            resp = await call_next(req)
            if "/static/" in path: resp.headers["Cache-Control"] = "public, max-age=300"
            elif path.endswith("/") and "/api/" not in path: resp.headers["Cache-Control"] = "no-store"
            resp.headers["X-Content-Type-Options"] = "nosniff"; resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            if "server" in resp.headers: del resp.headers["server"]
            return resp
        q = []
        for k, v in parse_qsl(req.url.query, keep_blank_values=False):
            if k not in ALLOWED_Q: continue
            if k in CLAMP:
                try: v = repr(min(max(float(v), CLAMP[k][0]), CLAMP[k][1]))
                except ValueError: continue
            q.append((k, v[:80]))
        q.sort(); key = path + "?" + urlencode(q)
        hdr = {"Cache-Control": f"public, max-age={int(t)}", "X-Content-Type-Options": "nosniff"}
        hit = cache.get(key)
        if hit and time.time() - hit[0] < t:
            STATS["cache_hits"] += 1; cache.move_to_end(key); return Response(hit[1], status_code=hit[2], media_type="application/json", headers={**hdr, "X-Cache": "hit"})
        lk = locks.setdefault(key, asyncio.Lock())
        async with lk:
            hit = cache.get(key)
            if hit and time.time() - hit[0] < t:
                STATS["cache_hits"] += 1; return Response(hit[1], status_code=hit[2], media_type="application/json", headers={**hdr, "X-Cache": "hit"})
            STATS["cache_miss"] += 1
            scope = dict(req.scope); scope["query_string"] = urlencode(q).encode()
            resp = await call_next(Request(scope, req.receive))
            body = b"".join([c async for c in resp.body_iterator])
            cache[key] = (time.time(), body, resp.status_code); cache.move_to_end(key)
            while len(cache) > MAX_CACHE: cache.popitem(last=False)
        locks.pop(key, None)
        return Response(body, status_code=resp.status_code, media_type="application/json", headers={**hdr, "X-Cache": "miss"})


def shared_snapshot(app, server, max_sse=300):
    """Replace the engine's per-client /api/state and /api/stream by ONE snapshot computed per second and shared by every viewer."""
    import json
    from fastapi.responses import StreamingResponse
    shared = {"body": b"{}", "t": 0.0, "sse": 0}

    async def loop():
        while True:
            try: shared["body"] = json.dumps(server.snapshot()).encode(); shared["t"] = time.time()
            except Exception as ex: server.S["snap_err"] = repr(ex)
            await asyncio.sleep(1.0)

    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) not in ("/api/state", "/api/stream")]

    @app.get("/api/state")
    async def state(): return Response(shared["body"], media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.get("/api/stream")
    async def stream():
        if shared["sse"] >= max_sse: return JSONResponse({"error": "too many viewers"}, status_code=503, headers={"Retry-After": "10"})
        async def gen():
            shared["sse"] += 1
            try:
                while True: yield b"data: " + shared["body"] + b"\n\n"; await asyncio.sleep(1.0)
            finally: shared["sse"] -= 1
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def _start(): asyncio.create_task(loop())
    app.router.on_startup.append(_start)
