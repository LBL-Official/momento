"""READ-ONLY: pull fills, orders, positions, settlements for the UCSB-Lehigh totals ladder. Signed GETs only (guard refuses any other method)."""
import json, sys, time
from pathlib import Path
sys.path.insert(0, "/Users/user/Desktop/Momento/deploy")
import kalshi_common as kc
OUT = Path(__file__).resolve().parents[1] / "out"
kc.HOST = "api.elections.kalshi.com"
k = kc.connect(awake=False); real = k.call
def g(method, path, *a, **kw):
    assert method == "GET" and "/portfolio/" in path, "read-only"
    return real(method, path, *a, **kw)
k.call = g
def get(path):
    for _ in range(6):
        st, d = k.call("GET", path)
        if st == 429: time.sleep(1.5); continue
        return st, d
    return st, d
res = {}
for name, p in [("fills", "/trade-api/v2/portfolio/fills?limit=1000&min_ts=1795800000"),
                ("orders", "/trade-api/v2/portfolio/orders?limit=1000&min_ts=1795800000"),
                ("positions", "/trade-api/v2/portfolio/positions?limit=1000&settlement_status=all"),
                ("settlements", "/trade-api/v2/portfolio/settlements?limit=1000&min_ts=1795800000")]:
    st, d = get(p); res[name] = (st, d); time.sleep(0.4)
    print(name, st, {kk: (len(v) if isinstance(v, list) else v) for kk, v in (d or {}).items()} if isinstance(d, dict) else d)
json.dump(res, open(OUT / "ucsb_account_raw.json", "w"))
