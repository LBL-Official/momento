"""Read-only injuries endpoints for the site:
  GET /api/injuries/health                     collector + overlay health (same checks as health.py)
  GET /api/injuries/{gid}?asof=ISO             per team: listed players (status, p_plays, source, receipt time), the as-of time, coverage line
The game is found in the supervisor trigger table (also covers archive-registry games), else the STRYKE snapshot."""
from __future__ import annotations
import datetime as dt
import json
import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, HTTPException

from . import health as HL, overlay as OV

router = APIRouter()
CAL = json.loads((Path(__file__).with_name("calibration_2026-12-03.json")).read_text())


def coverage_line() -> dict:
    u = CAL["sources"]["union"]
    rot = u["absence_coverage"]["rotation"]
    t = CAL["status_table"]
    return {"text": (f"Public college injury listings are sparse: in 2026-27 only {100*rot['share']:.0f}% of rotation-player absences "
                     f"(95% CI {100*rot['wilson95'][0]:.0f}-{100*rot['wilson95'][1]:.0f}%) had any listing before tip. A listed OUT played {100*t.get('out', 0):.0f}% of the time, "
                     f"QUESTIONABLE {100*t.get('questionable', 0):.0f}%. No listing is NOT evidence that a player is available."),
            "rotation_absences": rot["absences"], "listed_before_tip": rot["listed_before_tip"], "share": rot["share"], "wilson95": rot["wilson95"],
            "p_plays_table": t, "calibrated_on": "2026-27 games to 2026-11-30", "sources": ["covers.com injuries page", "RotoWire CBB news (Bluesky)"]}


def _game(gid: str) -> dict | None:
    d = os.environ.get("NCAAB_MACHINE_DATA")
    if d and (Path(d) / "supervisor.sqlite").exists():
        con = sqlite3.connect(f"file:{Path(d) / 'supervisor.sqlite'}?mode=ro", uri=True, timeout=20)
        try:
            r = con.execute("SELECT gid, home, away, tip FROM triggers WHERE gid=? ORDER BY created_at DESC LIMIT 1", [gid]).fetchone()
        finally:
            con.close()
        if r:
            return {"gid": r[0], "home": str(r[1]), "away": str(r[2]), "tip": r[3]}
    sd = os.environ.get("NCAAB_STRYKE_DATA")
    if sd:
        import duckdb
        p = Path(sd) / "db" / "ncaab_stryke.duckdb"
        if p.exists():
            c = duckdb.connect(str(p), read_only=True)
            try:
                r = c.execute("SELECT game_id, home_team_id, away_team_id, date_utc FROM games WHERE game_id=?", [gid]).fetchone()
            finally:
                c.close()
            if r:
                return {"gid": r[0], "home": str(r[1]), "away": str(r[2]), "tip": r[3].replace(tzinfo=dt.timezone.utc).isoformat()}
    return None


@router.get("/api/injuries/health")
def injuries_health() -> dict:
    return HL.report()


@router.get("/api/injuries/{gid}")
def injuries_game(gid: str, asof: str | None = None) -> dict:
    g = _game(gid)
    if g is None:
        raise HTTPException(404, f"game {gid} not found")
    tip = dt.datetime.fromisoformat(str(g["tip"]).replace("Z", "+00:00"))
    now = dt.datetime.now(dt.timezone.utc)
    cutoff = dt.datetime.fromisoformat(asof.replace("Z", "+00:00")) if asof else min(now, tip)       # default = the forecast cutoff convention
    ns = int(cutoff.timestamp() * 1e9)
    con = OV.open_ro()
    cov = coverage_line()
    if con is None:
        return {"gid": gid, "available": False, "reason": "injury store not configured/found", "coverage": cov}
    try:
        ls = OV.listings_at(con, (g["home"], g["away"]), ns)
        names = {r[0]: r[1] for r in con.execute("SELECT team_id, display_name FROM teams")}
    finally:
        con.close()
    def side(tid):
        return {"team_id": tid, "team": names.get(tid), "listed": [
            {"player": x["name"], "athlete_id": x["athlete_id"], "status": x["status"], "body_part": x["detail"] if x["source"] == "covers" else None, "p_plays": x["p_plays"],
             "source": x["source"], "link": x["link"], "received_at": dt.datetime.fromtimestamp(x["receive_ts_ns"] / 1e9, dt.timezone.utc).isoformat(),
             "note": x["text"]} for x in ls if x["team_id"] == tid]}
    return {"gid": gid, "available": True, "tip": tip.isoformat(), "as_of": cutoff.isoformat(), "home": side(g["home"]), "away": side(g["away"]),
            "n_listed": len(ls), "p_plays_note": "p_plays = calibrated P(plays | status); null = status not calibrated (shown, not used)", "coverage": cov}
