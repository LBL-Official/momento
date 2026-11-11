"""REST board -> divergence_terminal_website 'normalized' rows (k = event | state | line), NBA full game only.

The imported terminal's Live mode tails the Pinodds WebSocket collector's `normalized/*.jsonl.gz(.inprogress)`. Our plan has REST + SSE
(no WebSocket), so this adapter turns the ingestor's latest board (`run/board.json`, mirrored from momento-hz-1 every 3 s) into the same
row schema, written to `<WS_DIR>/normalized/` with a sync-flushed gzip stream that its LiveTail can follow, plus `<WS_DIR>/status.json`.
Sampling: one board read per second (the ingestor itself records every change in `data/`); rows carry the board receipt time `_rt`.
Read-only on the board; no provider connection; submits nothing.   Env: DIVERGENCE_DATA, DIVTERM_WS_DIR.
"""
from __future__ import annotations
import json, os, re, sys, time, zlib
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from divergence import core  # noqa: E402

ROOT = core.ROOT
WS = Path(os.environ.get("DIVTERM_WS_DIR", ROOT / "divterm_ws")).expanduser()
NORM = WS / "normalized"
PERIOD0 = "num_0"


def american(dec: float) -> int:
    return round((dec - 1) * 100) if dec >= 2 else round(-100 / (dec - 1))


class Writer:
    def __init__(self):
        NORM.mkdir(parents=True, exist_ok=True)
        self.hour, self.f, self.z, self.path = None, None, None, None
        self.rows = 0

    def _open(self, hour: str):
        self.close()
        seg = len(list(NORM.glob(f"{hour}*.jsonl.gz*"))) + 1
        self.path = NORM / f"{hour}.seg{seg}.jsonl.gz.inprogress"
        self.f = open(self.path, "wb")
        self.z = zlib.compressobj(5, zlib.DEFLATED, 31)
        self.hour = hour

    def close(self):
        if self.f:
            self.f.write(self.z.flush(zlib.Z_FINISH)); self.f.close()
            self.path.rename(self.path.with_name(self.path.name[:-len(".inprogress")]))
            self.f = None

    def write(self, rows: list[dict]):
        if not rows:
            return
        hour = time.strftime("%Y%m%d-%H", time.gmtime(rows[0]["rt"]))
        if hour != self.hour:
            self._open(hour)
        self.f.write(self.z.compress(("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n").encode()))
        self.f.write(self.z.flush(zlib.Z_SYNC_FLUSH)); self.f.flush()
        self.rows += len(rows)


