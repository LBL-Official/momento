"""Historical archive ingestion, 2015-16 onward, resumable with durable checkpoints.

Sources by season (verified 2026-10-16):
    2019-20 .. current : NBA liveData mirror (boxscore + playbyplay); game ids enumerated by pattern
                         regular 002YY00001..002YY01400 (ids past the schedule answer 403 -> recorded as ABSENT),
                         play-in 005YY00101.., playoffs 004YY00RSG (round 1-4, series 1-8, game 1-7)
    2015-16 .. 2018-19 : ESPN site API (scoreboard per day -> summary per event) normalized to the same action schema;
                         canonical game id E<yy><stype digit><espn id>
Checkpoint file STATE/historical_progress.json: per season {done:[gid], absent:[gid], failed:{gid: error}, dates_done:[...]}.
Every stored game row carries source_box / source_pbp and (for ESPN) the limitation list in its checks.
"""
from __future__ import annotations

import datetime as dt
import json
import time
import traceback

from .. import config
from ..reconstruct import game as recon
from ..sources import espn, livedata
from ..sources.http import SourceError
from ..store import db
from . import raw
from .xref import Xref

PROGRESS = config.STATE / "historical_progress.json"
FETCH_GAP_S = 0.3


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_progress() -> dict:
    try:
        return json.loads(PROGRESS.read_text())
    except (OSError, ValueError):
        return {}


def save_progress(p: dict) -> None:
    config.ensure_dirs()
    tmp = PROGRESS.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, indent=1))
    tmp.replace(PROGRESS)


def season_yy(season: str) -> str:
    return season[2:4]


def livedata_candidates(season: str) -> list[str]:
    yy = season_yy(season)
    ids = [f"002{yy}{n:05d}" for n in range(1, 1400)]
    ids += [f"005{yy}{n:05d}" for n in range(101, 110)]
    ids += [f"004{yy}00{r}{s}{g}" for r in range(1, 5) for s in range(1, 9) for g in range(1, 8)]
    return ids


def season_dates(season: str, stype: str = "regular") -> tuple[dt.date, dt.date]:
    y = int(season[:4])
    return dt.date(y, 9, 25), dt.date(y + 1, 6, 30)


