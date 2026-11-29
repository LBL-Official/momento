"""READ-ONLY: fills, settlements and orders from the production account since 2026-10-01 (signed GETs only; a guard refuses any other method)."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, "/Users/user/Desktop/Momento/deploy")
import kalshi_common as kc
OUT = Path(__file__).resolve().parents[1] / "out"; kc.HOST = "api.elections.kalshi.com"
k = kc.connect(awake=False); real = k.call
def g(method, path, *a, **kw):
    assert method == "GET" and "/portfolio/" in path, "read-only"
    return real(method, path, *a, **kw)
k.call = g
MIN = 1790812800   # 2026-10-01
def pages(name, key, extra=""):
    out, cur = [], None
    while True:
        p = f"/trade-api/v2/portfolio/{name}?limit=1000&min_ts={MIN}{extra}" + (f"&cursor={cur}" if cur else "")
        for _ in range(8):
            st, d = k.call("GET", p)
            if st == 429: time.sleep(1.5); continue
            break
        if st != 200: raise SystemExit(f"{name}: {st}")
        out += d.get(key, []); cur = d.get("cursor")
        if not cur: break
        time.sleep(0.3)
    return out
res = {"fills": pages("fills", "fills"), "settlements": pages("settlements", "settlements"), "orders": pages("orders", "orders")}
json.dump(res, open(OUT / "account_raw.json", "w")); print({k_: len(v) for k_, v in res.items()})
