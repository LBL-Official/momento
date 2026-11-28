"""READ-ONLY: pull the owner's production fills and settlements for NCAAB basketball markets into ~/MomentoArchive/momento-ncaab/mytrades/ (outside the repo).
Signed GETs only (a guard refuses any other method); no order endpoint is ever called. Usage: pull_fills.py [min_date YYYY-MM-DD]"""
import datetime as dt, json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "deploy"))
import kalshi_common as kc

OUT = Path.home() / "MomentoArchive" / "momento-ncaab" / "mytrades"; OUT.mkdir(parents=True, exist_ok=True)

def main():
    min_d = sys.argv[1] if len(sys.argv) > 1 else "2026-11-01"
    kc.HOST = "api.elections.kalshi.com"
    k = kc.connect(awake=False); real_call = k.call
    def guarded(method, path, *a, **kw):
        assert method == "GET" and "/portfolio/" in path, "read-only"
        return real_call(method, path, *a, **kw)
    k.call = guarded
    min_ts = int(dt.datetime.fromisoformat(min_d).replace(tzinfo=dt.UTC).timestamp())
    fills, cur = [], None
    while True:
        p = f"/trade-api/v2/portfolio/fills?limit=1000&min_ts={min_ts}" + (f"&cursor={cur}" if cur else "")
        st, d = k.call("GET", p)
        if st == 429: time.sleep(1.5); continue
        if st != 200: raise SystemExit(f"fills read refused: {st}")
        fills += d.get("fills", []); cur = d.get("cursor")
        if not cur: break
        time.sleep(0.3)
    ours = [f for f in fills if "KXNCAAMB" in (f.get("ticker") or "") or "KXNCAAMB" in (f.get("market_ticker") or "")]
    (OUT / "fills.json").write_text(json.dumps(ours))
    print(len(fills), "fills since", min_d, "->", len(ours), "NCAAB basketball ->", OUT / "fills.json")

if __name__ == "__main__": main()
