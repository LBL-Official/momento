"""Public-hosting layer for the read-only pace-spread dashboard. ONE poller process; viewers never cause upstream traffic.

* upstream limiter: every Kalshi / ESPN request of server.py goes through a token bucket (Kalshi <= 2 req/s, ESPN <= 1 req/s) with a cool-down on 429
* fan-out: /api/state and /api/stream serve ONE snapshot computed once per second and shared by every client (SSE clients are capped)
* API response cache with request coalescing (per path + query, short TTLs); numeric query parameters are clamped, unknown query parameters dropped
* per-IP and global request-rate limits; GET / HEAD only (every other method is 405: there is no write endpoint); URL length limit; no CORS headers
* sensible Cache-Control: API short, static assets 5 min, index no-store; security headers
"""
from __future__ import annotations
import asyncio, json, time
from collections import OrderedDict, defaultdict
from urllib.parse import parse_qsl, urlencode
import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse

UPSTREAM_RPS = {"api.elections.kalshi.com": 2.0, "site.api.espn.com": 1.0}
TTL = {"/api/ladder/": 2.0, "/api/card/": 2.0, "/api/book/": 2.0, "/api/live/": 5.0, "/api/dists/": 5.0, "/api/upgrade": 3.0,
       "/api/evidence": 60.0, "/api/validation": 600.0, "/api/hist": 60.0, "/api/house_backtest": 600.0}
ALLOWED_Q = {"qty", "event", "held", "hqty", "strike", "avg", "gid", "k1", "k2"}
CLAMP = {"qty": (0.0, 5000.0), "hqty": (0.0, 5000.0), "avg": (0.0, 1.0), "strike": (0.0, 400.0)}
PER_IP_RPS, PER_IP_BURST, GLOBAL_RPS, MAX_SSE, MAX_URL, MAX_CACHE = 20.0, 60.0, 250.0, 300, 600, 400


class Bucket:
    def __init__(self, rate, burst):
        self.rate, self.burst, self.tokens, self.t = rate, burst, burst, time.monotonic()
        self.cool_until = 0.0

    def take(self, n=1.0):
        now = time.monotonic(); self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate); self.t = now
        if self.tokens >= n: self.tokens -= n; return True
        return False

    async def acquire(self):
        while True:
            now = time.monotonic()
            if now < self.cool_until: await asyncio.sleep(min(1.0, self.cool_until - now)); continue
            if self.take(): return
            await asyncio.sleep(1.0 / self.rate / 2)


