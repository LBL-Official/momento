"""Pinnacle (pinnodds recordings) aligned to the replay clock by RECEIPT time. Read-only on ~/MomentoArchive/divergence/data/pinnacle_basketball.
De-vig = power method (divergence.core.devig_power). Pinnacle lines are fair PROBABILITIES, not offered prices. A row is used only if rt <= replay t."""
from __future__ import annotations
import glob, gzip, json, pickle, re, sys, time
from bisect import bisect_right
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "divergence" / "backend"))
from divergence.core import pin_ladder, unpack, same_team, norm            # noqa: E402

PIN_DIR = Path.home() / "MomentoArchive" / "divergence" / "data" / "pinnacle_basketball"
IDX_PATH = Path.home() / "MomentoArchive" / "momento-replay" / "pin_index.pkl"
STALE_S = 120.0
_ROW = re.compile(r'^\{"k":"(live|pre)","rt":([0-9.]+),"ev":\{"event_id":(\d+).{0,160}?"league_name":"NCAA","starts":"([^"]+)".{0,80}?"home":"((?:[^"\\]|\\.)*)","away":"((?:[^"\\]|\\.)*)"')

def _hour_ts(name: str) -> float:
    return datetime.strptime(name[:11], "%Y%m%d-%H").replace(tzinfo=timezone.utc).timestamp()

def build_index() -> dict:
    """{(home, away, starts_date): {"home","away","starts","ids":set,"first","last","n"}} for NCAA events. Incremental by (file, size)."""
    old = {}
    if IDX_PATH.exists():
        try: old = pickle.load(open(IDX_PATH, "rb"))
        except Exception: old = {}
    files = old.get("files", {}); per_file = old.get("per_file", {})
    for p in sorted(glob.glob(str(PIN_DIR / "*.jsonl.gz"))):
        sz = Path(p).stat().st_size
        if files.get(p) == sz: continue
        ev = {}
        try:
            with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if '"NCAA"' not in line[:400]: continue
                    m = _ROW.match(line)
                    if not m: continue
                    k, rt, eid, starts, home, away = m.groups(); rt = float(rt)
                    e = ev.setdefault(eid, {"home": home, "away": away, "starts": starts, "first": rt, "last": rt, "n": 0, "nl": 0}); e["last"] = rt; e["n"] += 1; e["nl"] += (k == "live")
        except (EOFError, OSError): pass
        per_file[p] = ev; files[p] = sz
    agg: dict = {}
    for p, ev in per_file.items():
        for eid, e in ev.items():
            key = (norm(e["home"]), norm(e["away"]), e["starts"][:10]); a = agg.setdefault(key, {"home": e["home"], "away": e["away"], "starts": e["starts"], "ids": set(), "first": e["first"], "last": e["last"], "n": 0, "nl": 0})
            a["ids"].add(int(eid)); a["first"] = min(a["first"], e["first"]); a["last"] = max(a["last"], e["last"]); a["n"] += e["n"]; a["nl"] += e.get("nl", 0)
    IDX_PATH.parent.mkdir(parents=True, exist_ok=True); pickle.dump({"files": files, "per_file": per_file, "agg": agg}, open(IDX_PATH, "wb"), protocol=5)
    return agg

def _sub(code: str, name: str) -> bool:
    n = re.sub(r"[^a-z]", "", name.lower()); it = iter(n); return all(c in it for c in code.lower())

def match(game, agg: dict) -> dict | None:
    """Pinnacle event for this Kalshi game: team names (title) or, for the recorder source, event-code subsequence match, within +-5 h of the tip."""
    best = None
    for key, a in agg.items():
        st = datetime.fromisoformat(a["starts"].replace("Z", "+00:00")).timestamp()
        d = abs(st - game.tip)
        if d > 5 * 3600: continue
        if game.home and game.away: ok = same_team(a["home"], game.home) and same_team(a["away"], game.away)
        else:
            codes = re.sub(r"^\d{2}[A-Z]{3}\d{2}", "", game.event_suffix)
            ok = any(_sub(codes[:i], a["away"]) and _sub(codes[i:], a["home"]) for i in range(2, len(codes) - 1))
        if ok and (best is None or d < best[0]): best = (d, a)
    return None if best is None else best[1]

class Timeline:
    """Pinnacle full-game ladders of one game: rows (rt, ml_home_fair, {total N: P(over)}, {home spread h: P(home covers)}, suspended)."""
    def __init__(self, rows, meta): self.rows, self.ts, self.meta = rows, [r[0] for r in rows], meta
    def at(self, t):
        i = bisect_right(self.ts, t) - 1
        return None if i < 0 else (self.rows[i], t - self.ts[i])

