"""Fetch public data for the 2026 NBA preseason (Oct 3-10): Kalshi 1-minute bid/ask candles + full trade tape per team
market, and ESPN play-by-play (period start/end wall clock). Cached under data/. Read-only public GETs."""
import json, time, urllib.request, datetime as dt
from pathlib import Path
H = "https://api.elections.kalshi.com/trade-api/v2"
D = Path(__file__).resolve().parent / "data"; D.mkdir(exist_ok=True)
ESPN = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"

def get(u, tries=4):
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "momento-research"}), timeout=30) as r:
                return json.load(r)
        except Exception as e:
            if i == tries - 1: raise
            time.sleep(1.5 * (i + 1))

def events():
    out, cur = [], ""
    while True:
        d = get(f"{H}/events?series_ticker=KXNBAGAME&limit=200&with_nested_markets=true" + (f"&cursor={cur}" if cur else ""))
        out += d.get("events", []); cur = d.get("cursor") or ""
        if not cur: return out

def main():
    evs = [e for e in events() if any(f"26OCT{x:02d}" in e["event_ticker"] for x in range(3, 11))]
    (D / "events.json").write_text(json.dumps(evs))
    for e in evs:
        for m in e["markets"]:
            t = m["ticker"]; f = D / f"{t}.json"
            if f.exists(): continue
            ct = int(dt.datetime.fromisoformat(m["close_time"].replace("Z", "+00:00")).timestamp())
            ot = int(dt.datetime.fromisoformat(m["open_time"].replace("Z", "+00:00")).timestamp())
            start = max(ot, ct - 3 * 86400)
            candles = []
            s = start
            while s < ct:
                e2 = min(ct, s + 4000 * 60)
                c = get(f"{H}/series/KXNBAGAME/markets/{t}/candlesticks?start_ts={s}&end_ts={e2}&period_interval=1")
                candles += c.get("candlesticks", []); s = e2
            trades, cur = [], ""
            while True:
                d = get(f"{H}/markets/trades?ticker={t}&limit=1000" + (f"&cursor={cur}" if cur else ""))
                trades += d.get("trades", []); cur = d.get("cursor") or ""
                if not cur: break
            f.write_text(json.dumps({"market": m, "candles": candles, "trades": trades}))
            print(t, len(candles), "candles", len(trades), "trades", flush=True)
    # ESPN
    for day in range(3, 11):
        ds = f"202610{day:02d}"
        f = D / f"espn_{ds}.json"
        if not f.exists():
            f.write_text(json.dumps(get(f"{ESPN}/scoreboard?dates={ds}&seasontype=1")))
        sb = json.loads(f.read_text())
        for ev in sb.get("events", []):
            g = D / f"espn_summary_{ev['id']}.json"
            if not g.exists():
                g.write_text(json.dumps(get(f"{ESPN}/summary?event={ev['id']}")))
                print("espn", ds, ev["shortName"], flush=True)

main()
