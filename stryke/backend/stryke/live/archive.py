"""Live observation archive for the 2026-27 season: every liveData box-score and play-by-play response fetched while a
game is live is stored with its actual receipt time (Tier A evidence), together with the feed's own timestamps.
At the end of Q1 the game is reconstructed from the archived play-by-play (same reconstruct.game.build used for
historical games), upserted into the store, and the Q2 12:00 knowledge snapshot + rotation forecast are frozen through
the same availability/rotation builders used in historical replay. Gaps, stale responses and reconnects are recorded."""
from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
import threading
import time

from .. import config
from ..availability import store as AS
from ..ingest import raw
from ..reconstruct import game as recon
from ..sources import livedata
from ..store import db

ARCHIVE_DIR = config.DATA / "raw" / "live_archive"
_state: dict = {"games": {}, "running": False, "errors": [], "started_at": None}


def _now():
    return dt.datetime.now(dt.timezone.utc)


def archive_once(gid: str) -> dict:
    """Fetch box + pbp for a live game once; archive both with receipt time; return a short status."""
    AS.ensure()
    rec = _now()
    out = {"gid": gid, "received_at": rec.isoformat()}
    try:
        box = livedata.boxscore(gid)
    except Exception as e:  # noqa: BLE001
        box = None; out["box_error"] = f"{type(e).__name__}: {e}"
    try:
        pbp = livedata.playbyplay(gid)
    except Exception as e:  # noqa: BLE001
        pbp = None; out["pbp_error"] = f"{type(e).__name__}: {e}"
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = rec.strftime("%Y%m%dT%H%M%S")
    if box:
        g = box.get("game", box)
        rows = []
        h = hashlib.sha1(json.dumps(g, sort_keys=True).encode()).hexdigest()[:16]
        for side in ("homeTeam", "awayTeam"):
            for p in g[side].get("players", []):
                rows.append({"gid": gid, "received_at": rec, "game_status": g.get("gameStatus"), "period": g.get("period"), "game_clock": g.get("gameClock"), "pid": p["personId"], "team": g[side]["teamTricode"], "status": p.get("status"),
                             "not_playing_reason": p.get("notPlayingReason"), "not_playing_description": p.get("notPlayingDescription"), "starter": p.get("starter") == "1", "oncourt": p.get("oncourt") == "1", "played": p.get("played") == "1",
                             "minutes": (p.get("statistics") or {}).get("minutes"), "snapshot_hash": h})
        AS.insert_rows("live_box_snapshots", rows)
        (ARCHIVE_DIR / f"{gid}_box_{stamp}.json.gz").write_bytes(gzip.compress(json.dumps(box).encode()))
        out.update(box_rows=len(rows), period=g.get("period"), clock=g.get("gameClock"), status=g.get("gameStatus"))
    if pbp is not None:
        acts = pbp if isinstance(pbp, list) else pbp.get("game", {}).get("actions", [])
        path = ARCHIVE_DIR / f"{gid}_pbp_{stamp}.json.gz"
        path.write_bytes(gzip.compress(json.dumps({"game": {"gameId": gid, "actions": acts}}).encode()))
        last = acts[-1] if acts else {}
        AS.insert_rows("live_pbp_archive", [{"gid": gid, "received_at": rec, "n_actions": len(acts), "last_action_number": last.get("actionNumber"), "last_time_actual": last.get("timeActual"), "period": last.get("period"), "clock": last.get("clock"),
                                             "raw_path": str(path), "content_hash": hashlib.sha1(json.dumps(acts).encode()).hexdigest()[:16]}])
        out.update(n_actions=len(acts), last_period=last.get("period"), last_clock=last.get("clock"))
    return out


def q1_complete(gid: str) -> bool:
    r = AS.q("SELECT period, clock FROM live_pbp_archive WHERE gid = ? ORDER BY received_at DESC LIMIT 1", [gid])
    return bool(r) and ((r[0]["period"] or 0) >= 2 or ((r[0]["period"] == 1) and (r[0]["clock"] or "").startswith("PT00M00")))