def load_timeline(agg_entry: dict, t0: float, t1: float) -> Timeline:
    ids = agg_entry["ids"]; pats = [f'"event_id":{i},' for i in ids]; rows = []
    lo, hi = t0 - 3600, t1 + 600
    for p in sorted(glob.glob(str(PIN_DIR / "*.jsonl.gz"))):
        h = _hour_ts(Path(p).name)
        if h + 3600 < lo or h > hi: continue
        try:
            with gzip.open(p, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if not any(q in line[:260] for q in pats): continue
                    try: r = json.loads(line)
                    except ValueError: continue
                    if r.get("k") not in ("live", "pre"): continue
                    rt = r["rt"]
                    if rt > hi or rt < lo: continue
                    lad = pin_ladder(r["ev"]).get("fg")
                    if not lad: continue
                    u = unpack(lad); rows.append((rt, u["ml"], u["tot"], u["sp"], u["susp"], r["k"] == "live"))
        except (EOFError, OSError): continue
    rows.sort(key=lambda x: x[0]); out = []
    for r in rows:                         # downsample to >= 1 s, keep the latest of equal stamps
        if out and r[0] - out[-1][0] < 1.0: continue
        out.append(r)
    return Timeline(out, {"home": agg_entry["home"], "away": agg_entry["away"], "starts": agg_entry["starts"], "event_ids": sorted(ids), "n_live": agg_entry.get("nl", 0)})

def cross50(points):
    """points: [(x, p)] -> x where p crosses 0.5 (linear), p assumed decreasing in x; None if no crossing."""
    pts = sorted(points)
    for (x0, p0), (x1, p1) in zip(pts, pts[1:]):
        if p0 >= 0.5 >= p1 and p0 != p1: return x0 + (p0 - 0.5) / (p0 - p1) * (x1 - x0)
    return None

def fair_over(tot: dict, K: float):
    """P(total > K) from Pinnacle: exact half-point line if posted, else linear interpolation between the two nearest posted lines (flagged), else None."""
    if not tot: return None, None
    if K in tot: return tot[K], "exact"
    ks = sorted(tot); lo = [k for k in ks if k < K]; hi = [k for k in ks if k > K]
    if not lo or not hi: return None, None
    a, b = lo[-1], hi[0]
    if b - a > 3.0: return None, None
    return tot[a] + (tot[b] - tot[a]) * (K - a) / (b - a), "interp"

def view(tl: Timeline | None, t: float, kal_I: float | None, kal_ml_home: float | None):
    """Pinnacle block of the frame. kal_I = Kalshi-implied total (50% crossing); kal_ml_home = Kalshi home YES mid in cents."""
    if tl is None or not tl.rows: return {"covered": False, "note": "No Pinnacle coverage for this game (no matching event in the pinnodds recordings)."}
    r = tl.at(t)
    if r is None: return {"covered": True, "live": False, "note": f"Pinnacle not yet recorded at this time (first row {tl.ts[0] - t:.0f} s ahead).", "meta": tl.meta}
    (rt, ml, tot, sp, susp, live), age = r; age = float(age)
    out = {"covered": True, "age": round(age, 1), "live": bool(live), "stale": age > STALE_S, "suspended": bool(susp), "meta": tl.meta, "ml_home": None if ml is None else round(100 * ml, 2)}
    line = cross50([(k, p) for k, p in tot.items()]); out["total_line"] = None if line is None else round(line, 2)
    if line is None: out["note"] = "Pinnacle totals board has no 50% crossing at this moment" if tot else "Pinnacle has no totals posted at this moment"
    if line is not None and kal_I is not None: out["gap_pts"] = round(kal_I - line, 2)
    if ml is not None and kal_ml_home is not None: out["ml_gap_pp"] = round(kal_ml_home - 100 * ml, 2)
    ms = cross50([(-h, p) for h, p in sp.items()]) if sp else None
    out["home_margin_line"] = None if ms is None else round(ms, 2)    # x = -h is the home margin: the 50% crossing IS the home margin median
    if not tl.meta.get("n_live"): out["note"] = "PREGAME line only: the pinnodds live in-play board was not recorded for this game (recordings carry live rows from ~2026-11-24)."; out["pregame_only"] = True
    elif out["stale"]: out["note"] = f"Pinnacle row is {age:.0f} s old (stale)"
    return out
