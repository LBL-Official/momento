"""Backfill / incremental ingest with persisted progress (STATE/ingest_progress.json).

enumerate_targets(): every final game of the requested seasons known from (a) the local raw stores and (b) the
official schedule. A game whose raw files are missing is fetched from the liveData mirror (rate-limited); a fetch
failure is recorded per game with its error and retried on the next run. Nothing is written for a failed game.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback

from .. import calendar as cal
from .. import config
from ..reconstruct import game as recon
from ..sources.http import SourceError
from ..store import db
from . import raw

PROGRESS = config.STATE / "ingest_progress.json"
FETCH_GAP_S = 0.35


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_progress() -> dict:
    try:
        return json.loads(PROGRESS.read_text())
    except (OSError, ValueError):
        return {"failed": {}, "runs": []}


def save_progress(p: dict) -> None:
    config.ensure_dirs()
    tmp = PROGRESS.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1))
    tmp.replace(PROGRESS)


def enumerate_targets(seasons: list[str] | None = None, stypes: tuple = ("preseason", "regular", "playoffs", "playin", "cup")) -> list[dict]:
    seasons = seasons or list(config.SUPPORTED_SEASONS)
    seen: dict[str, dict] = {}
    for gid in raw.local_gids():
        if config.season_of(gid) in seasons and config.stype_of(gid) in stypes:
            seen[gid] = {"gid": gid, "local": True}
    for g in cal.schedule_games(cal.load_schedule()):
        if g["season"] in seasons and g["stype"] in stypes and g["status"] == 3:
            seen.setdefault(g["gid"], {"gid": g["gid"], "local": False})
    return sorted(seen.values(), key=lambda x: x["gid"])


class Job:
    """One ingest run. Runs in a thread; `status()` is what the API / UI shows."""

    def __init__(self, seasons: list[str] | None = None, force: bool = False, fetch: bool = True, batch: int = 40):
        self.seasons, self.force, self.fetch, self.batch = seasons, force, fetch, batch
        self.state = {"phase": "idle", "total": 0, "done": 0, "skipped": 0, "failed": 0, "fetched": 0, "started_at": None,
                      "finished_at": None, "current": None, "errors": [], "rate_per_s": None}
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> "Job":
        self._thread = threading.Thread(target=self.run, name="stryke-ingest", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def status(self) -> dict:
        return dict(self.state)

    def run(self) -> dict:
        st = self.state
        st.update(phase="enumerating", started_at=_now())
        targets = enumerate_targets(self.seasons)
        have = db.stored_gids()
        todo = [t for t in targets if self.force or have.get(t["gid"]) != db.ENGINE_VERSION]
        st.update(total=len(todo), skipped=len(targets) - len(todo), phase="ingesting")
        progress = load_progress()
        t0 = time.time()
        buf: list[dict] = []
        last_fetch = 0.0
        for t in todo:
            if self._stop.is_set():
                st["phase"] = "stopped"
                break
            gid = t["gid"]
            st["current"] = gid
            try:
                if not t["local"]:
                    if not self.fetch:
                        raise SourceError("fetch disabled")
                    wait = FETCH_GAP_S - (time.time() - last_fetch)
                    if wait > 0:
                        time.sleep(wait)
                    last_fetch = time.time()
                box, acts, prov = raw.load_game(gid, fetch=self.fetch)
                if not t["local"]:
                    st["fetched"] += 1
                r = recon.build(gid, acts, box)
                r["provenance"] = prov
                buf.append(r)
                progress["failed"].pop(gid, None)
            except (SourceError, ValueError, KeyError, TypeError) as e:
                st["failed"] += 1
                err = f"{type(e).__name__}: {str(e)[:200]}"
                progress["failed"][gid] = {"at": _now(), "error": err}
                st["errors"] = (st["errors"] + [{"gid": gid, "error": err}])[-20:]
                if not isinstance(e, SourceError):
                    progress["failed"][gid]["trace"] = traceback.format_exc()[-1500:]
            if len(buf) >= self.batch:
                db.upsert_results(buf)
                st["done"] += len(buf)
                buf = []
                st["rate_per_s"] = round(st["done"] / max(time.time() - t0, 1e-6), 2)
                save_progress(progress)
        if buf:
            db.upsert_results(buf)
            st["done"] += len(buf)
        st.update(phase="done" if st["phase"] != "stopped" else "stopped", finished_at=_now(), current=None)
        progress["runs"] = (progress.get("runs", []) + [{k: st[k] for k in ("started_at", "finished_at", "total", "done", "failed", "fetched")}])[-30:]
        save_progress(progress)
        return st


def ingest_one(gid: str, fetch: bool = True) -> dict:
    box, acts, prov = raw.load_game(gid, fetch=fetch)
    r = recon.build(gid, acts, box)
    r["provenance"] = prov
    db.upsert_results([r])
    return r["checks"]
