"""Build the per-UTC-hour pull jobs (tickers + time range) for the archive filter. Usage: make_jobs.py windows.json jobs.json MIN_DATE"""
import json, sys, collections, datetime as dt
W = json.load(open(sys.argv[1])); MIN = sys.argv[3]
LOOK = 90 * 60 * 10**9            # state lookback: the last book change before halftime may be in the first half
POST = 3 * 60 * 10**9
jobs = collections.defaultdict(lambda: {"tickers": set(), "lo": None, "hi": None})
games = 0
for g in W:
    if not (g["halftime_ns"] and g["media_ns"] and g["media_ns"] > g["halftime_ns"]): continue
    d = dt.datetime.fromtimestamp(g["halftime_ns"] / 1e9, dt.timezone.utc).strftime("%Y-%m-%d")
    if d < MIN: continue
    games += 1
    lo, hi = g["halftime_ns"] - LOOK, g["media_ns"] + POST
    t = lo - lo % (3600 * 10**9)
    while t <= hi:
        k = dt.datetime.fromtimestamp(t / 1e9, dt.timezone.utc).strftime("%Y-%m-%d|%H")
        j = jobs[k]; j["tickers"] |= {g["home_ticker"], g["away_ticker"]}
        j["lo"] = lo if j["lo"] is None else min(j["lo"], lo); j["hi"] = hi if j["hi"] is None else max(j["hi"], hi)
        t += 3600 * 10**9
out = [{"date": k.split("|")[0], "hour": k.split("|")[1], "tickers": sorted(v["tickers"]), "lo": v["lo"], "hi": v["hi"]} for k, v in sorted(jobs.items(), reverse=True)]
json.dump(out, open(sys.argv[2], "w"))
print("games", games, "hour jobs", len(out), "tickers max", max(len(o["tickers"]) for o in out))
