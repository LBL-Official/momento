"""Season ingest: scoreboards (schedule + results) then per-game summaries (box, PBP), checkpointed.

Raw-first: every fetch lands in the RawStore (append-only revisions, poll log) before anything is parsed.
Resumable: a checkpoint file records finished dates; finished games are detected from the raw store itself,
so a killed run (RuntimeMaxSec, OOM) resumes where it stopped. Historical seasons (2024-25, 2025-26) are
pipeline-validation samples; the full 10-season history is an owner disk decision (plan §4).
"""

from __future__ import annotations

import datetime as dt
import json
import time
import uuid

from .. import http
from ..config import data_root, raw_dir, season_dates
from ..store.raw import RawStore
from . import espn


def _dates(season: str) -> list[str]:
    start, end = season_dates(season)
    d0 = dt.date(int(start[:4]), int(start[4:6]), int(start[6:]))
    d1 = dt.date(int(end[:4]), int(end[4:6]), int(end[6:]))
    today = dt.date.today()
    if d1 > today:
        d1 = today
    out, d = [], d0
    while d <= d1:
        out.append(d.strftime("%Y%m%d"))
        d += dt.timedelta(days=1)
    return out


def _checkpoint_path(season: str):
    p = data_root() / "checkpoints" / f"backfill_{season}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_checkpoint(season: str) -> dict:
    p = _checkpoint_path(season)
    if p.exists():
        return json.loads(p.read_text())
    return {"season": season, "done_dates": [], "done_games": []}


def _save_checkpoint(season: str, ck: dict) -> None:
    p = _checkpoint_path(season)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(ck, sort_keys=True))
    tmp.replace(p)


def _fetch_into(store: RawStore, kind: str, key: str, url: str) -> tuple[dict | None, bool]:
    f = http.get(url)
    store.put(kind, key, f.body, url=url, status=f.status,
              request_sent_at_ns=f.request_sent_at_ns, received_at_ns=f.received_at_ns)
    return f.json(), True


def scoreboard_events(doc: dict) -> list[dict]:
    out = []
    for e in doc.get("events", []):
        comp = (e.get("competitions") or [{}])[0]
        state = (((comp.get("status") or {}).get("type")) or {}).get("state")
        completed = bool((((comp.get("status") or {}).get("type")) or {}).get("completed"))
        out.append({"event_id": str(e["id"]), "state": state, "completed": completed})
    return out


def ingest_reference(store: RawStore | None = None) -> dict:
    """Teams list + conferences list (current season snapshot)."""
    store = store or RawStore(raw_dir())
    _fetch_into(store, "espn_teams", "all", espn.teams_url())
    _fetch_into(store, "espn_conferences", "all", espn.conferences_url())
    return {"ok": True}


def ingest_rosters(team_ids: list[str], store: RawStore | None = None) -> dict:
    store = store or RawStore(raw_dir())
    n = 0
    for tid in team_ids:
        try:
            _fetch_into(store, "espn_roster", tid, espn.roster_url(tid))
            n += 1
        except Exception as e:  # noqa: BLE001 — one bad team must not kill the run
            print(f"roster {tid}: {e}")
    return {"rosters_fetched": n}


def ingest_season(season: str, *, summaries: bool = True, refetch_final: bool = False,
                  max_games: int | None = None, log=print) -> dict:
    """Backfill/refresh one season. Scoreboard per date (revision kept when changed), then the summary of
    every completed game that is not already stored as final. Checkpoints after every date."""
    store = RawStore(raw_dir())
    ck = _load_checkpoint(season)
    done_games = set(ck["done_games"])
    run = {"run_id": uuid.uuid4().hex[:12], "season": season, "requests": 0, "stored": 0,
           "errors": 0, "games_fetched": 0, "started_at_ns": time.time_ns()}
    today = dt.date.today().strftime("%Y%m%d")
    for day in _dates(season):
        day_done = day in ck["done_dates"]
        if day_done and not refetch_final:
            continue
        try:
            doc, _ = _fetch_into(store, "espn_scoreboard", day, espn.scoreboard_url(day))
            run["requests"] += 1
        except Exception as e:  # noqa: BLE001
            log(f"scoreboard {day}: {e}")
            run["errors"] += 1
            continue
        events = scoreboard_events(doc)
        if summaries:
            for ev in events:
                gid = ev["event_id"]
                if not ev["completed"]:
                    continue
                if gid in done_games and not refetch_final:
                    continue
                try:
                    sdoc, _ = _fetch_into(store, "espn_summary", gid, espn.summary_url(gid))
                    run["requests"] += 1
                    run["games_fetched"] += 1
                    done_games.add(gid)
                except Exception as e:  # noqa: BLE001
                    log(f"summary {gid} ({day}): {e}")
                    run["errors"] += 1
                if max_games and run["games_fetched"] >= max_games:
                    break
        # a past date is done only when every completed game's summary is stored (results are revisions if
        # anything changes later); a run stopped by max_games/RuntimeMaxSec resumes mid-date correctly
        if day < today and all(e["completed"] for e in events) \
                and (not summaries or all(e["event_id"] in done_games for e in events if e["completed"])):
            if day not in ck["done_dates"]:
                ck["done_dates"].append(day)
        ck["done_games"] = sorted(done_games)
        _save_checkpoint(season, ck)
        log(f"{season} {day}: events={len(events)} fetched_total={run['games_fetched']}")
        if max_games and run["games_fetched"] >= max_games:
            break
    run["finished_at_ns"] = time.time_ns()
    return run
