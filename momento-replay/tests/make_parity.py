"""Generate tests/js/fixtures/parity.json: the Python reference engine (fills.py) run on the exported packs; the JS engine must reproduce it exactly."""
import gzip, json, sys, math
from pathlib import Path
import numpy as np
HERE = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(HERE))
from fills import Engine

class RelFeed:
    def __init__(self, p):
        self.p = p; self.strikes = p["strikes"]; self.has_prints = p["has_prints"]; self.sizes_known = p["sizes_known"]
        A = lambda a: np.array([np.nan if v is None else v for v in a], float)
        self.q = [{k: A(v) for k, v in d.items()} for d in p["q"]]
        self.pr = [None if d is None else {k: A(v) for k, v in d.items()} for d in p["pr"]]
    def l1(self, s, t):
        q = self.q[s]; i = int(np.searchsorted(q["t"], t, side="right")) - 1
        if i < 0: return None, None, None, None
        g = lambda k: None if k not in q or np.isnan(q[k][i]) else float(q[k][i])
        return g("nb"), g("na"), g("nbs"), g("nas")
    def prints_between(self, s, a, b):
        p = self.pr[s]
        if p is None: return []
        i0, i1 = int(np.searchsorted(p["t"], a, side="right")), int(np.searchsorted(p["t"], b, side="right"))
        return [(i, float(p["t"][i]), float(p["px"][i]), float(p["c"][i])) for i in range(i0, i1)]
    def snapshots_between(self, s, a, b):
        q = self.q[s]; i0, i1 = int(np.searchsorted(q["t"], a, side="right")), int(np.searchsorted(q["t"], b, side="right"))
        g = lambda k, i: None if k not in q or np.isnan(q[k][i]) else float(q[k][i])
        return [(float(q["t"][i]), g("nb", i), g("na", i), g("nbs", i), g("nas", i)) for i in range(i0, i1)]

def run(pack_file, scen):
    p = json.loads(gzip.open(HERE / "tests/js/fixtures" / pack_file).read()); f = RelFeed(p); out = {}
    for b in ("cons", "opt"):
        e = Engine(f, b, lat=1.0, ambig=1.0, qa_default=scen.get("qa", 0)); e.start(scen["start"])
        for a in scen["actions"]:
            e.advance(a["t"])
            if a["kind"] == "place": e.place(a["t"], a["s"], a["side"], a["px"], a["qty"])
            elif a["kind"] == "cancel": e.cancel(a["t"], a["oid"])
            else: e.take(a["t"], a["s"], a["side"], a["qty"], a["limit"])
        e.advance(scen["end"])
        s = e.summary(scen["end"]); fills = [[x["t"], x["s"], x["side"], x["px"], x["qty"], x["maker"], x["fee"], x["how"]] for x in e.fills]
        out[b] = {"fills": fills, "cash": s["cash"], "fees": s["fees"], "realized": s["realized"], "total": s["total"], "maxdd": s["max_dd"], "underwater": s["underwater_s"], "neq": len(e.eq), "last_eq": e.eq[-1][1] if e.eq else None,
                  "statuses": {str(k): o.view()["status"] for k, o in e.orders.items()}}
    return out

def mid(p, s, t):
    f = RelFeed(p); nb, na, *_ = f.l1(s, t); return nb, na

h2 = json.loads(gzip.open(HERE / "tests/js/fixtures/h2_26NOV16CLMBNW.json.gz").read()); half = next(h2["st"]["t"][i] for i, x in enumerate(h2["st"]["per"]) if x >= 2)
ld = json.loads(gzip.open(HERE / "tests/js/fixtures/ld_2026-11-26_26NOV26GTWNTEX.json.gz").read()); half2 = next(ld["st"]["t"][i] for i, x in enumerate(ld["st"]["per"]) if x >= 2)
sc1 = {"qa": 300, "start": -120, "end": half + 2400, "actions": [
    {"kind": "place", "t": half + 1.3, "s": 3, "side": "bid", "px": 44, "qty": 200}, {"kind": "place", "t": half + 1.3, "s": 4, "side": "bid", "px": 59, "qty": 100},
    {"kind": "place", "t": half + 1.3, "s": 3, "side": "offer", "px": 60, "qty": 150}, {"kind": "take", "t": half + 300.4, "s": 5, "side": "buy", "qty": 50, "limit": 80},
    {"kind": "cancel", "t": half + 900.2, "oid": 5}, {"kind": "place", "t": half + 905.7, "s": 3, "side": "bid", "px": 40, "qty": 70}]}
sc2 = {"start": -120, "end": half2 + 1800, "actions": [
    {"kind": "place", "t": half2 + 3.0, "s": 6, "side": "bid", "px": 39, "qty": 300}, {"kind": "take", "t": half2 + 60.0, "s": 6, "side": "buy", "qty": 100, "limit": 60},
    {"kind": "place", "t": half2 + 100.0, "s": 7, "side": "offer", "px": 70, "qty": 100}]}
fx = {"h2": {"pack": "h2_26NOV16CLMBNW.json.gz", "scen": sc1, "expect": run("h2_26NOV16CLMBNW.json.gz", sc1)}, "ld": {"pack": "ld_2026-11-26_26NOV26GTWNTEX.json.gz", "scen": sc2, "expect": run("ld_2026-11-26_26NOV26GTWNTEX.json.gz", sc2)}}
(HERE / "tests/js/fixtures/parity.json").write_text(json.dumps(fx))
print({k: {b: (len(v["expect"][b]["fills"]), round(v["expect"][b]["total"], 2)) for b in ("cons", "opt")} for k, v in fx.items()})
