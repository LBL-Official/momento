"""DIVERGENCE NHL terminal API (127.0.0.1:3902) + static page. Read-only: ingestor board, public Kalshi quotes, NHL web API,
the bot's own state files. No order code here (the demo bidder is bot.py)."""
from __future__ import annotations
import json, sys, time
from pathlib import Path
from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nhl_core as c  # noqa: E402

WEB = Path(__file__).resolve().parent / "web"
app = FastAPI(title="divergence-nhl")


def j(o):
    return JSONResponse(o, headers={"Cache-Control": "no-store"})


def rj(p: Path):
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def ingest_status():
    c_ = [p for p in (c.DATA / "hz/run/ingest_status.json", c.DATA / "ingest/run/ingest_status.json") if p.exists()]
    st = rj(max(c_, key=lambda p: p.stat().st_mtime)) if c_ else None
    if not st:
        return None
    now = time.time()
    return {"age_s": round(now - st["now"], 1), "up": now - st["now"] < 15, "live_events": st.get("live_events"), "pre_events": st.get("pre_events"),
            "sse": st.get("sse"), "drops": st.get("drops"), "errors": st.get("errors"), "last_error": st.get("last_error"),
            "live_status": st.get("live_status"), "last_drop_s": round(now - st["last_drop_ts"], 1) if st.get("last_drop_ts") else None}


@app.get("/api/live")
def live():
    now = time.time()
    errs = {}
    try:
        games = c.nhl_games()
    except Exception as e:  # noqa
        games, errs["espn"] = [], repr(e)
    try:
        kq = c.kalshi_quotes(c.KALSHI_PROD)
    except Exception as e:  # noqa
        kq, errs["kalshi"] = {}, repr(e)
    board = c.read_board()
    pins = c.pin_games(board)
    bt = rj(c.DATA / "bot/live.json")
    rule = {g["event"]: g for g in (bt or {}).get("games", [])}
    rows = []
    for g in games:
        pin = pins.get((g["home"], g["away"]))
        evq = kq.get(g["event"]) or {}
        sides = {}
        for side, code in (("home", g["home"]), ("away", g["away"])):
            p = None
            if pin and pin["p_home"] is not None:
                p = pin["p_home"] if side == "home" else 1 - pin["p_home"]
            q = evq.get(code)
            sides[side] = {"code": code, "fair": p, "bid": q and q["bid"], "ask": q and q["ask"], "mid": q and q["mid"],
                           "gap_c": None if (p is None or not q or not q["mid"]) else round((p - q["mid"]) * 100, 2)}
        r = rule.get(g["event"]) or {}
        rows.append({**g, "pin_age_s": pin and pin["age_s"], "pin_live": pin and pin["live"], "sides": sides,
                     "rule": {k: r.get(k) for k in ("reason", "leader", "underdog", "div_pp", "ladder", "entered")}})
    return j({"now": now, "rows": rows, "board_age_s": round(now - board["now"], 1) if board else None,
              "ingest": ingest_status(), "errors": errs, "bot_live_age_s": bt and round(now - bt["ts"], 1),
              "rule": {"ask": [81, 90], "rungs": [80, 81, 82, 83, 84], "min_div_pp": 0.5, "usd": 10}})


@app.get("/api/bot")
def bot(limit: int = 60):
    st = rj(c.DATA / "bot/state.json") or {}
    rows = []
    try:
        for line in (c.DATA / "bot/decisions.jsonl").read_text().splitlines()[-400:]:
            try:
                r = json.loads(line)
                r.pop("hist", None)
                rows.append(r)
            except ValueError:
                pass
    except OSError:
        pass
    hb = st.get("hb")
    return j({"hb": hb and dict(hb, age_s=round(time.time() - hb["ts"], 1)), "disarmed": (c.DATA / "DISARM").exists(),
              "games": {k: {x: v for x, v in g.items() if x != "resp"} for k, g in (st.get("games") or {}).items()},
              "log": rows[-limit:][::-1]})


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=3902, log_level="warning")
