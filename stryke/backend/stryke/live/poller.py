"""Live games: scoreboard + per-game boxscore / play-by-play polling from the liveData mirror, partial-game
reconstruction with the same engine as finished games, and server-sent events for the UI.

Honesty rules: every payload carries `fetched_at` (when the feed was read) and `source`; the UI shows staleness.
The liveData feed trails the broadcast by tens of seconds; no sub-second claim is made. A game that goes final is
stored through the normal ingest path (idempotent) so season aggregates never double count it.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

from .. import config
from ..ingest import backfill, raw
from ..metrics import formulas as f
from ..metrics.scope import Scope
from ..reconstruct import game as recon
from ..sources import livedata
from ..sources.http import SourceError
from ..store import db

_lock = threading.Lock()
_games: dict[str, dict] = {}       # gid -> {"box", "actions", "fetched_at", "result", "version"}
_board: dict = {"at": 0.0, "games": []}
_finalized: set[str] = set()


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def scoreboard(max_age: float = 15.0) -> list[dict]:
    with _lock:
        if time.time() - _board["at"] < max_age:
            return _board["games"]
    try:
        sb = livedata.scoreboard()
        games = []
        for g in sb.get("games", []):
            games.append({"gid": g["gameId"], "status": g.get("gameStatus"), "status_text": (g.get("gameStatusText") or "").strip(), "period": g.get("period"),
                          "clock": g.get("gameClock"), "home": g["homeTeam"]["teamTricode"], "away": g["awayTeam"]["teamTricode"],
                          "home_pts": g["homeTeam"].get("score"), "away_pts": g["awayTeam"].get("score"), "tip_utc": g.get("gameTimeUTC"),
                          "date": sb.get("gameDate"), "season": config.season_of(g["gameId"]), "stype": config.stype_of(g["gameId"])})
        with _lock:
            _board.update(at=time.time(), games=games, fetched_at=_now(), error=None)
        return games
    except SourceError as e:
        with _lock:
            _board["error"] = str(e)
            return _board["games"]


def refresh_game(gid: str, max_age: float = 8.0) -> dict:
    with _lock:
        cur = _games.get(gid)
        if cur and time.time() - cur["at"] < max_age:
            return cur
    box = livedata.boxscore(gid)
    actions = livedata.playbyplay(gid)
    fetched = _now()
    res = recon.build(gid, actions, box)
    state = recon.live_state(box)
    entry = {"at": time.time(), "fetched_at": fetched, "box": box, "actions": actions, "result": res, "state": state,
             "version": (len(actions), box.get("gameStatus"), box.get("gameClock"))}
    with _lock:
        _games[gid] = entry
    if box.get("gameStatus") == 3 and gid not in _finalized:
        _finalized.add(gid)
        threading.Thread(target=_finalize, args=(gid,), daemon=True).start()
    return entry


def _finalize(gid: str):
    try:
        raw.save_raw(gid, livedata.boxscore(gid), livedata.playbyplay(gid))
        backfill.ingest_one(gid, fetch=False)
    except Exception:  # noqa: BLE001
        pass


def _season_before(gid: str, pids: list[int], tip: str | None) -> dict[int, dict]:
    """Season-to-date rates for the game's players, strictly before this game (as_of = tip)."""
    sc = Scope(season=config.season_of(gid), stype=config.stype_of(gid), exclude_gid=gid)
    gw, gp = sc.game_where("g")
    rows = db.q(f"""SELECT p.pid, sum(p.pts) pts, sum(p.min) min, sum(p.fga) fga, sum(p.fta) fta, sum(p.tov) tov,
                           sum(p.on_fga_t) ofga, sum(p.on_fta_t) ofta, sum(p.on_tov_t) otov
                    FROM player_game p JOIN games g USING (gid) WHERE {gw} AND p.pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1""", gp + [pids])
    return {r["pid"]: {"season_usg": f.usg_pct(r["fga"], r["fta"], r["tov"], r["ofga"], r["ofta"], r["otov"]), "season_pts_min": f.per_min(r["pts"], r["min"]),
                       "season_ts": f.ts_pct(r["pts"], r["fga"], r["fta"]), "season_min": r["min"]} for r in rows}


def payload(gid: str) -> dict:
    e = refresh_game(gid)
    res, st, box = e["result"], e["state"], e["box"]
    g = res["game"]
    pids = [p["pid"] for p in res["player_game"]]
    before = _season_before(gid, pids, g.get("tip"))
    zones: dict[int, dict] = {}
    for s in res["shots"]:
        zones.setdefault(s["pid"], {}).setdefault(s["zone"], 0)
        zones[s["pid"]][s["zone"]] += 1
    players = []
    for p in res["player_game"]:
        b = before.get(p["pid"], {})
        players.append({"pid": p["pid"], "name": p["name"], "name_i": p["name_i"], "team": p["team"], "starter": p["starter"], "min": p["min"], "pts": p["pts"], "fga": p["fga"],
                        "fgm": p["fgm"], "fg3a": p["fg3a"], "fg3m": p["fg3m"], "fta": p["fta"], "ftm": p["ftm"], "ast": p["ast"], "tov": p["tov"], "pf": p["pf"], "pm": p["pm"],
                        "pts_min": f.per_min(p["pts"], p["min"]), "usg": f.usg_pct(p["fga"], p["fta"], p["tov"], p["on_fga_t"], p["on_fta_t"], p["on_tov_t"]),
                        "ts": f.ts_pct(p["pts"], p["fga"], p["fta"]), "zones": zones.get(p["pid"], {}), **b})
    segs = res["segments"]
    cur_seg = segs[-1] if segs else None
    names = {str(p["pid"]): p["name_i"] for p in res["player_game"]}
    return {"gid": gid, "game": {"home": g["home"], "away": g["away"], "date": g["date"], "tip": g["tip"], "arena": g["arena"], "status": g["status"]},
            "state": st, "fetched_at": e["fetched_at"], "source": livedata.SOURCE_NAME, "version": list(e["version"]),
            "n_events": len(res["events"]), "n_possessions": len(res["possessions"]), "players": players, "names": names,
            "current_segment": cur_seg, "recent_events": [{k: ev[k] for k in ("action_number", "period", "elapsed_s", "team", "action_type", "description", "score_home", "score_away")} for ev in res["events"][-40:]],
            "team_poss": {t["team"]: t["poss"] for t in res["team_game"]}, "checks": res["checks"],
            "note": "liveData trails the broadcast by ~10-40 s; current-game stats are reconstructed from the partial play-by-play"}


def stream(gid: str, interval: float = 10.0, max_s: float = 4 * 3600):
    """SSE generator: emits a payload whenever the feed version changes (or every 60 s as a heartbeat)."""
    last_v = None
    last_emit = 0.0
    t0 = time.time()
    while time.time() - t0 < max_s:
        try:
            p = payload(gid)
            v = tuple(p["version"])
            if v != last_v or time.time() - last_emit > 60:
                yield f"data: {json.dumps(p, default=str)}\n\n"
                last_v, last_emit = v, time.time()
            if p["state"]["status"] == 3:
                yield f"data: {json.dumps({'final': True, 'gid': gid})}\n\n"
                return
        except SourceError as e:
            yield f"data: {json.dumps({'error': str(e), 'at': _now()})}\n\n"
        time.sleep(max(3.0, interval))
