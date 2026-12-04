"""Kalshi winner-market quotes at forecast time (T-12 h) and at close, from Kalshi PUBLIC candlesticks (GET only, about 1 req/s), for
finished games whose Kalshi event is mapped to an ESPN game id in the archive registry (copied read-only from hz-1).
The archive topbook on hz-1 only holds the current day, so history comes from the public candle endpoint (the same one graphento uses).
  p_home = home YES mid normalised with the away YES mid (the same rule as kalshi_archive.ArchiveQuoteSource); mid = (bid_close+ask_close)/2.
  at_forecast = last bar ending <= cutoff (hourly bars over [cutoff-6h, cutoff]); closing = last 1-minute bar ending <= tip (over [tip-40min, tip]).
Writes JSONL: {gid, ticker_home, at_forecast:{p_home, bar_end_ts, age_min, ...}|null, closing:{...}|null}. Resumable."""
from __future__ import annotations

import argparse, datetime as dt, json, sys, time, urllib.parse, urllib.request  # noqa: E401
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
UA = "momento-ncaab-compare/0.1"
_last = [0.0]
_429 = [0]


def get(path: str, params: dict) -> dict | None:
    dt_ = time.time() - _last[0]
    if dt_ < 0.9:
        time.sleep(0.9 - dt_)
    url = KALSHI + path + "?" + urllib.parse.urlencode(params)
    for attempt in range(3):
        try:
            _last[0] = time.time()
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 429:
                _429[0] += 1
                time.sleep(5 * (attempt + 1))
                continue
            return None
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return None


def bars(series: str, ticker: str, start: float, end: float, interval: int) -> list[dict]:
    for p in (f"/series/{series}/markets/{ticker}/candlesticks", f"/historical/markets/{ticker}/candlesticks"):
        d = get(p, {"start_ts": int(start), "end_ts": int(end), "period_interval": interval})
        if d and d.get("candlesticks"):
            out = []
            for c in d["candlesticks"]:
                def px(o, k):
                    o = o or {}
                    v = o.get(k) if o.get(k) is not None else o.get(k + "_dollars")
                    return float(v) / 100.0 if v not in (None, "") and "_dollars" not in k and o.get(k) is not None else (float(v) if v not in (None, "") else None)
                out.append({"end": int(c["end_period_ts"]), "bid": px(c.get("yes_bid"), "close"), "ask": px(c.get("yes_ask"), "close")})
            return out
    return []


def last_quote(bs: list[dict], limit_ts: int) -> dict | None:
    ok = [b for b in bs if b["end"] <= limit_ts and b["bid"] is not None and b["ask"] is not None and b["ask"] > 0 and b["ask"] >= b["bid"]]
    if not ok:
        return None
    b = max(ok, key=lambda x: x["end"])
    return {"mid": (b["bid"] + b["ask"]) / 2.0, "bid": b["bid"], "ask": b["ask"], "bar_end_ts": b["end"], "age_min": (limit_ts - b["end"]) / 60.0}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--registry", required=True)
    ap.add_argument("--forecasts", required=True, help="forecasts.jsonl (to take the finished game list, tip and cutoff)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    from ncaab_machine import kalshi_archive as KA
    mp = KA.load_mapping(Path(a.registry))
    games = {}
    for line in Path(a.forecasts).read_text().splitlines():
        r = json.loads(line)
        games[r["gid"]] = (r["tip"], r["cutoff"])
    out = Path(a.out)
    done = {json.loads(x)["gid"] for x in out.read_text().splitlines()} if out.exists() else set()
    todo = [g for g in games if g in mp and g not in done]
    print(f"{len(games)} games, {sum(1 for g in games if g in mp)} mapped, {len(todo)} to fetch", flush=True)
    with out.open("a") as fh:
        for i, g in enumerate(sorted(todo, key=lambda x: games[x][0])):
            tip = dt.datetime.fromisoformat(games[g][0]).timestamp()
            cut = dt.datetime.fromisoformat(games[g][1]).timestamp()
            m = mp[g]
            res = {"gid": g, "game_key": m["game_key"], "ticker_home": m["home_ticker"], "mapping_confidence": m["mapping_confidence"]}
            q = {}
            for side, t in (("home", m["home_ticker"]), ("away", m["away_ticker"])):
                series = t.split("-")[0]
                q[side] = {"fc": last_quote(bars(series, t, cut - 6 * 3600, cut, 60), int(cut)), "close": last_quote(bars(series, t, tip - 2400, tip, 1), int(tip))}
            for key, label in (("fc", "at_forecast"), ("close", "closing")):
                h, aw = q["home"][key], q["away"][key]
                if h is None:
                    res[label] = None
                    continue
                am = aw["mid"] if aw is not None else None
                p = h["mid"] / (h["mid"] + am) if am is not None and h["mid"] + am > 0 else h["mid"]
                res[label] = {"p_home": p, "home_mid_raw": h["mid"], "away_mid": am, "home_bid": h["bid"], "home_ask": h["ask"], "age_min": h["age_min"],
                              "bar_end_ts": h["bar_end_ts"]}
            fh.write(json.dumps(res) + "\n")
            fh.flush()
            if i % 50 == 0:
                print(i, len(todo), flush=True)


if __name__ == "__main__":
    main()
