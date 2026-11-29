"""Game catalog: h2pace games (prints, ~1 Hz L1, play-by-play) and ladder-recorder games (sizes, ~2 s, quote-cross fills only), with Pinnacle coverage."""
from __future__ import annotations
import json, threading, time
from pathlib import Path
import pandas as pd
import feed, pin
from stats import Stats

CACHE = Path.home() / "MomentoArchive" / "momento-replay" / "catalog_ld.json"
_state = {"ld_building": False, "ld_done": 0, "ld_total": 0}

def pin_info(game, agg):
    e = pin.match(game, agg)
    if e is None: return {"matched": False}
    return {"matched": True, "home": e["home"], "away": e["away"], "n_live": e["nl"], "n_rows": e["n"]}

def h2_rows(S: Stats, agg):
    g = pd.read_parquet(feed.H2 / "panel/games.parquet"); g = g[g.final_total.notna() & g.tip_ns.notna()]
    out = []
    for r in g.itertuples():
        suffix = r.event.split("-", 1)[1]; title = r.title or suffix; an, hn = title.split(" at ", 1) if " at " in title else ("", "")
        class _G: pass
        x = _G(); x.tip = float(r.tip_ns) / 1e9; x.home, x.away, x.event_suffix = hn, an, suffix
        h = S.half_row(str(r.espn_id))
        out.append({"id": "h2:" + suffix, "source": "h2", "date": r.sched_date, "label": title, "tip": x.tip, "final_total": float(r.final_total), "gap_half": None if not h else h["gap"],
                    "fidelity": "prints", "pin": pin_info(x, agg), "holdout": r.sched_date >= feed.HOLDOUT_FROM})
    return out

def build_ld_catalog(S: Stats, agg, force=False):
    cached = {}
    if CACHE.exists() and not force:
        try: cached = {c["id"]: c for c in json.load(open(CACHE))}
        except Exception: cached = {}
    evs = feed.ld_events(); _state.update(ld_building=True, ld_done=0, ld_total=len(evs)); out = []
    for date, ev, n in evs:
        gid = f"ld:{date}:{ev.split('-', 1)[1]}"; c = cached.get(gid)
        if c is None or c.get("n") != n:
            try:
                gm = feed.get_game(gid); h = S.half_row(gm.event_suffix)
                c = {"id": gid, "source": "ld", "date": date, "label": gm.event_suffix, "tip": float(gm.tip), "final_total": gm.final_total, "gap_half": None if not h else h["gap"], "fidelity": "quote-cross", "pin": pin_info(gm, agg), "holdout": True, "n": n}
            except Exception as e: c = {"id": gid, "source": "ld", "date": date, "label": ev, "error": str(e), "n": n, "pin": {"matched": False}, "fidelity": "quote-cross", "holdout": True, "tip": 0, "final_total": None, "gap_half": None}
        out.append(c); _state["ld_done"] += 1
    CACHE.parent.mkdir(parents=True, exist_ok=True); json.dump(out, open(CACHE, "w")); _state["ld_building"] = False
    return out
