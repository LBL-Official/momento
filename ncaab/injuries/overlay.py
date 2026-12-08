"""Listing overlay for the NCAAB runtime (read-only on the injuries store). Pure functions; no import of ncaab_machine at module level.

  listings_at(con, team_ids, asof_ns)      newest PIT listing per athlete of these teams (received strictly before asof_ns, <= 72 h old for events)
  merge_availability(fp, detail, listings) supervisor hook: availability fingerprint + detail INCLUDING listings (changes -> lineup_change rerun)
  overlay_candidates(cands, listings)      mm.avail hook: p_play of a listed candidate := calibrated P(plays | status); participation p kept beside it
A listing whose status has no calibrated entry (DOUBTFUL n=3, UNKNOWN) changes the fingerprint and is shown, but does not override p_play."""
from __future__ import annotations
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from . import store
from .hook import STATUS_TABLE, status_to_p_plays

ENV_DB = "NCAAB_INJURY_DB"


def db_path() -> Path | None:
    p = os.environ.get(ENV_DB)
    return Path(p) if p else None


def open_ro(path: Path | str | None = None) -> sqlite3.Connection | None:
    p = Path(path) if path else db_path()
    if p is None or not p.exists():
        return None
    con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=20)
    con.row_factory = sqlite3.Row
    return con


def listings_at(con, team_ids, asof_ns: int, max_age_h: float = 72.0) -> list[dict]:
    qs = ",".join("?" * len(team_ids))
    aths = [r[0] for r in con.execute(f"SELECT DISTINCT athlete_id FROM revisions WHERE athlete_id IS NOT NULL AND team_id IN ({qs}) AND receive_ts_ns<?", [*team_ids, asof_ns])]
    out = []
    for a in aths:
        r = store.status_asof(con, a, asof_ns, max_age_h)
        if r is None or r["status"] == "CLEARED" or r["team_id"] not in team_ids:
            continue
        out.append({"athlete_id": a, "team_id": r["team_id"], "name": r["name"], "status": r["status"], "detail": r["detail"], "source": r["source"], "text": r["text"],
                    "link": r["link"], "receive_ts_ns": r["receive_ts_ns"], "publish_ts_ns": r["publish_ts_ns"], "p_plays": status_to_p_plays(r["status"]), "asof_ns": asof_ns})
    out.sort(key=lambda x: (x["team_id"], x["name"] or ""))
    return out


def fp_state(listings: list[dict]) -> list:
    return [[x["team_id"], x["athlete_id"], x["status"]] for x in listings]


def merge_availability(base_fp: str, base_detail: dict, listings: list[dict], asof_ns: int) -> tuple[str, dict]:
    """No listing -> the base fingerprint is returned UNCHANGED (games without listings behave exactly as before the overlay)."""
    detail = dict(base_detail)
    detail["listings"] = [{k: x[k] for k in ("team_id", "athlete_id", "name", "status", "detail", "source", "p_plays", "receive_ts_ns")} for x in listings[:40]]
    detail["listings_basis"] = "ncaab/injuries store (Covers + RotoWire-CBB/Bluesky), receipt time < cutoff"
    if not listings:
        return base_fp, detail
    fp = hashlib.sha256(json.dumps([base_fp, fp_state(listings)]).encode()).hexdigest()[:16]
    return fp, detail


def overlay_candidates(cands: list[dict], listings: list[dict]) -> list[dict]:
    by = {x["athlete_id"]: x for x in listings}
    for c in cands:
        x = by.get(c["athlete"])
        if x is None:
            continue
        c["p_play_participation"] = c["p_play"]
        c["listing"] = {"status": x["status"], "source": x["source"], "receive_ts_ns": x["receive_ts_ns"]}
        if x["p_plays"] is not None:
            c["p_play"] = float(x["p_plays"])
    return cands