def install(app, server):
    ups = {h: Bucket(r, max(2.0, r)) for h, r in UPSTREAM_RPS.items()}
    stats = {"upstream": defaultdict(int), "cache_hits": 0, "cache_miss": 0, "limited": 0, "sse": 0}
    orig_get = server.get

    async def limited_get(url, params=None):
        host = url.split("/")[2]; b = ups.get(host)
        if b is None: raise RuntimeError("upstream host not allowed: " + host)          # nothing but Kalshi public REST and ESPN is ever contacted
        await b.acquire(); stats["upstream"][host] += 1
        try: return await orig_get(url, params)
        except httpx.HTTPStatusError as ex:
            if ex.response.status_code == 429: b.cool_until = time.monotonic() + 10.0   # back off on 429
            raise
    server.get = limited_get

    # ---- shared snapshot (one computation per second for every viewer)
    shared = {"body": b"{}", "t": 0.0}

    async def snapshot_loop():
        while True:
            try: shared["body"] = json.dumps(server.snapshot()).encode(); shared["t"] = time.time()
            except Exception as ex: server.S["snap_err"] = repr(ex)
            await asyncio.sleep(1.0)

    app.router.routes[:] = [r for r in app.router.routes if getattr(r, "path", None) not in ("/api/state", "/api/stream")]

    @app.get("/api/state")
    async def state(): return Response(shared["body"], media_type="application/json", headers={"Cache-Control": "no-store"})

    @app.get("/api/stream")
    async def stream():
        if stats["sse"] >= MAX_SSE: return JSONResponse({"error": "too many viewers"}, status_code=503, headers={"Retry-After": "10"})
        async def gen():
            stats["sse"] += 1
            try:
                while True:
                    yield b"data: " + shared["body"] + b"\n\n"; await asyncio.sleep(1.0)
            finally: stats["sse"] -= 1
        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/api/guard")
    async def guard_stats():
        return {"upstream_requests": dict(stats["upstream"]), "cache_hits": stats["cache_hits"], "cache_miss": stats["cache_miss"], "rate_limited": stats["limited"], "sse_clients": stats["sse"],
                "snapshot_age_s": round(time.time() - shared["t"], 2), "cache_entries": len(cache)}

    prior = app.router.on_startup[:]
    async def _start():
        asyncio.create_task(snapshot_loop())
    app.router.on_startup.append(_start)

    cache: "OrderedDict[str, tuple]" = OrderedDict(); locks: dict = {}
    ip_b: dict = defaultdict(lambda: Bucket(PER_IP_RPS, PER_IP_BURST)); glob = Bucket(GLOBAL_RPS, GLOBAL_RPS)

    def client_ip(req: Request):
        xf = req.headers.get("x-forwarded-for")
        return (xf.split(",")[0].strip() if xf else (req.client.host if req.client else "?"))

    def ttl_of(path):
        for k, v in TTL.items():
            if path.startswith(k): return v
        return None

    @app.middleware("http")
    async def public_guard(req: Request, call_next):
        if req.method not in ("GET", "HEAD"): return JSONResponse({"error": "read-only"}, status_code=405, headers={"Allow": "GET, HEAD"})
        if len(str(req.url)) > MAX_URL: return JSONResponse({"error": "url too long"}, status_code=414)
        ip = client_ip(req)
        if len(ip_b) > 5000: ip_b.clear()
        if not (ip_b[ip].take() and glob.take()):
            stats["limited"] += 1; return JSONResponse({"error": "rate limited"}, status_code=429, headers={"Retry-After": "2"})
        path = req.url.path; t = ttl_of(path)
        if t is None or path in ("/api/state", "/api/stream", "/api/guard"):
            resp = await call_next(req)
            if path.startswith("/static/"): resp.headers["Cache-Control"] = "public, max-age=300"
            elif path == "/": resp.headers["Cache-Control"] = "no-store"
            resp.headers["X-Content-Type-Options"] = "nosniff"; resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"; (resp.headers.__delitem__("server") if "server" in resp.headers else None)
            return resp
        q = []
        for k, v in parse_qsl(req.url.query, keep_blank_values=False):
            if k not in ALLOWED_Q: continue
            if k in CLAMP:
                try: v = repr(min(max(float(v), CLAMP[k][0]), CLAMP[k][1]))
                except ValueError: continue
            q.append((k, v[:80]))
        q.sort(); key = path + "?" + urlencode(q)
        hit = cache.get(key)
        if hit and time.time() - hit[0] < t:
            stats["cache_hits"] += 1; cache.move_to_end(key)
            return Response(hit[1], status_code=hit[2], media_type="application/json", headers={"Cache-Control": f"public, max-age={int(t)}", "X-Cache": "hit"})
        lk = locks.setdefault(key, asyncio.Lock())
        async with lk:                                                       # coalesce: concurrent identical requests share one computation
            hit = cache.get(key)
            if hit and time.time() - hit[0] < t:
                stats["cache_hits"] += 1; return Response(hit[1], status_code=hit[2], media_type="application/json", headers={"Cache-Control": f"public, max-age={int(t)}", "X-Cache": "hit"})
            stats["cache_miss"] += 1
            scope = dict(req.scope); scope["query_string"] = urlencode(q).encode()
            resp = await call_next(Request(scope, req.receive))
            body = b"".join([c async for c in resp.body_iterator])
            cache[key] = (time.time(), body, resp.status_code); cache.move_to_end(key)
            while len(cache) > MAX_CACHE: cache.popitem(last=False)
        locks.pop(key, None)
        return Response(body, status_code=resp.status_code, media_type="application/json", headers={"Cache-Control": f"public, max-age={int(t)}", "X-Cache": "miss", "X-Content-Type-Options": "nosniff"})
    return stats