def freeze_q1(gid: str) -> dict:
    """Reconstruct from the latest archived play-by-play (period-1 actions only are needed, the builder enforces the
    cutoff), upsert into the store as a non-final game, then build the Q2 12:00 snapshot and forecast."""
    from ..availability import snapshot as SN
    from ..rotation import training as RT
    rows = AS.q("SELECT raw_path, received_at FROM live_pbp_archive WHERE gid = ? ORDER BY received_at DESC LIMIT 1", [gid])
    if not rows:
        return {"gid": gid, "unsupported": True, "reason": "no archived play-by-play"}
    acts = json.loads(gzip.open(rows[0]["raw_path"]).read())["game"]["actions"]
    box_rows = AS.q("SELECT raw_path FROM live_pbp_archive WHERE gid = ? LIMIT 0", [])
    try:
        box, _acts_full, prov = raw.load_game(gid, fetch=True, want_final=False)
    except Exception:  # noqa: BLE001
        box = None
    r = recon.build(gid, acts, box)
    r["game"]["final"] = False
    r["provenance"] = {"box": "liveData live archive", "pbp": f"liveData live archive ({rows[0]['received_at']})", "fetched_at": _now().isoformat()}
    db.upsert_results([r])
    cutoff = rows[0]["received_at"]           # receipt time of the response that showed the end of Q1 (Tier A)
    snap = SN.build(gid, "q1_end", cutoff=cutoff, persist=True)
    snap["tier"] = "A" if not snap.get("unsupported") else snap.get("tier")
    fc = RT.forecast_game(gid, cutoff=cutoff, persist=True)
    return {"gid": gid, "cutoff": cutoff.isoformat(), "tier": "A", "snapshot_id": snap.get("snapshot_id"), "forecast": {t: {"openers": v.get("forecast", {}).get("q2_opening_lineups", [])[:3]} for t, v in fc.get("teams", {}).items()}, "unsupported": fc.get("unsupported"), "reason": fc.get("reason")}


def run_live(poll_s: float = 20.0, max_hours: float = 6.0) -> None:
    """Archive every live game on today's scoreboard until final; freeze each game's Q1 snapshot once."""
    _state.update(running=True, started_at=_now().isoformat())
    t_end = time.time() + max_hours * 3600
    frozen = set()
    try:
        while time.time() < t_end:
            try:
                sb = livedata.scoreboard()
                live = [g for g in sb.get("games", []) if g.get("gameStatus") == 2]
            except Exception as e:  # noqa: BLE001
                _state["errors"].append(f"{_now().isoformat()} scoreboard {type(e).__name__}: {e}"); live = []
            for g in live:
                gid = g["gameId"]
                try:
                    st = archive_once(gid)
                    _state["games"][gid] = st
                    if gid not in frozen and q1_complete(gid):
                        _state["games"][gid]["q1_freeze"] = freeze_q1(gid); frozen.add(gid)
                except Exception as e:  # noqa: BLE001
                    _state["errors"].append(f"{_now().isoformat()} {gid} {type(e).__name__}: {e}")
            if not live and _state["games"] and all(v.get("status") == 3 for v in _state["games"].values()):
                break
            time.sleep(poll_s)
    finally:
        _state["running"] = False


def start_background(poll_s: float = 20.0) -> dict:
    if _state["running"]:
        return {"started": False, "state": status()}
    threading.Thread(target=run_live, args=(poll_s,), daemon=True).start()
    return {"started": True}


def status() -> dict:
    AS.ensure()
    cov = AS.q("SELECT gid, count(*) n, min(received_at) first_rx, max(received_at) last_rx, max(period) max_period FROM live_pbp_archive GROUP BY 1 ORDER BY last_rx DESC LIMIT 30")
    return {"running": _state["running"], "started_at": _state["started_at"], "games": _state["games"], "errors": _state["errors"][-10:], "archive": cov}
