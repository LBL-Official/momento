"""DIVERGENCE terminal API (127.0.0.1:3901) + static UI. Read-only: odds + public Kalshi data; submits nothing."""
from __future__ import annotations
import json, os, threading, time
from pathlib import Path
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from . import core
from .core import Index, unpack

WEB = Path(__file__).resolve().parents[2] / "web"
app = FastAPI(title="divergence")
IX = Index.load()
READY = {"state": "loading", "err": None}
_kcache_err = {"err": None}

def _boot():
    try:
        IX.build(); IX.save(); READY["state"] = "ready"
    except Exception as e:  # noqa
        READY.update(state="error", err=repr(e))
    while True:
        time.sleep(20)
        try:
            IX.refresh(include_fd=True)
        except Exception as e:  # noqa
            READY["err"] = repr(e)

threading.Thread(target=_boot, daemon=True).start()

def j(o):
    return JSONResponse(o, headers={"Cache-Control": "no-store"})

def read_json(p: Path):
    try:
        return json.loads(p.read_text())
    except Exception:
        return None

def main_line(d: dict, n=1):
    """Line whose de-vigged prob is closest to 50% (the 'main' line)."""
    if not d:
        return None
    k = min(d, key=lambda x: abs(d[x] - 0.5))
    return {"line": k, "p": d[k]}

def ev_ladder(ev):
    return {k: unpack(v) for k, v in core.pin_ladder(ev).items()}

@app.get("/api/health")
def health():
    st = read_json(core.run_file("ingest_status.json"))
    now = time.time()
    ing = None
    if st:
        ing = {"age_s": round(now - st["now"], 1), "up": now - st["now"] < 15, "pid": st["pid"], "uptime_s": round(now - st["started"]),
               "live_status": st.get("live_status"), "live_age_ms": st.get("live_age_ms"), "live_events": st.get("live_events"),
               "pre_events": st.get("pre_events"), "sse": st.get("sse"), "drops": st.get("drops"), "errors": st.get("errors"),
               "last_error": st.get("last_error"), "last_live_s": round(now - st["last_live_ts"], 1) if st.get("last_live_ts") else None,
               "last_drop_s": round(now - st["last_drop_ts"], 1) if st.get("last_drop_ts") else None}
    return j({"index": READY, "games": len(IX.games), "built_at": IX.built_at, "ingest": ing,
              "recordings": [str(p) for p in core.rec_dirs()]})

# --------------------------------------------------------------- LIVE: ingestor board vs Kalshi quotes
@app.get("/api/live")
def live():
    board = read_json(core.run_file("board.json"))
    if not board:
        return j({"rows": [], "note": "ingestor not running (no board.json)", "now": time.time()})
    now = time.time()
    try:
        kq = core.kalshi_live_quotes()
        kerr = None
    except Exception as e:  # noqa
        kq, kerr = {}, repr(e)
    games: dict = {}
    for ev in board["events"]:
        if ev.get("league_name") not in ("NBA", "NCAA"):
            continue
        key_ids = ev.get("parent_id") or ev["event_id"]
        g = games.setdefault(key_ids, {"pre": None, "live": None})
        g["live" if ev["event_type"] == "live" else "pre"] = ev
    rows = []
    for _, g in games.items():
        ev = g["live"] or g["pre"]
        lad = ev_ladder(ev)
        fg = lad.get("fg", {})
        st = ev.get("state") or {}
        m = st.get("match") or {}
        kev = core.kalshi_event(ev["league_name"], ev["home"], ev["away"], ev["starts"])
        home_code = core.NBA_CODE.get(core.norm(ev["home"]))
        kq_ev = (kq.get(kev) or {}) if kev else {}
        k = kq_ev.get(home_code) if home_code else None
        pin_p = fg.get("ml")
        gap = None
        if k and pin_p is not None:
            ref = k["mid"] if k["mid"] is not None else k["last"]
            if ref is not None:
                gap = round((ref - pin_p) * 100, 2)
        rows.append({"home": ev["home"], "away": ev["away"], "league": ev["league_name"], "starts": ev["starts"],
                     "live": bool(g["live"]), "q": m.get("quarter"), "clk": m.get("timeRemainingInQtr"),
                     "hs": (st.get("home") or {}).get("score"), "as": (st.get("away") or {}).get("score"),
                     "pin_ml": pin_p, "spread": main_line(fg.get("sp")), "total": main_line(fg.get("tot")),
                     "pin_age_s": round(now - ev["_rt"], 1), "kalshi_event": kev,
                     "k_bid": k and k["bid"], "k_ask": k and k["ask"], "k_last": k and k["last"], "gap_pp": gap,
                     "key": f"{ev['league_name']}|{core.norm(ev['home'])}|{core.norm(ev['away'])}|{ev['starts'][:10]}"})
    rows.sort(key=lambda r: (not r["live"], r["starts"], r["home"]))
    return j({"rows": rows, "now": now, "board_age_s": round(now - board["now"], 1), "kalshi_err": kerr})

@app.get("/api/drops")
def drops(limit: int = 60):
    """Most recent SSE drops recorded by the ingestor (tail of today's/yesterday's file)."""
    out = []
    files = sorted([*(core.LIVE_DIR / "pinnodds_drops").glob("*.jsonl.gz"), *(core.HZ_DIR / "data" / "pinnodds_drops").glob("*.jsonl.gz")], key=lambda p: p.name)[-4:]
    for p in files:
        for r in core.read_gz_lines(p):
            if isinstance(r.get("d"), list):
                for d in r["d"]:
                    out.append({"rt": r["rt"], "src": r["src"], "league": d.get("league"), "home": d.get("home"), "away": d.get("away"),
                                "market": d.get("market"), "period": d.get("period"), "side": d.get("side") or d.get("designation"),
                                "points": d.get("points"), "from": d.get("from_price", d.get("from")), "to": d.get("to_price", d.get("to")),
                                "pct": d.get("drop_pct")})
    return j({"drops": out[-limit:][::-1]})