class HistoricalJob:
    def __init__(self, seasons: list[str], batch: int = 25, max_games: int | None = None):
        self.seasons = seasons
        self.batch = batch
        self.max_games = max_games
        self.state = {"phase": "idle", "season": None, "done": 0, "absent": 0, "failed": 0, "skipped": 0, "current": None, "started_at": None, "finished_at": None, "errors": [], "rate_per_min": None}
        self._stop = False
        self._thread = None

    def start(self):
        import threading
        self._thread = threading.Thread(target=self.run, name="stryke-historical", daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop = True

    def running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def status(self) -> dict:
        return dict(self.state)

    def run(self) -> dict:
        st = self.state
        st.update(phase="running", started_at=_now())
        t0 = time.time()
        n_total = 0
        try:
            for season in self.seasons:
                if self._stop:
                    break
                st["season"] = season
                if season >= config.LIVEDATA_FROM_SEASON:
                    n_total += self._run_livedata(season)
                else:
                    n_total += self._run_espn(season)
                st["rate_per_min"] = round(n_total / max((time.time() - t0) / 60, 1e-6), 1)
            st.update(phase="stopped" if self._stop else "done")
        except Exception as e:  # noqa: BLE001 - the job must never die silently
            st.update(phase="error", error=f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-1500:])
        st.update(finished_at=_now(), current=None)
        return st

    # ------------------------------------------------------------------ liveData seasons
    def _run_livedata(self, season: str) -> int:
        st = self.state
        prog = load_progress()
        sp = prog.setdefault(season, {"done": [], "absent": [], "failed": {}, "source": livedata.SOURCE_NAME})
        done, absent = set(sp["done"]), set(sp["absent"])
        stored = db.stored_gids()
        buf, n = [], 0
        last = 0.0
        for gid in livedata_candidates(season):
            if self._stop or (self.max_games and n >= self.max_games):
                break
            if gid in absent or (gid in stored and stored[gid] == db.ENGINE_VERSION):
                st["skipped"] += 1
                continue
            st["current"] = gid
            try:
                local = raw.find_raw(gid, "pbp") is not None
                if not local:
                    wait = FETCH_GAP_S - (time.time() - last)
                    if wait > 0:
                        time.sleep(wait)
                    last = time.time()
                box, acts, prov = raw.load_game(gid, fetch=True)
                r = recon.build(gid, acts, box)
                r["provenance"] = prov
                buf.append(r)
                done.add(gid)
                sp["failed"].pop(gid, None)
                n += 1
            except SourceError as e:
                if "403" in str(e) or "404" in str(e):
                    absent.add(gid)
                    st["absent"] += 1
                    # a long run of absent regular-season ids means the schedule ended
                    if gid[2] == "2" and int(gid[5:]) > 1230 and all(f"002{gid[3:5]}{k:05d}" in absent for k in range(int(gid[5:]) - 30, int(gid[5:]))):
                        pass
                else:
                    sp["failed"][gid] = str(e)[:200]
                    st["failed"] += 1
                    st["errors"] = (st["errors"] + [{"gid": gid, "error": str(e)[:200]}])[-20:]
            except Exception as e:  # noqa: BLE001
                sp["failed"][gid] = f"{type(e).__name__}: {e}"[:200]
                st["failed"] += 1
                st["errors"] = (st["errors"] + [{"gid": gid, "error": f"{type(e).__name__}: {e}"[:200], "trace": traceback.format_exc()[-800:]}])[-20:]
            if len(buf) >= self.batch:
                db.upsert_results(buf)
                st["done"] += len(buf)
                buf = []
                sp["done"], sp["absent"] = sorted(done), sorted(absent)
                prog[season] = sp
                save_progress(prog)
        if buf:
            db.upsert_results(buf)
            st["done"] += len(buf)
        sp["done"], sp["absent"] = sorted(done), sorted(absent)
        sp["updated_at"] = _now()
        prog[season] = sp
        save_progress(prog)
        return n

    # ------------------------------------------------------------------ ESPN seasons
    def _run_espn(self, season: str) -> int:
        st = self.state
        prog = load_progress()
        sp = prog.setdefault(season, {"done": [], "absent": [], "failed": {}, "dates_done": [], "source": espn.SOURCE_NAME, "events": {}})
        xref = Xref.load()
        d0, d1 = season_dates(season)
        n = 0
        buf = []
        stored = db.stored_gids()
        yy = season_yy(season)
        # a normalizer/engine change makes stored ESPN games stale: re-walk every date (stale games are rebuilt from the
        # raw copies, current ones are skipped by version)
        stale = any(v != espn_engine_version() for g, v in stored.items() if g.startswith(f"E{yy}"))
        if stale:
            sp["dates_done"] = []
            sp["reingest_reason"] = f"stored engine_version != {espn_engine_version()}"
        day = d0
        while day <= d1 and not self._stop and not (self.max_games and n >= self.max_games):
            ds = day.isoformat()
            st["current"] = ds
            if ds in sp["dates_done"]:
                day += dt.timedelta(days=1)
                continue
            try:
                events = espn.scoreboard(day)
            except SourceError as e:
                sp["failed"][ds] = str(e)[:200]
                st["failed"] += 1
                day += dt.timedelta(days=1)
                continue
            for ev in events:
                if self._stop:
                    break
                if not ev["completed"] or ev["season_type"] not in (2, 3, 1):
                    continue
                stype_digit = {1: "1", 2: "2", 3: "4"}[ev["season_type"]]
                gid = f"E{season_yy(season)}{stype_digit}{ev['espn_id']}"
                if gid in stored and stored[gid] == espn_engine_version():
                    st["skipped"] += 1
                    continue
                if ev["home"] not in espn.BY_TRI or ev["away"] not in espn.BY_TRI:
                    sp["absent"].append(gid)   # non-NBA opponent (preseason exhibition)
                    continue
                st["current"] = gid
                try:
                    sm = raw.read_raw_named(gid, "espn")
                    if sm is None:
                        time.sleep(FETCH_GAP_S)      # only network fetches are rate-limited; cached raws rebuild at full speed
                        sm = espn.summary(ev["espn_id"])
                        raw.save_raw_named(gid, "espn", sm)
                    if len(sm.get("plays") or []) < espn.MIN_PLAYS:
                        sp.setdefault("pbp_unavailable", {})[gid] = len(sm.get("plays") or [])   # box only: never stored as a reconstructed game
                        continue
                    meta = {**ev, "gid": gid, "date_et": ds}
                    xref.learn_from_espn_box(sm)
                    box, acts, prov = espn.normalize(sm, meta, xref.map)
                    r = recon.build(gid, acts, box)
                    r["game"]["season"], r["game"]["stype"] = season, {"1": "preseason", "2": "regular", "4": "playoffs"}[stype_digit]
                    r["provenance"] = {"box": f"{espn.SOURCE_NAME}:summary:{ev['espn_id']}", "pbp": f"{espn.SOURCE_NAME}:summary:{ev['espn_id']}", "fetched_at": _now()}
                    r["engine_version"] = espn_engine_version()
                    r["checks"]["espn"] = prov
                    buf.append(r)
                    sp["events"][gid] = ev["espn_id"]
                    n += 1
                except (SourceError, ValueError, KeyError, TypeError) as e:
                    sp["failed"][gid] = f"{type(e).__name__}: {e}"[:200]
                    st["failed"] += 1
                    st["errors"] = (st["errors"] + [{"gid": gid, "error": f"{type(e).__name__}: {e}"[:200]}])[-20:]
            sp["dates_done"].append(ds)
            if len(buf) >= self.batch:
                db.upsert_results(buf)
                st["done"] += len(buf)
                buf = []
                xref.save()
                prog[season] = sp
                save_progress(prog)
            day += dt.timedelta(days=1)
        if buf:
            db.upsert_results(buf)
            st["done"] += len(buf)
        xref.save()
        sp["updated_at"] = _now()
        prog[season] = sp
        save_progress(prog)
        return n


