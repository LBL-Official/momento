"""MOMENTO REPLAY: interactive market-maker replay of a past NCAAB game. http://127.0.0.1:3781
READ-ONLY on every archive; places NO real or demo orders and never calls an order endpoint (this process has no order code and no Kalshi credentials).
Everything the 'game' fills is a SIMULATION built on stated assumptions (see fills.py): an assumed fill is not a fill."""
from __future__ import annotations
import json, sys, threading, time, uuid
from pathlib import Path
from fastapi import FastAPI, HTTPException, Body
from fastapi.responses import FileResponse, JSONResponse
import uvicorn
HERE = Path(__file__).resolve().parent; sys.path.insert(0, str(HERE))
import feed, pin, catalog
from stats import Stats
from session import Session

PORT = 3781; ROOT = HERE.parent
app = FastAPI(title="momento-replay")
S = Stats(); AGG = pin.build_index(); H2 = catalog.h2_rows(S, AGG); LD = []; TL: dict = {}; SESS: dict = {}; LOCK = threading.RLock()

def _ld_bg():
    global LD
    try: LD = catalog.build_ld_catalog(S, AGG)
    except Exception as e: print("ld catalog failed", e)
threading.Thread(target=_ld_bg, daemon=True).start()

def _clean(o):
    import numpy as np
    if isinstance(o, dict): return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)): return [_clean(v) for v in o]
    if isinstance(o, (np.floating,)): return None if np.isnan(o) else float(o)
    if isinstance(o, float): return None if o != o else o
    if isinstance(o, (np.integer,)): return int(o)
    if isinstance(o, (np.bool_,)): return bool(o)
    return o
def J(o): return JSONResponse(_clean(o))

def sess(sid) -> Session:
    s = SESS.get(sid)
    if s is None: raise HTTPException(404, "unknown session")
    return s

@app.get("/")
def index(): return FileResponse(HERE / "web" / "index.html")
@app.get("/logo.png")
def logo(): return FileResponse(ROOT / "logos" / "Momento-Logo-V1.png")
@app.get("/api/health")
def health(): return J({"ok": True, "h2": len(H2), "ld": len(LD), "ld_build": catalog._state, "orders": "none: this app has no order code", "pin_events": len(AGG), "priors": __import__("pace_priors").PRIORS})

@app.get("/api/games")
def games():
    rows = H2 + LD
    return J({"games": [{k: v for k, v in r.items() if k != "n"} for r in sorted(rows, key=lambda r: (r["date"], r.get("tip") or 0), reverse=True)], "ld_build": catalog._state})

@app.post("/api/session")
def new_session(body: dict = Body(...)):
    gid = body["id"]; lat = float(body.get("latency_s", 1.0))
    try: g = feed.get_game(gid)
    except Exception as e: raise HTTPException(404, f"cannot load {gid}: {e}")
    with LOCK:
        if gid not in TL:
            e = pin.match(g, AGG); TL[gid] = pin.load_timeline(e, g.t0, g.t1) if e else None
        if len(SESS) > 8: SESS.pop(next(iter(SESS)))
        sid = uuid.uuid4().hex[:8]; SESS[sid] = Session(sid, g, S, TL[gid], lat)
    s = SESS[sid]; return J({"meta": s.meta(), "frame": s.frame()})

def _ret(s, sel=None): return {"frame": s.frame(sel), "score": s.scorecard()}

@app.post("/api/s/{sid}/tick")
def tick(sid: str, body: dict = Body(default={})):
    s = sess(sid); s.tick(float(body.get("dt", 0))); return J(_ret(s, body.get("sel")))

@app.post("/api/s/{sid}/ctl")
def ctl(sid: str, body: dict = Body(...)):
    s = sess(sid); a = body.get("do"); msg = None
    if a == "play": s.clock.play()
    elif a == "pause": s.clock.pause()
    elif a == "speed": s.clock.set_speed(body["speed"])
    elif a == "seek": s.seek(float(body["t"]))
    elif a == "step": s.clock.step(0); s.seek(s.clock.t + float(body["dt"]))
    elif a == "jump":
        m = s.jump(body["kind"], int(body.get("dir", 1))); msg = None if m is None else m["label"]
    elif a == "reset": s.actions = []; s._reset_engines(); s.seek(s.t_start)
    else: raise HTTPException(400, "unknown control")
    s.sync(); r = _ret(s, body.get("sel")); r["msg"] = msg; return J(r)

@app.post("/api/s/{sid}/order")
def order(sid: str, body: dict = Body(...)):
    s = sess(sid); k = body["kind"]
    if k == "place": r = s.act("place", s=int(body["s"]), side=body["side"], px=int(body["px"]), qty=float(body["qty"]))
    elif k == "cancel": r = s.act("cancel", oid=int(body["oid"]))
    elif k == "take": r = s.act("take", s=int(body["s"]), side=body["side"], qty=float(body["qty"]), limit=int(body["limit"]))
    elif k == "cancel_all":
        r = {"ok": True}
        for o in [o for o in s.eng["cons"].orders.values() if o.status in ("pending", "resting") and o.cancel_eff is None]: s.act("cancel", oid=o.oid)
    else: raise HTTPException(400, "unknown order kind")
    out = _ret(s, body.get("sel")); out["result"] = r; return J(out)

if __name__ == "__main__":
    print(f"MOMENTO REPLAY on http://127.0.0.1:{PORT}  (read-only; simulation only; no orders)")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")