def game_id(ev: dict) -> str | None:
    h, a = core.NBA_CODE.get(core.norm(ev["home"])), core.NBA_CODE.get(core.norm(ev["away"]))
    if not (h and a):
        return None
    t = datetime.fromisoformat(ev["starts"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York"))
    return f"NBA-{t:%Y%m%d}-{a}-{h}"


def rt_iso(rt: float) -> str:
    return datetime.fromtimestamp(rt, timezone.utc).isoformat().replace("+00:00", "Z")


def convert(ev: dict, last: dict) -> list[dict]:
    gid = game_id(ev)
    if not gid or ev.get("league_name") != "NBA":
        return []
    rt = float(ev["_rt"])
    live = ev.get("event_type") == "live"
    base = {"src": "rest", "league": "NBA", "game_id": gid, "game_src_id": ev.get("parent_id") or ev["event_id"], "matchup_id": ev["event_id"]}
    out = []
    p0 = (ev.get("periods") or {}).get(PERIOD0)
    pstat = (p0 or {}).get("status", "open")
    sig = ("ev", live, pstat)
    if last.get(("e", ev["event_id"])) != sig:
        last[("e", ev["event_id"])] = sig
        out.append({"k": "event", "rt": rt, "rt_iso": rt_iso(rt), **base, "league_id": ev.get("league_id"), "game_id_status": "resolved",
                    "match_ambiguous": False, "parent_id": ev.get("parent_id"), "status": "started" if live else "pending", "is_live": live,
                    "live_mode": ev.get("live_mode"), "home": ev["home"], "away": ev["away"],
                    "start_time_utc": ev["starts"].replace("Z", ".000000Z") if "." not in ev["starts"] else ev["starts"],
                    "period_status": {"0": pstat}})
    st = ev.get("state") or {}
    m = st.get("match") or {}
    if live and m.get("quarter") and (st.get("home") or {}).get("score") is not None:
        s = (m["quarter"], m.get("timeRemainingInQtr"), st["home"]["score"], (st.get("away") or {}).get("score"))
        if last.get(("s", ev["event_id"])) != s:
            last[("s", ev["event_id"])] = s
            out.append({"k": "state", "rt": rt, "rt_iso": rt_iso(rt), **base, "quarter": int(s[0]), "clock": s[1] or "00:00", "home_score": s[2],
                        "home_by_q": st["home"].get("scoreByQuarter"), "away_score": s[3], "away_by_q": (st.get("away") or {}).get("scoreByQuarter")})
    if not p0:
        return out
    lb = {"k": "line", "change": "price_change", "rt": rt, "rt_iso": rt_iso(rt), **base, "ftype": "live" if live else "pre", "is_live": live,
          "ev_status": "started" if live else "pending", "home": ev["home"], "away": ev["away"], "period_num": 0, "period_code": "fg", "period": "fg",
          "period_mapping": "documented", "side_scope": "", "mkt_status": pstat, "removed_indicator": None, "version": int(ev.get("last") or 0)}

    def emit(market, key, line, dec_a, dec_b, sel_a, sel_b, alt, max_risk):
        sig = (dec_a, dec_b, pstat)
        k = ("l", ev["event_id"], market, key)
        if last.get(k) == sig:
            return
        last[k] = sig
        out.append({**lb, "market": market, "market_key": f"s;0;{market};{key}", "is_alternate": alt, "line": line, "sel_a": sel_a, "am_a": american(dec_a),
                    "dec_a": dec_a, "pts_a": line, "sel_b": sel_b, "am_b": american(dec_b), "dec_b": dec_b,
                    "pts_b": (-line if market == "spread" and line is not None else line), "active": pstat == "open", "max_risk": max_risk})

    ml = p0.get("money_line") or {}
    if ml.get("home") and ml.get("away"):
        emit("moneyline", "", None, ml["home"], ml["away"], "home", "away", False, None)
    for market, ladder, ka, kb, la, lb_ in (("spread", p0.get("spreads") or {}, "home", "away", "home", "away"),
                                          ("total", p0.get("totals") or {}, "over", "under", "over", "under")):
        rungs = [(float(v.get("hdp", k) if market == "spread" else v.get("points", k)), v) for k, v in ladder.items() if v.get(ka) and v.get(kb)]
        if not rungs:
            continue
        main = min(rungs, key=lambda x: abs(1 / x[1][ka] - 1 / x[1][kb]))[0]
        for ln, v in rungs:
            emit(market, f"{ln}", ln, v[ka], v[kb], la, lb_, ln != main, v.get("max"))
    return out


def main():
    run = ROOT / "run"
    w, last, t_start = Writer(), {}, time.time()
    board_mt, errors, n_games = 0.0, 0, 0
    print(f"[divergence-normalize] {NORM}", flush=True)
    while True:
        try:
            bp = core.run_file("board.json")
            mt = bp.stat().st_mtime if bp.exists() else 0
            if mt != board_mt:
                board_mt = mt
                d = json.loads(bp.read_text())
                rows = []
                evs = sorted(d["events"], key=lambda e: (e.get("event_type") != "pre", e["_rt"]))   # pregame first
                for ev in evs:
                    rows += convert(ev, last)
                rows.sort(key=lambda r: r["rt"])
                w.write(rows)
                n_games = len({e["event_id"] for e in evs if e.get("league_name") == "NBA"})
            age = time.time() - mt if mt else None
            st = core.run_file("ingest_status.json")
            ing = json.loads(st.read_text()) if st.exists() else {}
            tmp = WS / "status.json.tmp"
            WS.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"state": "running", "now": time.time(), "demo": False, "uptime_s": time.time() - t_start,
                                       "connection": {"health": "healthy" if age is not None and age < 20 else "stale", "connected": age is not None and age < 20,
                                                      "last_message_age_s": age, "reconnects": 0},
                                       "last_actual_market_update_age_s": ing.get("live_age_ms", 0) / 1000 if ing.get("live_age_ms") is not None else age,
                                       "gap_count": 0, "source": "pinnodds REST board via divergence adapter", "rows_written": w.rows, "games": n_games}))
            tmp.replace(WS / "status.json")
        except Exception as e:  # noqa
            errors += 1
            print(f"[divergence-normalize] {type(e).__name__}: {e}", flush=True)
        time.sleep(1.0)


if __name__ == "__main__":
    main()
