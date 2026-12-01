"""Export static game packs for the browser app (no server needed at runtime). READ-ONLY on archives.
  web/data/index.json          catalog (one row per game)
  web/data/stats.json          our stats tables (gap bands, ITM NO, study verdict lines, league priors)
  web/data/games/<id>.json.gz one pack per game: quotes (change-only + 20 s heartbeat), prints, state, plays, moneyline, Pinnacle timeline, real fills
Times are seconds relative to the tip. The pack holds the whole tape; the app enforces no-look-ahead in code (tested)."""
from __future__ import annotations
import gzip, json, sys, shutil
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import feed, pin, catalog
from stats import Stats
from pace_priors import PRIORS
DIST = HERE / "web"; HEART = 20.0

def r2(x): return None if x is None or x != x else round(float(x), 2)
def col(a, tip, nd=2): return [None if (v != v) else round(float(v), nd) for v in a]

def pack(g: feed.Game, tl, S: Stats) -> dict:
    tip = float(g.tip)
    q = []
    for d in g.q:
        ts, nb, na, nbs, nas = d["ts"], d["nb"], d["na"], d["nbs"], d["nas"]
        keep = [0]; last = 0
        for i in range(1, len(ts)):
            ch = not (np.array_equal([nb[i], na[i], nbs[i], nas[i]], [nb[last], na[last], nbs[last], nas[last]], equal_nan=True))
            if ch or ts[i] - ts[keep[-1]] >= HEART: keep.append(i); last = i
        ix = np.array(keep)
        o = {"t": col(ts[ix] - tip, 0), "nb": col(nb[ix], 0, 1), "na": col(na[ix], 0, 1)}
        if g.sizes_known: o["nbs"] = col(nbs[ix], 0, 0); o["nas"] = col(nas[ix], 0, 0)
        q.append(o)
    pr = [None if p is None or len(p["ts"]) == 0 else {"t": col(p["ts"] - tip, 0), "px": col(p["px"], 0, 1), "c": col(p["cnt"], 0, 2)} for p in g.pr]
    st = {"t": col(g.st["ts"] - tip, 0), "per": [int(x) for x in g.st["period"]], "clk": col(g.st["clk"], 0, 1), "h": [int(x) for x in g.st["home"]], "a": [int(x) for x in g.st["away"]]}
    plays = []
    for p in g.plays:
        tx = p["text"].lower()
        plays.append({"t": round(p["t"] - tip, 2), "per": p["period"], "clock": p["clock"], "type": p["type"], "text": p["text"], "h": p["home"], "a": p["away"], "sc": int(p["scoring"]), "pts": p["pts"],
                      "shoot": int(p["shoot"]), "ft": int("free throw" in tx), "three": int("three point" in tx or "3-point" in tx or "three-point" in tx), "to": int("timeout" in p["type"].lower().replace(" ", ""))})
    ml = {}
    for k, m in (g.ml or {}).items(): ml[k] = {"t": col(m["ts"] - tip, 0), "yb": col(m["yb"], 0, 1), "ya": col(m["ya"], 0, 1)}
    pn = None
    if tl is not None and tl.rows:
        pn = {"meta": tl.meta, "t": [round(r[0] - tip, 1) for r in tl.rows], "ml": [None if r[1] is None else round(r[1], 4) for r in tl.rows], "tot": [{str(k): round(v, 4) for k, v in r[2].items()} for r in tl.rows],
              "sp": [{str(k): round(v, 4) for k, v in r[3].items()} for r in tl.rows], "live": [int(r[5]) for r in tl.rows], "susp": [int(r[4]) for r in tl.rows]}
    key = g.espn_id if g.source == "h2" else g.event_suffix
    hr = S.half_row(key)
    return {"v": 1, "id": g.id, "source": g.source, "title": g.title, "date": g.date, "event_suffix": g.event_suffix, "home": g.home, "away": g.away, "tip": tip, "t0": round(g.t0 - tip, 1), "t1": round(g.t1 - tip, 1),
            "final_total": g.final_total, "holdout": bool(g.holdout), "sizes_known": bool(g.sizes_known), "has_prints": bool(g.has_prints), "note": g.note, "n_block": int(getattr(g, "n_block", 0)),
            "contracts": getattr(g, "contracts", None) or [{"m": "total", "k": k, "side": None, "tk": t} for k, t in zip(g.strikes, g.tickers)], "strikes": g.strikes, "no_wins": [None if v is None else bool(v) for v in g.no_wins], "q": q, "pr": pr, "st": st, "plays": plays, "ml": ml, "pin": pn, "half_row": hr, "machine": None,
            "real_fills": [{**f, "t": round(f["t"] - tip, 1)} for f in S.real_fills(g.event_suffix)]}

def main(only=None):
    S = Stats(); agg = pin.build_index(); (DIST / "data" / "games").mkdir(parents=True, exist_ok=True)
    rows = catalog.h2_rows(S, agg) + catalog.build_ld_catalog(S, agg)
    if only: rows = [r for r in rows if r["id"] in only]
    out = []; tot = 0
    for r in rows:
        if r.get("error") or not r.get("final_total"): continue
        p = DIST / "data" / "games" / (r["id"].replace(":", "_") + ".json.gz")
        try:
            g = feed.get_game(r["id"]); e = pin.match(g, agg); tl = pin.load_timeline(e, g.t0, g.t1) if e else None
            raw = json.dumps(pack(g, tl, S), separators=(",", ":"), allow_nan=False).encode()
        except Exception as ex: print("skip", r["id"], ex); continue
        p.write_bytes(gzip.compress(raw, 6)); tot += p.stat().st_size
        out.append({k: v for k, v in r.items() if k != "n"} | {"file": "data/games/" + p.name, "kb": round(p.stat().st_size / 1024)})
    out.sort(key=lambda r: (r["date"], r.get("tip") or 0), reverse=True)
    (DIST / "data" / "index.json").write_text(json.dumps({"games": out, "built": __import__("time").time()}, separators=(",", ":")))
    sts = {"bands": S.bands, "itm_by_band": S.itm, "itm_all": S.itm_all, "span": S.span, "notes": S.notes, "priors": PRIORS}
    (DIST / "data" / "stats.json").write_text(json.dumps(sts, separators=(",", ":")))
    print(len(out), "games", round(tot / 1e6, 1), "MB")

if __name__ == "__main__": main(set(sys.argv[1:]) or None)
