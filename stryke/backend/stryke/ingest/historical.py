"""Historical archive ingestion, 2015-16 onward, resumable with durable checkpoints.

Sources by season (verified 2026-10-16):
    2019-20 .. current : NBA liveData mirror (boxscore + playbyplay); game ids enumerated by pattern
                         regular 002YY00001..002YY01400 (ids past the schedule answer 403 -> recorded as ABSENT),
                         play-in 005YY00RS1 (round 1-2, series 0-3), playoffs 004YY00RSG (round 1-4, series 0-7, game 1-7)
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
    # Play-in and playoff ids are 005/004 YY 00 R S G with a 0-BASED series index (verified on the mirror 2026-10-16:
    # 0042000101 = 2021 round 1 series 0 game 1, 0042000401 = 2021 Finals game 1, 0052000111 = 2021 play-in
    # round 1 series 1). Starting the series index at 1 silently skipped series 0 of every round, i.e. all Finals.
    ids += [f"005{yy}00{r}{s}1" for r in (1, 2) for s in range(4)]
    ids += [f"004{yy}00{r}{s}{g}" for r in range(1, 5) for s in range(8) for g in range(1, 8)]
    # NBA Cup final (from 2023-24): its own id and competition (`cup`); ESPN lists it as a regular-season game, so without
    # it the ESPN fill would store the final a second time under `regular`
    ids += [f"006{yy}00001"]
    return ids


def season_dates(season: str, stype: str = "regular") -> tuple[dt.date, dt.date]:
    y = int(season[:4])
    end = dt.date(y + 1, 10, 15) if season == "2019-20" else dt.date(y + 1, 6, 30)   # 2019-20 restarted in the bubble; Finals ended 2020-10-11
    return dt.date(y, 9, 25), end


# Regular-season ids that were scheduled but never played (not holes in the mirror): 2019-20 games 974..1230 were
# cancelled by the 2020-03-11 suspension; the season resumed with the 88 seeding games 1231..1318.
CANCELLED_IDS = {"2019-20": ("0021900974", "0021901230")}


def schedule_holes(sp: dict, season: str | None = None) -> list[str]:
    """Regular-season ids the mirror answered 403 for although later ids of the same season are stored: games the mirror
    does not serve (2019-20: ~230 games between 2020-01-23 and the suspension, plus 31 earlier ones). Ids past the last
    stored one are the end of the schedule, not holes; cancelled ids (CANCELLED_IDS) are not holes either."""
    done = [g for g in sp.get("done", []) if g[2] == "2"]
    if not done:
        return []
    last = max(int(g[5:]) for g in done)
    season = season or config.season_of(done[0])
    lo, hi = CANCELLED_IDS.get(season, ("", ""))
    # absent on the mirror, an unsupported play-by-play variant, or a boxscore stuck at `pregame` although the game was
    # played (0022301104 ATL@DET 2024-04-03 ships a full play-by-play with a pregame box): all unusable from the mirror
    unusable = set(sp.get("absent", [])) | set(sp.get("unsupported_feed", {})) | set(sp.get("not_final", {}))
    return sorted(g for g in unusable if g[2] == "2" and int(g[5:]) < last and not (lo <= g <= hi))


def _near(have: dict[tuple[str, str], set[str]], ds: str, home: str, away: str, days: int = 1) -> bool:
    """A mirror game between the same teams within `days` of the ESPN scoreboard date counts as present: ESPN lists some
    late West-coast games under the next UTC date with a 12:00Z placeholder time (e.g. DET @ POR 2020-02-23 is listed
    on 2020-02-24), so an exact-date match stored three games twice on the first fill."""
    d = dt.date.fromisoformat(ds)
    return any(abs((dt.date.fromisoformat(x) - d).days) <= days for x in have.get((home, away), ()))


class HistoricalJob:
    def __init__(self, seasons: list[str], batch: int = 25, max_games: int | None = None, espn_fill: bool = True):
        self.seasons = seasons
        self.batch = batch
        self.max_games = max_games
        self.espn_fill = espn_fill      # after a liveData season with mirror holes, fill the missing games from ESPN (labelled per game)
        self.state = {"phase": "idle", "season": None, "done": 0, "absent": 0, "failed": 0, "skipped": 0, "not_final": 0, "unsupported_feed": 0, "current": None, "started_at": None, "finished_at": None, "errors": [], "rate_per_min": None}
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
                    if self.espn_fill and not self._stop and schedule_holes(load_progress().get(season, {}), season):
                        n_total += self._run_espn(season, fill_only=True)
                else:
                    n_total += self._run_espn(season)
                st["rate_per_min"] = round(n_total / max((time.time() - t0) / 60, 1e-6), 1)
            st.update(phase="stopped" if self._stop else "done")
        except Exception as e:  # noqa: BLE001 - the job must never die silently
            st.update(phase="error", error=f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-1500:])
        st.update(finished_at=_now(), current=None)
        return st

    def _flush(self, buf: list[dict], sp: dict, done: set | None = None) -> int:
        """Store a batch. If the batch fails as a whole (one malformed game is enough: the store is typed), store game by
        game so the bad game is recorded under `failed` and the job goes on instead of dying with the whole batch lost."""
        st = self.state
        try:
            db.upsert_results(buf)
            return len(buf)
        except Exception as e:  # noqa: BLE001
            st["errors"] = (st["errors"] + [{"gid": None, "error": f"batch upsert failed, storing game by game: {type(e).__name__}: {e}"[:200]}])[-20:]
        n = 0
        for r in buf:
            gid = r["game"]["gid"]
            try:
                db.upsert_results([r])
                n += 1
            except Exception as e:  # noqa: BLE001
                if done is not None:
                    done.discard(gid)
                sp["failed"][gid] = f"{type(e).__name__}: {e}"[:200]
                st["failed"] += 1
                st["errors"] = (st["errors"] + [{"gid": gid, "error": f"{type(e).__name__}: {e}"[:200], "trace": traceback.format_exc()[-800:]}])[-20:]
        return n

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
                if not livedata.is_final(box):
                    # never-played / postponed ids answer with a 'pregame' box and no play-by-play: recorded, not stored,
                    # and re-checked on the next run (a current-season game becomes final later)
                    sp.setdefault("not_final", {})[gid] = str(box.get("gameStatusText") or box.get("gameStatus") or "")[:40]
                    st["not_final"] += 1
                    continue
                sp.get("not_final", {}).pop(gid, None)
                variant = livedata.feed_variant(acts)
                if variant != "current":
                    sp.setdefault("unsupported_feed", {})[gid] = variant     # a schedule hole for the ESPN fill (schedule_holes)
                    st["unsupported_feed"] += 1
                    continue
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
                st["done"] += self._flush(buf, sp, done)
                buf = []
                sp["done"], sp["absent"] = sorted(done), sorted(absent)
                prog[season] = sp
                save_progress(prog)
        if buf:
            st["done"] += self._flush(buf, sp, done)
        sp["done"], sp["absent"] = sorted(done), sorted(absent)
        sp["updated_at"] = _now()
        prog[season] = sp
        save_progress(prog)
        return n

    # ------------------------------------------------------------------ ESPN seasons
    def _run_espn(self, season: str, fill_only: bool = False) -> int:
        """ESPN site API ingestion. Normal mode: every completed event of a pre-liveData season. fill_only: a liveData
        season whose mirror has holes; only regular-season / playoff events with no stored liveData game on the same
        ET date between the same teams are ingested (canonical id E<yy><stype><espn id>, source labelled per game,
        checkpoint under the season's `espn_fill` key). Preseason is never filled: the mirror seasons carry none."""
        st = self.state
        prog = load_progress()
        sp = prog.setdefault(season, {"done": [], "absent": [], "failed": {}, "dates_done": [], "source": espn.SOURCE_NAME, "events": {}})
        track = sp.setdefault("espn_fill", {"dates_done": [], "events": {}, "absent": [], "present": 0, "holes": schedule_holes(sp, season)}) if fill_only else sp
        track.setdefault("dates_done", []); track.setdefault("events", {}); track.setdefault("absent", [])
        have: dict[tuple[str, str], set[str]] = {}
        if fill_only:
            for r in db.q("SELECT date, home, away FROM games WHERE season = ? AND final AND source_pbp NOT LIKE 'espn%'", [season]):
                have.setdefault((r["home"], r["away"]), set()).add(str(r["date"]))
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
            track["dates_done"] = []
            track["reingest_reason"] = f"stored engine_version != {espn_engine_version()}"
        day = d0
        while day <= d1 and not self._stop and not (self.max_games and n >= self.max_games):
            ds = day.isoformat()
            st["current"] = ds
            if ds in track["dates_done"]:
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
                if not ev["completed"] or ev["season_type"] not in ((2, 3) if fill_only else (2, 3, 1)):
                    continue
                stype_digit = {1: "1", 2: "2", 3: "4"}[ev["season_type"]]
                gid = f"E{season_yy(season)}{stype_digit}{ev['espn_id']}"
                if fill_only and _near(have, ds, ev["home"], ev["away"]):
                    track["present"] = track.get("present", 0) + 1      # the mirror has this game: nothing to fill
                    continue
                if gid in stored and stored[gid] == espn_engine_version():
                    st["skipped"] += 1
                    continue
                if ev["home"] not in espn.BY_TRI or ev["away"] not in espn.BY_TRI:
                    track["absent"].append(gid)   # non-NBA opponent (preseason exhibition)
                    continue
                st["current"] = gid
                try:
                    sm = raw.read_raw_named(gid, "espn")
                    if sm is None:
                        time.sleep(FETCH_GAP_S)      # only network fetches are rate-limited; cached raws rebuild at full speed
                        sm = espn.summary(ev["espn_id"])
                        raw.save_raw_named(gid, "espn", sm)
                    if len(sm.get("plays") or []) < espn.MIN_PLAYS:
                        track.setdefault("pbp_unavailable", {})[gid] = len(sm.get("plays") or [])   # box only: never stored as a reconstructed game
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
                    track["events"][gid] = ev["espn_id"]
                    n += 1
                except (SourceError, ValueError, KeyError, TypeError) as e:
                    sp["failed"][gid] = f"{type(e).__name__}: {e}"[:200]
                    st["failed"] += 1
                    st["errors"] = (st["errors"] + [{"gid": gid, "error": f"{type(e).__name__}: {e}"[:200]}])[-20:]
            track["dates_done"].append(ds)
            if len(buf) >= self.batch:
                st["done"] += self._flush(buf, sp)
                buf = []
                xref.save()
                prog[season] = sp
                save_progress(prog)
            day += dt.timedelta(days=1)
        if buf:
            st["done"] += self._flush(buf, sp)
        xref.save()
        track["updated_at"] = _now()
        prog[season] = sp
        save_progress(prog)
        return n


def repair_unsupported_feed(season: str) -> dict:
    """One-off repair for games stored before the feed-variant guard: purge stored mirror games whose raw play-by-play is
    a variant the reconstruction does not support (checkpointed under `unsupported_feed`, so the next run fills them from
    ESPN), purge ESPN-filled duplicates of mirror games (same teams within one day), and reset the fill's date walk."""
    prog = load_progress()
    sp = prog.setdefault(season, {"done": [], "absent": [], "failed": {}, "source": livedata.SOURCE_NAME})
    stale = [r["gid"] for r in db.q("SELECT gid FROM games WHERE season = ? AND NOT final", [season])]
    if stale:
        db.delete_games(stale, "stored before the final-status guard with a non-final box; never a reconstructed game")
    rows = db.q("SELECT gid, date, home, away FROM games WHERE season = ? AND final", [season])
    unsupported, duplicates = {}, []
    for r in rows:
        if r["gid"].startswith("E"):
            continue
        acts = raw.read_raw(r["gid"], "pbp")
        v = livedata.feed_variant(acts) if acts is not None else "current"
        if v != "current":
            unsupported[r["gid"]] = v
    have: dict[tuple[str, str], set[str]] = {}
    for r in rows:
        if not r["gid"].startswith("E") and r["gid"] not in unsupported:
            have.setdefault((r["home"], r["away"]), set()).add(str(r["date"]))
    for r in rows:
        if r["gid"].startswith("E") and _near(have, str(r["date"]), r["home"], r["away"]):
            duplicates.append(r["gid"])
    purged = list(unsupported) + duplicates
    if unsupported:
        db.delete_games(list(unsupported), "unsupported play-by-play feed variant; refilled from ESPN")
    if duplicates:
        db.delete_games(duplicates, "ESPN duplicate of a stored mirror game (same teams within one day)")
    sp.setdefault("unsupported_feed", {}).update(unsupported)
    sp["done"] = sorted(set(sp.get("done", [])) - set(unsupported))
    fill = sp.setdefault("espn_fill", {"dates_done": [], "events": {}, "absent": [], "present": 0})
    for g in duplicates:
        fill.get("events", {}).pop(g, None)
    fill.setdefault("duplicates_purged", []).extend(duplicates)
    if unsupported or duplicates or stale:
        fill["dates_done"] = []
        fill["holes"] = schedule_holes(sp, season)
    prog[season] = sp
    save_progress(prog)
    return {"season": season, "unsupported_feed": unsupported, "duplicates": duplicates, "non_final_purged": stale, "purged": len(purged) + len(stale),
            "holes_now": len(schedule_holes(sp, season))}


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
        mixed = 0 < (r["espn_games"] or 0) < r["games"]
        source = "nba_livedata_s3+espn_fill" if mixed else "espn_site_api" if r["espn_games"] else "nba_livedata_s3"
        fill = sp.get("espn_fill", {})
        out.append({**r, "first_date": str(r["first_date"]), "last_date": str(r["last_date"]), "shots": shots.get(k, {}).get("shots"), "shots_with_xy": shots.get(k, {}).get("with_xy"),
                    "event_wallclock_share": wall.get(k, {}).get("wall_share"), "fgm_gap_mean": fgm.get(k, {}).get("gap"), "source": source,
                    "absent_ids": len(sp.get("absent", [])), "mirror_holes": len(schedule_holes(sp, r["season"])) if sp.get("source") == livedata.SOURCE_NAME else 0,
                    "espn_filled": len(fill.get("events", {})), "not_final_ids": len(sp.get("not_final", {})), "failed": len(sp.get("failed", {})),
                    "pbp_unavailable": len(sp.get("pbp_unavailable", {})) + len(fill.get("pbp_unavailable", {})),
                    "timestamp_quality": ("mixed: liveData timeActual + edited for mirror games; ESPN event wallclock only for filled games" if mixed else
                                          "event wallclock (feed timeActual) + edited" if not r["espn_games"] else "ESPN event wallclock only; no correction times"),
                    "replay_integrity_max": "reconstructed_intragame" })
    return out