def espn_engine_version() -> str:
    """Stored ESPN games are keyed by engine + normalizer version, so a normalizer fix re-ingests only ESPN games."""
    return f"{db.ENGINE_VERSION}+{espn.NORMALIZER_VERSION}"


def coverage_report() -> list[dict]:
    """Per season / competition: games, source, reconstruction quality, timestamp quality (share of events with a wallclock)."""
    rows = db.q("""SELECT season, stype, count(*) games, min(date) first_date, max(date) last_date,
                          sum(CASE WHEN source_pbp LIKE 'espn%' THEN 1 ELSE 0 END) espn_games, sum(CASE WHEN final_at IS NOT NULL THEN 1 ELSE 0 END) with_final_at,
                          avg(max_min_diff) mean_min_diff, sum(CASE WHEN max_pts_diff > 0 THEN 1 ELSE 0 END) pts_mismatch_games, sum(segments_not_5v5) non5v5_segments,
                          sum(n_possessions) possessions, sum(n_events) events
                   FROM games WHERE final GROUP BY 1,2 ORDER BY 1,2""")
    shots = {(r["season"], r["stype"]): r for r in db.q("SELECT g.season, g.stype, count(*) shots, sum(CASE WHEN s.x IS NOT NULL THEN 1 ELSE 0 END) with_xy FROM shots s JOIN games g USING (gid) GROUP BY 1,2")}
    fgm = {(r["season"], r["stype"]): r for r in db.q("SELECT g.season, g.stype, avg(t.box_fgm - t.pbp_fgm) gap FROM team_game t JOIN games g USING (gid) GROUP BY 1,2")}
    wall = {(r["season"], r["stype"]): r for r in db.q("SELECT g.season, g.stype, avg(CASE WHEN e.time_actual IS NOT NULL THEN 1.0 ELSE 0.0 END) wall_share FROM events e JOIN games g USING (gid) GROUP BY 1,2")}
    prog = load_progress()
    out = []
    for r in rows:
        k = (r["season"], r["stype"])
        sp = prog.get(r["season"], {})
        out.append({**r, "first_date": str(r["first_date"]), "last_date": str(r["last_date"]), "shots": shots.get(k, {}).get("shots"), "shots_with_xy": shots.get(k, {}).get("with_xy"),
                    "event_wallclock_share": wall.get(k, {}).get("wall_share"), "fgm_gap_mean": fgm.get(k, {}).get("gap"), "source": "espn_site_api" if r["espn_games"] else "nba_livedata_s3",
                    "absent_ids": len(sp.get("absent", [])), "failed": len(sp.get("failed", {})), "pbp_unavailable": len(sp.get("pbp_unavailable", {})),
                    "timestamp_quality": "event wallclock (feed timeActual) + edited" if not r["espn_games"] else "ESPN event wallclock only; no correction times",
                    "replay_integrity_max": "reconstructed_intragame" })
    return out