# --------------------------------------------------------------- recorded / replay games
@app.get("/api/games")
def games(league: str | None = None, fd_only: bool = False):
    out = []
    for g in IX.games.values():
        if league and g.league != league:
            continue
        if fd_only and not g.fd:
            continue
        out.append(g.summary())
    out.sort(key=lambda s: s["starts"], reverse=True)
    return j({"games": out})

def get_game(key: str):
    g = IX.games.get(key)
    if not g:
        raise HTTPException(404, "unknown game")
    return g

def thin(series, n=1500):
    if len(series) <= n:
        return series
    step = len(series) / n
    return [series[int(i * step)] for i in range(n)] + [series[-1]]

@app.get("/api/game/series")
def game_series(key: str, period: str = "fg", full: bool = False):
    """Chart window = 1 h before the tip to the last point (pass full=true for the whole pregame run)."""
    from datetime import datetime
    g = get_game(key)
    lo = 0.0 if full else datetime.fromisoformat(g.starts.replace("Z", "+00:00")).timestamp() - 3600
    pin = [[round(t, 1), (lad.get(period) or (None,))[0]] for t, lad in g.pin]
    pin = [x for x in pin if x[1] is not None and x[0] >= lo] or [x for x in pin if x[1] is not None]
    fd = [[round(t, 1), (lad.get(period) or (None,))[0]] for t, lad in g.fd]
    fd = [x for x in fd if x[1] is not None and x[0] >= lo]
    state = [[round(t, 1), s.get("q"), s.get("clk"), s.get("h"), s.get("a")] for t, s in g.state[::4]]
    t0 = min([x[0][0] for x in (pin, fd) if x], default=None)
    t1 = max([x[-1][0] for x in (pin, fd) if x], default=None)
    return j({"game": g.summary(), "period": period, "pin": thin(pin), "fd": thin(fd), "state": thin(state, 600), "t0": t0, "t1": t1})

@app.get("/api/game/lines")
def game_lines(key: str, t: float, period: str = "fg"):
    """Pinnacle vs FanDuel de-vigged ladders at time t (point-in-time: last value at or before t)."""
    g = get_game(key)
    p = IX.at(g.pin, t)
    f = IX.at(g.fd, t)
    pl = unpack(p[1][period]) if p and period in p[1] else None
    fl = unpack(f[1][period]) if f and period in f[1] else None
    out = {"pin_t": p and p[0], "fd_t": f and f[0], "pin_age": p and round(t - p[0], 1), "fd_age": f and round(t - f[0], 1),
           "ml": {"pin": pl and pl["ml"], "fd": fl and fl["ml"]}, "spreads": [], "totals": []}
    for mk, name in (("sp", "spreads"), ("tot", "totals")):
        a, b = (pl or {}).get(mk, {}), (fl or {}).get(mk, {})
        for ln in sorted(set(a) | set(b)):
            x, y = a.get(ln), b.get(ln)
            out[name].append({"line": ln, "pin": x, "fd": y, "gap_pp": None if x is None or y is None else round((y - x) * 100, 2)})
    if out["ml"]["pin"] is not None and out["ml"]["fd"] is not None:
        out["ml"]["gap_pp"] = round((out["ml"]["fd"] - out["ml"]["pin"]) * 100, 2)
    return j(out)

@app.get("/api/game/summary")
def game_summary(key: str, period: str = "fg"):
    """Where the two books disagree most over the whole game (fair vs fair, matched in time <= 30 s apart)."""
    g = get_game(key)
    rows = []
    for t, f in g.fd[::3]:
        p = IX.at(g.pin, t)
        if not p or t - p[0] > 30 or period not in f or period not in p[1]:
            continue
        a, b = f[period][0], p[1][period][0]
        if a is not None and b is not None:
            rows.append((t, a, b))
    if not rows:
        return j({"n": 0})
    gaps = [(b - c) * 100 for _, b, c in rows]
    big = max(rows, key=lambda r: abs(r[1] - r[2]))
    return j({"n": len(rows), "mean_gap_pp": round(sum(gaps) / len(gaps), 2), "mean_abs_gap_pp": round(sum(abs(x) for x in gaps) / len(gaps), 2),
              "max_abs_gap_pp": round(abs(big[1] - big[2]) * 100, 2), "max_at": big[0]})

# --------------------------------------------------------------- Kalshi tape (S3 archive)
@app.get("/api/kalshi/trades")
def kalshi_trades(event: str, t0: float, t1: float, home: str | None = None):
    """Public Kalshi trades of one event from the cloud archive (normalized parquet synced from the archive host).
    When `home` (team code) is given, also returns P(home wins) implied by each winner-market trade."""
    try:
        tr = core.kalshi_trades(event, t0, t1)
    except Exception as e:  # noqa
        raise HTTPException(502, f"S3/duckdb: {e!r}")
    pts = []
    for x in tr:
        if home:
            pts.append([round(x["t"], 2), x["yes"] if x["team"] == home else round(1 - x["yes"], 4)])
    return j({"n": len(tr), "trades": tr[-400:][::-1], "home_implied": thin(pts, 1500) if home else None,
              "volume": round(sum(x["n"] for x in tr), 2)})

app.mount("/", StaticFiles(directory=str(WEB), html=True), name="web")
