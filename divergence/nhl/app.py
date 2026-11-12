"""DIVERGENCE NHL terminal API (127.0.0.1:3902) + static page. Read-only: ingestor board, public Kalshi quotes, NHL web API,
the bot's own state files. No order code here (the demo bidder is bot.py)."""
from __future__ import annotations
import json, os, sys, time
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
        dog = r.get("underdog")
        div = None
        if dog:
            ds = sides["home"] if sides["home"]["code"] == dog else sides["away"]
            os_ = sides["away"] if ds is sides["home"] else sides["home"]
            if ds["fair"] is not None and os_["bid"] is not None and os_["ask"]:
                div = {"fair_no": ds["fair"], "no_bid": round(1 - os_["ask"], 4), "no_ask": round(1 - os_["bid"], 4),
                       "gross_c": round((ds["fair"] - (1 - os_["ask"] + 1 - os_["bid"]) / 2) * 100, 2)}
        rows.append({**g, "pin_age_s": pin and pin["age_s"], "pin_live": pin and pin["live"], "sides": sides, "div": div,
                     "rule": {k: r.get(k) for k in ("reason", "underdog", "shock", "entered", "pin_score", "stage")}})
    return j({"now": now, "rows": rows, "board_age_s": round(now - board["now"], 1) if board else None,
              "ingest": ingest_status(), "errors": errs, "bot_live_age_s": bt and round(now - bt["ts"], 1),
              "rule": {"shock_pp": float(os.environ.get("NHL_SHOCK_PP", "0.05")) * 100, "window_s": 20, "min_div_pp": float(os.environ.get("NHL_MIN_DIV", "0.02")) * 100, "buffer_c": os.environ.get("NHL_NET_EDGE_C", "2") + "c net edge", "usd": 10}})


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


BOT = c.DATA / "bot"
SYN = Path(__file__).resolve().parents[2] / "research/fastpuck_goal_shock_v1/fixtures"      # clearly labelled SYNTHETIC demo data, never mixed with real recordings


def _paths(source: str):
    if source == "synthetic":
        return [SYN / "synthetic_tape.jsonl"], SYN / "synthetic_decisions.jsonl", None
    return sorted((BOT / "tape").glob("*.jsonl"))[-3:], BOT / "decisions.jsonl", BOT / "ledger.jsonl"


def _jl(path):
    out = []
    try:
        for line in Path(path).read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    except OSError:
        pass
    return out


def tape_rows(game=None, source="real"):
    files, _, _ = _paths(source)
    return [r for p in files for r in _jl(p) if game is None or r.get("ev") == game]


@app.get("/api/tape_games")
def tape_games(source: str = "real"):
    g = {}
    for r in tape_rows(None, source):
        x = g.setdefault(r["ev"], {"ev": r["ev"], "n": 0, "t0": r["t"], "t1": r["t"]})
        x["n"] += 1
        x["t1"] = r["t"]
    return j(sorted(g.values(), key=lambda x: -x["t1"]))


EVENT_KINDS = {"SCORE_CHANGE", "PIN_SHOCK", "SHADOW_BUY_NO", "BUY_NO", "BUY_NO_SENT", "FILL_DEMO", "SIM_FILL_PRINT", "SIM_EXIT_PRINT", "EXIT_POSTED", "CANCEL",
               "MARKOUT", "LEDGER", "MISSED", "ESPN_CONFIRMED", "STAGE", "SKIP", "SHOCK_RESOLVED", "FEED_COMPARE", "SUSPEND_ONSET", "SUSPEND_REOPEN", "SUSPEND_RESOLVED"}


