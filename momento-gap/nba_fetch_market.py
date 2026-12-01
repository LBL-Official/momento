"""PRIVATE market layer source for NBA: Kalshi KXNBATOTAL ladders from public 1-minute candlesticks (unauthenticated GETs, polite spacing).
Resumable: one gz-json per game under ~/MomentoArchive/gap/nba_candles/. Output is Kalshi-derived: never committed, never published.
usage: python nba_fetch_market.py [limit]"""
import gzip, json, os, sys, time, urllib.error, urllib.parse, urllib.request
import pandas as pd

KAL = "https://external-api.kalshi.com/trade-api/v2"
ROOT = os.path.expanduser("~/MomentoArchive/gap")
OUT = ROOT + "/nba_candles"
S = {"t": 0.0, "gap": 0.8, "ok": 0, "n429": 0}
MON = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]


def get(path, params=None, tries=8):
    url = KAL + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for i in range(tries):
        w = S["gap"] - (time.time() - S["t"])
        if w > 0: time.sleep(w)
        S["t"] = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "momento-research-backfill/1.0"}), timeout=40) as r:
                S["ok"] += 1
                if S["ok"] % 40 == 0: S["gap"] = max(0.8, S["gap"] - 0.05)
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 429: S["n429"] += 1; S["gap"] = min(3.0, S["gap"] + 0.2); time.sleep(2); continue
            if e.code >= 500: time.sleep(min(60, 2 ** (i + 1))); continue
            if e.code == 404: return None
            raise
        except Exception: time.sleep(min(30, 2 ** (i + 1)))
    raise RuntimeError("failed " + url)


def slim(c):
    f = lambda x: None if x in (None, "") else round(float(x), 4)
    return [c["end_period_ts"], f(c["yes_bid"].get("close_dollars")), f(c["yes_ask"].get("close_dollars"))]


def suffix(d, away, home):
    y, m, dd = d.split("-")
    return f"{y[2:]}{MON[int(m) - 1]}{dd}{away}{home}"


def events():
    f = ROOT + "/nba_events.json"
    if os.path.exists(f): return json.load(open(f))
    out, cur = {}, None
    while True:
        r = get("/events", {"series_ticker": "KXNBATOTAL", "with_nested_markets": "true", "limit": 200, **({"cursor": cur} if cur else {})})
        for e in r["events"]: out[e["event_ticker"]] = [{"ticker": m["ticker"], "strike": m.get("floor_strike"), "result": m.get("result"), "status": m.get("status")} for m in e.get("markets", [])]
        cur = r.get("cursor")
        if not cur: break
    json.dump(out, open(f, "w")); return out


def main(limit=None):
    os.makedirs(OUT, exist_ok=True)
    D = pd.read_parquet(ROOT + "/nba_states.parquet"); D = D[D.season == "2026-27"]
    part = os.environ.get("PART")                                   # "i/n": this process takes every n-th game starting at i (parallel polite workers)
    if part:
        i, n_ = map(int, part.split("/")); D = D.iloc[i::n_]
    ev = events(); print(len(ev), "events", flush=True)
    n = 0
    for g in D.itertuples():
        et = "KXNBATOTAL-" + suffix(g.date, g.away, g.home)
        out = f"{OUT}/{g.id}.json.gz"
        if os.path.exists(out): continue
        try: os.close(os.open(out + ".lock", os.O_CREAT | os.O_EXCL))
        except FileExistsError: continue
        if et not in ev:
            json.dump({"missing": et}, open(out + ".miss", "w")); continue
        th = int(g.t_half); res = {}
        near = [m for m in ev[et] if m['strike'] is not None and abs(m['strike'] - 2 * g.H1) <= 22]   # ladder window around the pace-only projection
        for m in near:
            kind = "series"
            r = get(f"/series/KXNBATOTAL/markets/{m['ticker']}/candlesticks", {"start_ts": th - 900, "end_ts": th + 9000, "period_interval": 1})
            if r is None or not r.get("candlesticks"):
                r = get(f"/historical/markets/{m['ticker']}/candlesticks", {"start_ts": th - 900, "end_ts": th + 9000, "period_interval": 1}); kind = "historical"
            res[m["ticker"]] = dict(strike=m["strike"], result=m["result"], kind=kind, c=[slim(c) for c in (r or {}).get("candlesticks", [])])
        with gzip.open(out + ".tmp", "wt") as f: json.dump(dict(event=et, t_half=th, markets=res), f)
        os.rename(out + ".tmp", out); n += 1
        if n % 10 == 0: print(n, g.id, S["gap"], S["n429"], flush=True)
        if limit and n >= limit: break


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else None)
