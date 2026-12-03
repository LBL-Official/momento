"""College availability/news layer, v1: modest sources, full schema.

Sources (permissible only; logins, paywalls and bot walls never bypassed — mirror of research/nba_news policy):
  espn_injuries   ESPN mens-college-basketball injuries endpoint (often sparse for college)
  espn_summary    per-game box-score DNP reasons ("DNP - injury", suspensions) — CONFIRMED, retrospective
Schema per signal: source, source_url, publish_ts_ns (source-claimed), receive_ts_ns (host clock), status,
confidence, confirmed-vs-inferred, optional probabilistic minutes_scenarios (JSON). ABSENCE OF A REPORT IS
NOT AVAILABILITY: downstream must treat unlisted players as unknown, never as available. Official team /
conference announcement scrapers are a documented v2 gap (no stable machine-readable feeds).
"""

from __future__ import annotations

import hashlib
import json
import time

from .. import http
from ..config import db_path, raw_dir
from ..ingest import espn
from ..store.db import open_db, writer_lock
from ..store.raw import RawStore

_STATUS_CONF = {"out": 0.95, "doubtful": 0.75, "questionable": 0.5, "probable": 0.3, "day-to-day": 0.5}


def _sid(*parts) -> str:
    return hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:24]


def _minutes_scenarios(status: str) -> str:
    """Probabilistic minutes scenarios, v1 priors by status (documented, uncalibrated)."""
    s = status.lower()
    if s == "out":
        return json.dumps([{"p": 1.0, "minutes": 0}])
    if s == "doubtful":
        return json.dumps([{"p": 0.8, "minutes": 0}, {"p": 0.2, "minutes": 10}])
    if s in ("questionable", "day-to-day"):
        return json.dumps([{"p": 0.45, "minutes": 0}, {"p": 0.3, "minutes": 12}, {"p": 0.25, "minutes": 22}])
    return json.dumps([{"p": 0.2, "minutes": 0}, {"p": 0.8, "minutes": 20}])


def ingest_espn_injuries(*, season: str, log=print) -> dict:
    """Fetch + store the ESPN injuries feed and normalize signals into availability_signals."""
    store = RawStore(raw_dir())
    f = http.get(espn.injuries_url())
    store.put("espn_injuries", "all", f.body, url=espn.injuries_url(), status=f.status,
              request_sent_at_ns=f.request_sent_at_ns, received_at_ns=f.received_at_ns)
    doc = f.json()
    rows = []
    for team_block in doc.get("injuries", []) or []:
        tid = str((team_block.get("team") or {}).get("id") or team_block.get("id") or "")
        for inj in team_block.get("injuries", []) or []:
            ath = inj.get("athlete") or {}
            status = (inj.get("status") or "").lower()
            pub = inj.get("date")
            pub_ns = None
            if pub:
                import datetime as dt
                try:
                    pub_ns = int(dt.datetime.fromisoformat(pub.replace("Z", "+00:00")).timestamp() * 1e9)
                except ValueError:
                    pub_ns = None
            rows.append([
                _sid("espn_injuries", tid, ath.get("id"), status, pub),
                season, tid or None, str(ath.get("id") or "") or None, ath.get("displayName"),
                None, status or "unknown", (inj.get("longComment") or inj.get("shortComment") or "")[:500],
                "espn_injuries", espn.injuries_url(), pub_ns, f.received_at_ns,
                _STATUS_CONF.get(status, 0.4), "confirmed" if status == "out" else "inferred",
                _minutes_scenarios(status),
            ])
    with writer_lock(db_path()):
        con = open_db(db_path(), read_only=False)
        for r in rows:
            con.execute("INSERT OR REPLACE INTO availability_signals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", r)
        con.close()
    log(f"espn injuries: {len(rows)} signals")
    return {"signals": len(rows)}


def derive_from_box(*, season: str, log=print) -> dict:
    """Retrospective CONFIRMED signals from box-score DNP reasons (publish ts = game's last play wallclock)."""
    with writer_lock(db_path()):
        con = open_db(db_path(), read_only=False)
        rows = con.execute("""
            SELECT pg.season, pg.team_id, pg.athlete_id, pg.display_name, pg.game_id,
                   coalesce(pg.dnp_reason, 'DNP'), g.last_play_wallclock_ns, g.fetched_at_ns
            FROM player_game pg JOIN games g USING (game_id)
            WHERE pg.season = ? AND pg.did_not_play AND pg.minutes IS NULL
        """, [season]).fetchall()
        n = 0
        for (ssn, tid, aid, name, gid, reason, pub_ns, recv_ns) in rows:
            con.execute("INSERT OR REPLACE INTO availability_signals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        [_sid("box_dnp", gid, aid), ssn, tid, aid, name, gid, "dnp",
                         (reason or "")[:500], "espn_summary_box", None, pub_ns,
                         recv_ns or time.time_ns(), 1.0, "confirmed",
                         json.dumps([{"p": 1.0, "minutes": 0}])])
            n += 1
        con.close()
    log(f"box DNP signals: {n}")
    return {"signals": n}
