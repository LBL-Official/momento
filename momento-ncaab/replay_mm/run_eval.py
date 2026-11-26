"""Driver: ONE schedule-date at a time (loaded once, then forked workers over games). Writes per-game rows to ~/MomentoArchive/ncaab/replay_mm/.
usage: run_eval.py main            -> all predeclared policies x {cons,opt} at latency 1.0, qty 25, DEV+EVAL dates (11-02..11-23)
       run_eval.py extra NAME      -> latency / capacity / depth sensitivities for the chosen policy NAME and for V1"""
import json, multiprocessing as mp, os, sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from replay_mm import data, engine, policies

OUT = Path.home() / "MomentoArchive" / "ncaab" / "replay_mm"; OUT.mkdir(parents=True, exist_ok=True)
DATES = [f"2026-11-{d:02d}" for d in range(3, 24)]
_DAY = None; _JOBS = None

def flat(res, meta):
    r = dict(meta)
    for k, v in res.items():
        if k == "rt":
            for a, b in v.items(): r["rt_" + a.replace("/", "_")] = b
        elif k == "markout":
            for h, (n, d) in v.items(): r[f"mo{h}_num"], r[f"mo{h}_den"] = n, d
        else: r[k] = v
    return r

def work(i):
    row = _DAY.games.loc[i]; out = []
    if not any(t.startswith(row.event + "-") for t in _DAY.q): return out
    G = data.GameData(_DAY, row)
    if len(G.tickers) < 3: return out
    for job in _JOBS:
        pol = job["pol"]; res = engine.run_game(G, pol, qty=job["qty"], lat=job["lat"], fill=job["fill"], taker_depth=job.get("depth"))
        out.append(flat(res, {"date": _DAY.date, "split": data.split_of(_DAY.date), "event": row.event, "policy": pol["name"], "hash": pol["hash"], "fill": job["fill"],
                              "lat": job["lat"], "qty": job["qty"], "depth": job.get("depth") or job["fill"]}))
    return out

def run(jobs, tag, workers=3):
    global _DAY, _JOBS
    _JOBS = jobs; (OUT / tag).mkdir(exist_ok=True); ctx = mp.get_context("fork")
    for d in DATES:
        f = OUT / tag / f"{d}.parquet"
        if f.exists(): continue
        t = time.time(); _DAY = data.Day(d)
        idx = list(_DAY.games.index[_DAY.games.excl == ""])
        with ctx.Pool(workers) as p: rows = [r for part in p.imap_unordered(work, idx, chunksize=2) for r in part]
        pd.DataFrame(rows).to_parquet(f); print(d, len(idx), "games", len(rows), "rows", round(time.time() - t), "s", flush=True)
        _DAY = None

if __name__ == "__main__":
    mode = sys.argv[1]
    pols = policies.all_policies(); by = {p["name"]: p for p in pols}
    if mode == "main":
        jobs = [{"pol": p, "qty": 25, "lat": 1.0, "fill": fl} for p in pols for fl in ("cons", "opt")]
        run(jobs, "main")
    elif mode == "extra":
        chosen = sys.argv[2]; ce, cx, cc = chosen.split("|"); jobs = []
        names = {policies.V1_NAME, chosen} | {f"{ce}|{cx}|{c}" for c in policies.CANCELS}
        for n in names:
            for fl in ("cons", "opt"):
                for lat in (0.5, 1.5, 3.0): jobs.append({"pol": by[n], "qty": 25, "lat": lat, "fill": fl})
        for n in (policies.V1_NAME, chosen):
            for fl in ("cons", "opt"):
                for q in (100, 800): jobs.append({"pol": by[n], "qty": q, "lat": 1.0, "fill": fl})
            jobs.append({"pol": by[n], "qty": 25, "lat": 1.0, "fill": "cons", "depth": "opt"})     # strict prints, L1-sufficient takers
            jobs.append({"pol": by[n], "qty": 25, "lat": 1.0, "fill": "opt", "depth": "cons"})
        run(jobs, "extra")