@app.get("/api/timeline")
def timeline(game: str, source: str = "real"):
    rows = tape_rows(game, source)
    step = max(1, len(rows) // 2000)
    rows = rows[::step]
    _, dpath, _ = _paths(source)
    ev = [dict(r, tape=None) for r in _jl(dpath) if (r.get("game") == game or str(r.get("ticker", "")).startswith(game)) and r.get("kind") in EVENT_KINDS]
    pre = next((r.get("pre") for r in rows if r.get("pre") is not None), None)
    return j({"game": game, "pre": pre, "rows": rows, "events": ev, "source": source})


@app.get("/api/ledger")
def ledger(source: str = "real"):
    _, _, lp = _paths(source)
    return j(_jl(lp)[::-1] if lp else [])


def _candidates(source):
    _, dpath, lpath = _paths(source)
    dec = _jl(dpath)
    led = {r["game"]: r for r in (_jl(lpath) if lpath else [])}
    shocks = [d for d in dec if d.get("kind") == "PIN_SHOCK"]
    out = []
    for s in shocks:
        res = next((d for d in dec if d.get("kind") == "SHOCK_RESOLVED" and d.get("game") == s["game"] and d.get("team") == s["side"] and 0 <= d["ts"] - s["ts"] <= 130), None)
        plan = next((d for d in dec if d.get("kind") in ("SHADOW_BUY_NO", "BUY_NO") and str(d.get("ticker", "")).startswith(s["game"]) and -1 <= d.get("signal_ts", 0) - s["ts"] <= 60), None)
        fc = next((d for d in dec if d.get("kind") == "FEED_COMPARE" and d.get("game") == s["game"] and d.get("side") == s["side"] and abs(d["ts"] - s["ts"]) < 5), None)
        goal = next((d for d in dec if d.get("kind") == "SCORE_CHANGE" and d.get("game") == s["game"] and -5 <= d["espn_seen_ts"] - (s.get("pin_rt") or s["ts"]) <= 180), None)
        lg = led.get(s["game"])
        out.append({"id": f'{s["game"]}|{s["side"]}|{int(s["ts"] * 1000)}', "game": s["game"], "team": s["side"], "ts": s["ts"], "underdog": s["is_underdog"],
                    "delta_pp": round(s["delta_pp"], 1), "cohort": "7" if s.get("ge7") else "5" if s.get("ge5") else "3", "eligible": s.get("eligible"),
                    "pin_first_src": (res or {}).get("pin_first_src"), "sse_minus_rest_ms": (fc or {}).get("sse_minus_rest_ms"),
                    "kalshi_minus_pin_ms": (res or {}).get("kalshi_minus_pin_ms"), "kalshi_moved": (res or {}).get("kalshi_moved"),
                    "div_pp": (plan or {}).get("div_pp") if plan else (res or {}).get("div_pp_at_detect"), "net_est_c": (plan or {}).get("net_est_c"),
                    "postonly_c": (plan or {}).get("no_bid_c") if plan else (res or {}).get("postonly_policy_c_cents"), "traded": bool(plan),
                    "espn_category": (goal or {}).get("category"), "ledger": lg and {"filled": lg["sim_filled"], "hold_net_c": lg["hold_net_pnl_c"],
                    "policies": {k: v["net_pnl_c"] for k, v in lg["policies"].items()}}})
    return sorted(out, key=lambda x: -x["ts"]), dec


@app.get("/api/candidates")
def candidates(source: str = "real"):
    return j(_candidates(source)[0])


@app.get("/api/candidate")
def candidate(id: str, source: str = "real"):
    cands, dec = _candidates(source)
    cd = next((x for x in cands if x["id"] == id), None)
    if not cd:
        return j({"error": "unknown candidate"})
    g = cd["game"]
    mine = [d for d in dec if (d.get("game") == g or str(d.get("ticker", "")).startswith(g)) and d.get("kind") in EVENT_KINDS and d["ts"] >= cd["ts"] - 5 and d["ts"] <= cd["ts"] + 400]
    shock = next(d for d in dec if d.get("kind") == "PIN_SHOCK" and d["game"] == g and d["side"] == cd["team"] and int(d["ts"] * 1000) == int(id.rsplit("|", 1)[1]))
    res = next((d for d in mine if d["kind"] == "SHOCK_RESOLVED"), None)
    plan = next((d for d in mine if d["kind"] in ("SHADOW_BUY_NO", "BUY_NO")), None)
    sent = next((d for d in mine if d["kind"] == "BUY_NO_SENT"), None)
    fill = next((d for d in mine if d["kind"] in ("SIM_FILL_PRINT", "FILL_DEMO")), None)
    xit = next((d for d in mine if d["kind"] in ("SIM_EXIT_PRINT", "EXIT_POSTED")), None)
    led = next((d for d in mine if d["kind"] == "LEDGER"), None)
    stages = [("PINNACLE_SHOCK_RECEIVED", shock.get("pin_rt"), f'+{cd["delta_pp"]}pp, first source {cd["pin_first_src"] or "?"}'), ("SHOCK_DETECTED", shock["ts"], f'cohort >= {cd["cohort"]}pp, {cd["eligible"]}')]
    if res and res.get("kalshi_moved"):
        stages.append(("KALSHI_FIRST_REPRICE", res["kalshi_first_reprice_recv"], f'quote src {res.get("quote_src")}'))
    if plan:
        stages += [("DIVERGENCE_AND_QUOTE", plan["signal_ts"], f'div {plan["div_pp"]:.1f}pp, bid {plan["no_bid_c"]}c (A/B/C {plan["quotes"]["A_join"]}/{plan["quotes"]["B_improve"]}/{plan["quotes"]["C_cap"]})')]
        send_ts = (sent["ts"] - sent.get("ack_ms", 0) / 1000.0) if sent else plan["ts"]
        stages.append(("ORDER_SUBMITTED", send_ts, "DEMO API" if sent else "SHADOW (no API call)"))
        if sent:
            stages.append(("EXCHANGE_ACK", sent["ts"], f'http {sent.get("http")}'))
    if fill:
        stages.append(("FILL", fill["ts"], "demo fill" if fill["kind"] == "FILL_DEMO" else "shadow print (queue ignored)"))
    if xit:
        stages.append(("PASSIVE_EXIT", xit["ts"], f'{xit.get("policy")} @ {xit.get("exit_no_c")}c'))
    if led:
        stages.append(("FINAL_PNL", led["ts"], f'hold {led["hold_net_pnl_c"]}c'))
    prev, out = None, []
    for name, t, note in sorted((x for x in stages if x[1] is not None), key=lambda x: x[1]):
        out.append({"stage": name, "t": t, "dt_ms": None if prev is None else round((t - prev) * 1000), "note": note}); prev = t
    return j({"candidate": cd, "stages": out, "events": mine, "source": source})


@app.get("/")
def index():
    return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=3902, log_level="warning")
