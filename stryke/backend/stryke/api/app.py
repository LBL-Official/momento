"""STRYKE API (FastAPI, loopback only). Every statistical endpoint takes the same scope query parameters:
    season   e.g. 2026-27            stype  preseason | regular | playoffs | ...
    as_of    ISO UTC cutoff          last_n  int
The frontend is served by Vite in dev (proxying /api and /img here) and from frontend/dist in production mode.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from ..models.data import FAMILY as D_FAMILY
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, calendar as cal, config
from ..ingest import backfill, historical
from ..historical import replay as hist_replay, walkforward, backtest as hist_backtest, demo as hist_demo
from ..lineup import engine as lineup_engine
from ..metrics import lineups as lineup_metrics, players as player_metrics, registry, shotprofile
from ..metrics.scope import Scope, parse_as_of
from ..metrics import pit
from ..models import service as models
from ..models import dependency, machine, validation as model_validation
from ..learning import registry as model_registry, supervisor, rotation as rotation_learning, unsupervised, drift as drift_mod
from ..metrics import distributions, intel
from ..live import poller as live
from ..sources import images, status as source_status
from ..sources.http import SourceError
from ..store import db
from ..teams import BY_ID, BY_TRI, TEAMS, league_nav, tri as team_tri

app = FastAPI(title="STRYKE", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json")
from .features import router as features_router  # noqa: E402  (advanced statistical intelligence + MACHINE v2)
app.include_router(features_router)
from .rotation import router as rotation_router  # noqa: E402  (availability, injury reports, rotation, Q2 context)
app.include_router(rotation_router)
from .readiness import router as readiness_router  # noqa: E402  (MACHINE readiness evidence + Q2 research routes)
app.include_router(readiness_router)


def _warm_images() -> None:
    """Background: cache the 30 logos and the headshots of players seen in the last 45 days (idempotent, low priority)."""
    try:
        for t in TEAMS:
            images.logo(t["id"])
        rows = db.q("SELECT DISTINCT p.pid FROM player_game p JOIN games g USING (gid) WHERE g.date >= current_date - INTERVAL 45 DAY")
        for r in rows:
            images.headshot(int(r["pid"]))
            time.sleep(0.05)
    except Exception:  # noqa: BLE001
        pass


@app.on_event("startup")
def _startup() -> None:
    config.ensure_dirs()
    threading.Thread(target=_warm_images, name="stryke-img-warm", daemon=True).start()
    supervisor.start()
_jobs: dict = {"ingest": None}
_cache: dict = {}
_cache_lock = threading.Lock()


def cached(key: str, ttl: float, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (now, val)
    return val


def invalidate_cache(prefix: str | None = None) -> None:
    with _cache_lock:
        for k in list(_cache):
            if prefix is None or k.startswith(prefix):
                _cache.pop(k, None)


def _scope(season: str, stype: str, as_of: str | None = None, last_n: int | None = None, exclude_gid: str | None = None,
           opp: str | None = None, home: bool | None = None, date_from: str | None = None, date_to: str | None = None, mode: str = "completed_game") -> Scope:
    return Scope(season=season, stype=stype, as_of=parse_as_of(as_of), last_n=last_n, exclude_gid=exclude_gid, opp=team_tri(opp) if opp else None,
                 home=home, date_from=date_from, date_to=date_to, mode=mode if mode in pit.MODES else "completed_game")


def _team(tri: str) -> dict:
    t = BY_TRI.get(team_tri(tri) or "")
    if not t:
        raise HTTPException(404, f"unknown team {tri}")
    return t


def _windows() -> dict:
    stored = db.q("SELECT gid, season, stype, date FROM games WHERE final")
    for r in stored:
        r["date"] = r["date"].isoformat()
    sched = cal.schedule_games(cal.load_schedule())
    w = cal.season_windows(stored)
    for s, d in cal.season_windows(sched).items():
        for st, v in d.items():
            x = w.setdefault(s, {}).setdefault(st, {"first": v["first"], "last": v["last"], "n": 0})
            x["first"], x["last"] = min(x["first"], v["first"]), max(x["last"], v["last"])
            x["scheduled"] = v["n"]
    return w


# ------------------------------------------------------------------ meta / status
@app.get("/api/meta")
def meta():
    def build():
        w = _windows()
        season, stype = cal.current_default(w)
        return {"app": "STRYKE", "version": __version__, "engine_version": db.ENGINE_VERSION, "metrics_version": registry.VERSION,
                "default": {"season": season, "stype": stype}, "options": cal.options(w), "windows": w,
                "today_et": dt.datetime.now(cal.ET).date().isoformat(), "nav": league_nav(), "teams": TEAMS,
                "coverage": db.coverage(), "stats_nba_blocked": True}
    return cached("meta", 60, build)


@app.get("/api/status")
def status():
    job = _jobs.get("ingest")
    return {"sources": source_status.probe(), "coverage": db.coverage(), "ingest": job.status() if job else backfill.load_progress().get("runs", [])[-1:] ,
            "ingest_running": bool(job and job.running()), "failed_games": backfill.load_progress().get("failed", {}),
            "db_path": str(config.DB_PATH), "db_mb": round(config.DB_PATH.stat().st_size / 1e6, 1) if config.DB_PATH.exists() else None,
            "raw_dirs": [str(p) for p in [config.RAW] + config.SIBLING_RAW], "checked_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


@app.post("/api/ingest/run")
def ingest_run(seasons: str | None = None, force: bool = False):
    job = _jobs.get("ingest")
    if job and job.running():
        return {"started": False, "status": job.status()}
    job = backfill.Job(seasons=seasons.split(",") if seasons else None, force=force).start()
    _jobs["ingest"] = job
    threading.Thread(target=lambda: (job._thread.join(), invalidate_cache()), daemon=True).start()
    return {"started": True, "status": job.status()}


@app.get("/api/ingest/status")
def ingest_status():
    job = _jobs.get("ingest")
    return {"running": bool(job and job.running()), "status": job.status() if job else None, "progress": backfill.load_progress()}


@app.get("/api/methodology")
def methodology():
    return {"version": registry.VERSION, "model_version": registry.MODEL_VERSION, "categories": registry.CATEGORIES, "metrics": registry.METRICS}


# ------------------------------------------------------------------ schedule / games
@app.get("/api/schedule")
def schedule(season: str, stype: str | None = None, team: str | None = None, date_from: str | None = None, date_to: str | None = None):
    games = cal.schedule_games(cal.load_schedule())
    stored = {r["gid"]: r for r in db.q("SELECT gid, home_pts, away_pts, final FROM games")}
    out = []
    for g in games:
        if g["season"] != season or (stype and g["stype"] != stype):
            continue
        if team and team_tri(team) not in (g["home"], g["away"]):
            continue
        if date_from and g["date_et"] < date_from or date_to and g["date_et"] > date_to:
            continue
        s = stored.get(g["gid"])
        out.append({**g, "stored": bool(s), "home_pts": (s or {}).get("home_pts") if s else g["home_score"], "away_pts": (s or {}).get("away_pts") if s else g["away_score"]})
    # games stored but not in the schedule file (older seasons)
    if not out:
        rows = db.q("SELECT gid, season, stype, date, tip, home, away, home_id, away_id, status, home_pts, away_pts, arena FROM games g WHERE season = ? " + (" AND stype = ?" if stype else ""), [season] + ([stype] if stype else []))
        for r in rows:
            if team and team_tri(team) not in (r["home"], r["away"]):
                continue
            out.append({**r, "date_et": r["date"].isoformat(), "tip_utc": r["tip"].isoformat() if r["tip"] else None, "stored": True, "status_text": "Final"})
    try:
        for lg in live.scoreboard():
            for g in out:
                if g["gid"] == lg["gid"]:
                    g.update(status=lg["status"], status_text=lg["status_text"], home_pts=lg["home_pts"], away_pts=lg["away_pts"], live_period=lg["period"], live_clock=lg["clock"])
    except Exception:  # noqa: BLE001 - scoreboard is optional here
        pass
    out.sort(key=lambda g: (g["date_et"], g.get("tip_utc") or ""))
    return {"games": out}


@app.get("/api/games/{gid}")
def game_detail(gid: str, events: bool = False):
    g = db.q("SELECT * FROM games WHERE gid = ?", [gid])
    if not g:
        raise HTTPException(404, "game not stored")
    out = {"game": g[0], "teams": db.q("SELECT * FROM team_game WHERE gid = ? ORDER BY home DESC", [gid]),
           "players": db.q("SELECT * FROM player_game WHERE gid = ? ORDER BY team, starter DESC, min DESC", [gid]),
           "segments": db.q("SELECT * FROM segments WHERE gid = ? ORDER BY seg_idx", [gid]),
           "possessions": db.q("SELECT * FROM possessions WHERE gid = ? ORDER BY poss_idx", [gid]),
           "shots": db.q("SELECT * FROM shots WHERE gid = ? ORDER BY period, elapsed_s", [gid]),
           "ft_trips": db.q("SELECT * FROM ft_trips WHERE gid = ? ORDER BY trip_idx", [gid])}
    if events:
        out["events"] = db.q("SELECT * FROM events WHERE gid = ? ORDER BY period, order_number", [gid])
    return out


# ------------------------------------------------------------------ teams
@app.get("/api/teams")
def teams():
    return {"nav": league_nav(), "teams": TEAMS}


@app.get("/api/teams/{tri}/board")
def team_board(tri: str, season: str, stype: str, as_of: str | None = None, game: str | None = None, last_n: int | None = None):
    """Roster board: lineup status (official / confirmed / expected / projected) + per-player advanced rates in scope."""
    t = _team(tri)
    tri = t["tri"]
    sched = cal.schedule_games(cal.load_schedule())
    stored_games = db.q("SELECT gid, date, tip, home, away, home_pts, away_pts, final FROM games g WHERE season = ? AND stype = ? AND (home = ? OR away = ?) ORDER BY date, gid",
                        [season, stype, tri, tri])
    team_sched = [g for g in sched if g["season"] == season and g["stype"] == stype and tri in (g["home"], g["away"])]
    stored_ids = {g["gid"] for g in stored_games}
    target = None
    mode = None
    if game:
        target = next((g for g in team_sched if g["gid"] == game), None) or next(({"gid": g["gid"], "date_et": g["date"].isoformat(), "tip_utc": g["tip"].isoformat() if g["tip"] else None,
                                                                                   "home": g["home"], "away": g["away"], "status": 3} for g in stored_games if g["gid"] == game), None)
    season_mode = False
    if target is None:
        upcoming = [g for g in team_sched if g["gid"] not in stored_ids and g["status"] != 3]
        target = upcoming[0] if upcoming else None
        if target is None and stored_games:
            season_mode = True
    if season_mode:
        mode = "season"
        lineup = lineup_engine.season_rotation(Scope(season=season, stype=stype, as_of=parse_as_of(as_of)), tri)
    elif target and target["gid"] in stored_ids:
        mode = "completed"
        lineup = lineup_engine.official(target["gid"], tri)
    elif target and target.get("status") == 2:
        mode = "live"
        sc = Scope(season=season, stype=stype, as_of=parse_as_of(target.get("tip_utc")))
        lineup = lineup_engine.project(sc, tri, game=target)
    else:
        mode = "upcoming" if target else "none"
        sc = Scope(season=season, stype=stype, as_of=parse_as_of(as_of) or (parse_as_of(target.get("tip_utc")) if target else None))
        lineup = lineup_engine.project(sc, tri, game=target) if target else lineup_engine.project(Scope(season=season, stype=stype, as_of=parse_as_of(as_of)), tri)
    scope = _scope(season, stype, as_of, last_n)
    rows = player_metrics.team_board_rows(scope, tri)
    base = cached(f"baselines|{scope.key()}", 600, lambda: player_metrics.league_baselines(scope))
    zone_base = cached(f"zonebase|{scope.key()}", 600, lambda: shotprofile.league_zone_baselines(scope))
    mix = shotprofile.team_shot_mix(scope, tri)
    for r in rows:
        r["shot_mix"] = mix.get(r["pid"])
    by = {r["pid"]: r for r in rows}
    # players on the lineup but with no row in scope (e.g. new signings): keep identity
    for s in (lineup or {}).get("starters", []) + (lineup or {}).get("bench", []):
        if s["pid"] not in by:
            by[s["pid"]] = {"pid": s["pid"], "name": s.get("name"), "name_i": s.get("name_i"), "jersey": s.get("jersey"), "pos": (s.get("positions") or [None])[0],
                            "gp": 0, "gs": 0, "roster_games": 0, "rates": None}
    team_rows = db.q("""SELECT count(*) n, sum(CASE WHEN (t.home AND g.home_pts > g.away_pts) OR (NOT t.home AND g.away_pts > g.home_pts) THEN 1 ELSE 0 END) w,
                               sum(t.pbp_pts) pts, sum(t.poss) poss, sum(o.pbp_pts) opp_pts, sum(o.poss) opp_poss
                        FROM team_game t JOIN games g USING (gid) JOIN team_game o ON o.gid = t.gid AND o.team = t.opp
                        WHERE t.team = ? AND """ + scope.game_where("g")[0], [tri] + scope.game_where("g")[1])[0]
    from ..metrics import formulas as f
    team_summary = {"games": team_rows["n"], "wins": team_rows["w"], "ortg": f.rating(team_rows["pts"], team_rows["poss"]), "drtg": f.rating(team_rows["opp_pts"], team_rows["opp_poss"]),
                    "pace": f.div(team_rows["poss"], team_rows["n"]), "net": f.delta(f.rating(team_rows["pts"], team_rows["poss"]), f.rating(team_rows["opp_pts"], team_rows["opp_poss"]))}
    return {"team": t, "scope": {"season": season, "stype": stype, "as_of": as_of, "last_n": last_n}, "mode": mode, "game": target, "lineup": lineup,
            "players": list(by.values()), "league": base, "league_zones": zone_base["zone"], "team_summary": team_summary,
            "recent_games": [{"gid": g["gid"], "date": g["date"].isoformat(), "home": g["home"], "away": g["away"], "home_pts": g["home_pts"], "away_pts": g["away_pts"]} for g in stored_games[-10:]],
            "upcoming": [g for g in team_sched if g["gid"] not in stored_ids][:6]}


@app.get("/api/teams/{tri}/lineups")
def team_lineups(tri: str, season: str, stype: str, as_of: str | None = None, min_poss: int = 20, limit: int = 40):
    t = _team(tri)
    return {"lineups": lineup_metrics.team_lineups(_scope(season, stype, as_of), t["tri"], min_poss, limit)}


# ------------------------------------------------------------------ players
@app.get("/api/players/search")
def player_search(q: str, limit: int = 12):
    rows = db.q("""SELECT pid, any_value(name) AS name, any_value(name_i) AS name_i, arg_max(team, date) AS team, max(date) AS last_date
                   FROM (SELECT p.pid, p.name, p.name_i, p.team, g.date FROM player_game p JOIN games g USING (gid))
                   WHERE lower(name) LIKE ? GROUP BY pid ORDER BY last_date DESC LIMIT ?""", [f"%{q.lower()}%", limit])
    for r in rows:
        r["last_date"] = r["last_date"].isoformat()
    return {"players": rows}


@app.get("/api/players/{pid}/overview")
def player_overview(pid: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    summ = player_metrics.player_summary(scope, pid)
    base = cached(f"baselines|{scope.key()}", 600, lambda: player_metrics.league_baselines(scope))
    ident = db.q("""SELECT any_value(name) AS name, any_value(first_name) AS first_name, any_value(last_name) AS last_name, arg_max(team, date) AS team,
                           arg_max(jersey, date) AS jersey, arg_max(pos, date) FILTER (WHERE pos IS NOT NULL) AS pos, min(date) AS first_date, max(date) AS last_date, count(*) AS games_all
                    FROM (SELECT p.*, g.date FROM player_game p JOIN games g USING (gid) WHERE p.pid = ?)""", [pid])
    if not ident or not ident[0]["name"]:
        raise HTTPException(404, "unknown player")
    i = ident[0]
    seasons = db.q("""SELECT g.season, g.stype, count(*) gp, sum(p.min) min, sum(p.pts) pts, sum(p.fga) fga, sum(p.fta) fta, sum(p.tov) tov,
                             sum(p.on_fga_t) on_fga, sum(p.on_fta_t) on_fta, sum(p.on_tov_t) on_tov, any_value(p.team) team
                      FROM player_game p JOIN games g USING (gid) WHERE p.pid = ? AND p.min > 0 GROUP BY 1,2 ORDER BY 1 DESC, 2""", [pid])
    from ..metrics import formulas as f
    for s in seasons:
        s["ts"] = f.ts_pct(s["pts"], s["fga"], s["fta"])
        s["usg"] = f.usg_pct(s["fga"], s["fta"], s["tov"], s["on_fga"], s["on_fta"], s["on_tov"])
        s["pts_min"] = f.per_min(s["pts"], s["min"])
    team = summ.get("team") or i["team"]
    poss_usage = lineup_metrics.player_on_segments_usage(scope, pid, team) if summ.get("rates") else None
    sample = None
    if summ.get("rates"):
        r = summ["rates"]
        sample = {"gp": r["gp"], "min": r["min"], "tsa": f.tsa(r["fga"], r["fta"]), "on_poss": r["on_poss"],
                  "quality": "high" if (r["min"] or 0) >= 600 else "medium" if (r["min"] or 0) >= 200 else "low"}
    return {"pid": pid, "identity": {**i, "first_date": i["first_date"].isoformat(), "last_date": i["last_date"].isoformat(), "team": team, "team_meta": BY_TRI.get(team)},
            "scope": {"season": season, "stype": stype, "as_of": as_of, "last_n": last_n}, "summary": summ, "league": base, "poss_usage": poss_usage,
            "sample": sample, "seasons": seasons}


@app.get("/api/players/{pid}/shots")
def player_shots(pid: int, request: Request, season: str, stype: str, as_of: str | None = None, last_n: int | None = None, include_list: bool = True):
    scope = _scope(season, stype, as_of, last_n)
    fl = _shot_filters(request)
    base = cached(f"zonebase|{scope.key()}", 600, lambda: shotprofile.league_zone_baselines(scope))
    prof = shotprofile.profile(scope, pid, fl, base)
    out = {"profile": prof, "league": base}
    if include_list:
        out["shots"] = shotprofile.shot_list(scope, pid, fl)
    out["by_game"] = shotprofile.rolling_by_game(scope, pid)
    return out


def _shot_filters(request: Request) -> dict:
    q = request.query_params
    fl: dict = {}
    for k in ("period", "diff_abs_max", "diff_min", "diff_max", "clock_max", "clock_min", "dist_min", "dist_max"):
        if q.get(k) not in (None, ""):
            fl[k] = float(q[k])
    if q.get("home") in ("true", "false"):
        fl["home"] = q["home"] == "true"
    if q.get("mech"):
        fl["mech"] = q["mech"]
    for k in ("with", "without", "vs", "vs_without"):
        if q.get(k):
            fl[k] = [int(x) for x in q[k].split(",") if x]
    for k in ("off_lineup", "def_lineup"):
        if q.get(k):
            fl[k] = q[k]
    return fl


@app.get("/api/players/{pid}/zone/{zone}")
def player_zone(pid: int, zone: str, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    """Zone-level conditional usage splits (observed shares of his FGA from the zone by period, score, teammate) and by-game series."""
    scope = _scope(season, stype, as_of, last_n)
    gw, gp = scope.game_where("g")
    by_game = shotprofile.rolling_by_game(scope, pid, zone)
    tot = db.q(f"""SELECT s.period, CASE WHEN abs(s.score_diff) <= 5 THEN 'close' ELSE 'other' END sc, count(*) n, sum(CASE WHEN s.zone11 = ? THEN 1 ELSE 0 END) z
                   FROM shots s JOIN games g USING (gid) WHERE s.pid = ? AND {gw} GROUP BY 1,2""", [zone, pid] + gp)
    by_period: dict = {}
    by_score: dict = {}
    for r in tot:
        bp = by_period.setdefault(r["period"], {"n": 0, "z": 0})
        bp["n"] += r["n"]; bp["z"] += r["z"]
        bs = by_score.setdefault(r["sc"], {"n": 0, "z": 0})
        bs["n"] += r["n"]; bs["z"] += r["z"]
    for d in (by_period, by_score):
        for v in d.values():
            v["share"] = v["z"] / v["n"] if v["n"] else None
    mates = db.q(f"""WITH sh AS (SELECT s.zone11, s.off_lineup FROM shots s JOIN games g USING (gid) WHERE s.pid = ? AND {gw}),
                     m AS (SELECT UNNEST(string_split(off_lineup, '-')) mate, zone11 FROM sh)
                     SELECT mate, count(*) n_with, sum(CASE WHEN zone11 = ? THEN 1 ELSE 0 END) z_with FROM m WHERE mate <> ? GROUP BY 1 ORDER BY n_with DESC LIMIT 8""",
                 [pid] + gp + [zone, str(pid)])
    total_n = sum(v["n"] for v in by_score.values())
    total_z = sum(v["z"] for v in by_score.values())
    names = {str(r["pid"]): r["name_i"] for r in db.q("SELECT pid, any_value(name_i) AS name_i FROM player_game WHERE pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1", [[int(m["mate"]) for m in mates]])} if mates else {}
    by_mate = [{"pid": int(m["mate"]), "name": names.get(m["mate"], m["mate"]), "n_with": m["n_with"], "share_with": (m["z_with"] / m["n_with"]) if m["n_with"] else None,
                "n_without": total_n - m["n_with"], "share_without": ((total_z - m["z_with"]) / (total_n - m["n_with"])) if total_n - m["n_with"] else None} for m in mates]
    game_tot = db.q(f"""SELECT s.gid, count(*) n, sum(CASE WHEN s.zone11 = ? THEN 1 ELSE 0 END) z FROM shots s JOIN games g USING (gid) WHERE s.pid = ? AND {gw} GROUP BY 1""", [zone, pid] + gp)
    shares = np.array([r["z"] / r["n"] for r in game_tot if r["n"] >= 5], float)
    return {"zone": zone, "by_game": by_game, "by_period": by_period, "by_score": by_score, "by_teammate": by_mate,
            "share_sd": float(shares.std(ddof=1)) if len(shares) > 1 else None, "games": len(game_tot)}


@app.get("/api/players/{pid}/usage")
def player_usage(pid: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    summ = player_metrics.player_summary(scope, pid)
    team = summ.get("team")
    if not team:
        return {"pid": pid, "available": False}
    return {"pid": pid, "available": True, "team": team, "poss_usage": lineup_metrics.player_on_segments_usage(scope, pid, team),
            "teammates": lineup_metrics.teammate_on_off(scope, pid, team), "rates": summ["rates"]}


@app.get("/api/players/{pid}/lineups")
def player_lineups(pid: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    summ = player_metrics.player_summary(scope, pid)
    team = summ.get("team")
    if not team:
        return {"pid": pid, "available": False}
    return {"pid": pid, "available": True, "team": team, "lineups": lineup_metrics.player_lineups(scope, pid, team),
            "team_lineups": lineup_metrics.team_lineups(scope, team, 20, 15), "rates": summ["rates"]}


@app.get("/api/players/{pid}/consistency")
def player_consistency(pid: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    return player_metrics.consistency(_scope(season, stype, as_of, last_n), pid)


@app.get("/api/players/{pid}/gamelog")
def player_gamelog(pid: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    return {"games": player_metrics.game_log(_scope(season, stype, as_of, last_n), pid)}


@app.get("/api/players/{pid}/game/{gid}")
def player_game(pid: int, gid: str):
    return {"shots": db.q("SELECT * FROM shots WHERE gid = ? AND pid = ? ORDER BY period, elapsed_s", [gid, pid]),
            "possessions": db.q("SELECT * FROM possessions WHERE gid = ? AND list_contains(string_split(off_lineup, '-'), ?) ORDER BY poss_idx", [gid, str(pid)]),
            "events": db.q("""SELECT * FROM events WHERE gid = ? AND (pid = ? OR assist_pid = ? OR block_pid = ? OR steal_pid = ? OR foul_drawn_pid = ?)
                              ORDER BY period, order_number""", [gid, pid, pid, pid, pid, pid]),
            "line": db.q("SELECT * FROM player_game WHERE gid = ? AND pid = ?", [gid, pid])}


@app.get("/api/compare")
def compare(a: int, b: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    base = cached(f"zonebase|{scope.key()}", 600, lambda: shotprofile.league_zone_baselines(scope))
    out = {}
    for k, pid in (("a", a), ("b", b)):
        out[k] = {"summary": player_metrics.player_summary(scope, pid), "profile": shotprofile.profile(scope, pid, None, base)}
    out["league"] = cached(f"baselines|{scope.key()}", 600, lambda: player_metrics.league_baselines(scope))
    return out


# ------------------------------------------------------------------ images
@app.get("/img/headshot/{pid}")
def headshot(pid: int):
    p = images.headshot(pid)
    if p is None:
        raise HTTPException(404, "headshot unavailable")
    return FileResponse(p, media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/img/logo/{team}")
def logo(team: str):
    t = BY_TRI.get(team_tri(team) or "") or BY_ID.get(int(team) if team.isdigit() else -1)
    if not t:
        raise HTTPException(404)
    p = images.logo(t["id"])
    if p is None:
        raise HTTPException(404, "logo unavailable")
    return FileResponse(p, media_type="image/svg+xml", headers={"Cache-Control": "public, max-age=2592000"})


# ------------------------------------------------------------------ conditional models (section 19)
@app.get("/api/models/status")
def models_status():
    return models.status()


@app.post("/api/models/fit")
def models_fit(season: str, stype: str):
    started = models.fit_async(Scope(season=season, stype=stype))
    return {"started": started, "status": models.status()["status"]}


@app.get("/api/players/{pid}/conditional")
def player_conditional(pid: int, request: Request, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    out = models.player_conditional(scope, pid, _shot_filters(request))
    if out is None:
        raise HTTPException(404, f"no fitted models for {season} {stype}; fit them from Settings")
    return out


@app.get("/api/sim/context")
def sim_context(season: str, stype: str, off: str, defense: str, period: int = 1, clock_rem: float = 720.0, score_diff: int = 0):
    o = [int(x) for x in off.split(",") if x]
    d = [int(x) for x in defense.split(",") if x]
    if len(o) != 5 or len(d) != 5:
        raise HTTPException(422, "off and defense must each list five player ids")
    out = models.sim_context(Scope(season=season, stype=stype), o, d, period, clock_rem, score_diff)
    if out is None:
        raise HTTPException(404, f"no fitted models for {season} {stype}")
    return out


@app.post("/api/sim/context/batch")
async def sim_context_batch(request: Request):
    body = await request.json()
    season, stype = body["season"], body["stype"]
    out = []
    for st in body.get("states", [])[:500]:
        out.append(models.sim_context(Scope(season=season, stype=stype), st["off"], st["def"], st.get("period", 1), st.get("clock_rem", 720.0), st.get("score_diff", 0)))
    return {"results": out}


# ------------------------------------------------------------------ live
@app.get("/api/live/games")
def live_games():
    games = live.scoreboard()
    return {"games": games, "fetched_at": live._board.get("fetched_at"), "error": live._board.get("error"), "source": live_games.__module__}


@app.get("/api/live/{gid}")
def live_game(gid: str):
    try:
        return live.payload(gid)
    except SourceError as e:
        raise HTTPException(503, f"live feed unavailable: {e}")


@app.get("/api/live/{gid}/stream")
def live_stream(gid: str, interval: float = 10.0):
    return StreamingResponse(live.stream(gid, interval), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ Phase II: distributions, intelligence views, dependency, Machine
@app.get("/api/players/{pid}/distributions")
def player_distributions(pid: int, season: str, stype: str, family: str = "three", zone11: str | None = None, n_future: int = 20, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    hist = distributions.historical(scope, pid, zone_family=None if zone11 else family, zone11=zone11)
    b = models.load(scope)
    out = {"historical": hist, "credible": None, "predictive": None, "model": None}
    if b:
        mm = b["make"]
        n, k = mm.nk.get((pid, family), (0, 0))
        kappa = mm.kappa.get(family, 300.0)
        # pbar: the surface expectation over his family attempts (what the offset is relative to)
        from ..models.fitlib import sigmoid
        off = mm.offsets.get((pid, family), 0.0)
        pbar = float(sigmoid(np.log(mm.league_fg / (1 - mm.league_fg))))
        rows = db.q(f"SELECT s.* FROM shots s JOIN games g USING (gid) WHERE {scope.game_where('g')[0]} AND s.pid = ? AND s.zone IN (SELECT UNNEST(?::VARCHAR[]))",
                    scope.game_where("g")[1] + [pid, [z for z, fz in D_FAMILY.items() if fz == family]])
        if rows:
            pbar = float(mm.predict(rows, b["defense"], b["baselines"], b["fatigue"], "league").mean())
        out["credible"] = distributions.credible(n, k, pbar, kappa)
        out["predictive"] = distributions.predictive(n, k, pbar, kappa, n_future)
        out["model"] = {"family": family, "offset_logit": off, "offset_sd": mm.offset_sd.get((pid, family)), "surface_mean_fg": pbar, "kappa": kappa, "eff_n": n, "model_version": b["meta"]["model_version"]}
    return out


@app.get("/api/players/{pid}/possessions")
def player_possessions(pid: int, request: Request, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    team = db.q("SELECT arg_max(team, date) AS team FROM (SELECT p.team, g.date FROM player_game p JOIN games g USING (gid) WHERE p.pid = ? AND " + scope.game_where("g")[0] + ")", [pid] + scope.game_where("g")[1])
    if not team or not team[0]["team"]:
        return {"available": False}
    fl = _shot_filters(request)
    if fl.get("period") or fl.get("with") or fl.get("without") or fl.get("vs"):
        return {"available": True, "team": team[0]["team"], "filtered": intel.possession_structure(scope, pid, team[0]["team"], {"period": int(fl["period"]) if fl.get("period") else None, "with": fl.get("with"), "without": fl.get("without"), "vs": fl.get("vs")})}
    return {"available": True, "team": team[0]["team"], **intel.possession_intel(scope, pid, team[0]["team"])}


@app.get("/api/players/{pid}/efficiency")
def player_efficiency(pid: int, season: str, stype: str, as_of: str | None = None, last_n: int | None = None):
    scope = _scope(season, stype, as_of, last_n)
    team = db.q("SELECT arg_max(team, date) AS team FROM (SELECT p.team, g.date FROM player_game p JOIN games g USING (gid) WHERE p.pid = ? AND " + scope.game_where("g")[0] + ")", [pid] + scope.game_where("g")[1])
    if not team or not team[0]["team"]:
        return {"available": False}
    return {"available": True, "team": team[0]["team"], **intel.efficiency_intel(scope, pid, team[0]["team"])}


@app.post("/api/dependency/scenario")
async def dependency_scenario(request: Request):
    body = await request.json()
    scope = _scope(body["season"], body["stype"], body.get("as_of"))
    out = dependency.scenario(scope, int(body["pid"]), [int(x) for x in body["off"]], [int(x) for x in body["def"]], int(body.get("period", 1)), float(body.get("clock_rem", 720)),
                              int(body.get("score_diff", 0)), body.get("variations") or [])
    if out is None:
        raise HTTPException(404, f"no fitted models for {body['season']} {body['stype']}")
    return out


@app.get("/api/dependency/correlations")
def dependency_correlations(season: str, stype: str):
    return cached(f"corr|{season}|{stype}", 3600, lambda: dependency.correlations(Scope(season=season, stype=stype)))


@app.get("/api/dependency/distance_curve")
def dependency_distance(season: str, stype: str):
    out = dependency.distance_curve(Scope(season=season, stype=stype))
    if out is None:
        raise HTTPException(404, "no fitted models")
    return out


@app.get("/api/machine/v1/schema")
def machine_schema():
    return machine.schema()


@app.get("/api/machine/v1/bundles")
def machine_bundles(key: str | None = None):
    return machine.bundles(key)


@app.post("/api/machine/v1/infer")
async def machine_infer(request: Request):
    body = await request.json()
    try:
        out = machine.infer(Scope(season=body["season"], stype=body["stype"]), body.get("states", [])[:1000], bundle_id=body.get("bundle_id"), cutoff=body.get("cutoff"),
                            mode=body.get("mode", "completed_game"), retrospective=bool(body.get("retrospective", False)))
    except machine.CutoffViolation as e:
        raise HTTPException(409, str(e))
    if out is None:
        raise HTTPException(404, f"no fitted models for {body['season']} {body['stype']}")
    return out


_val_job: dict = {"running": False, "phase": None}


@app.post("/api/validation/pregame")
def validation_pregame(season: str, stype: str, from_date: str, to_date: str, max_games: int = 40):
    if _val_job["running"]:
        return {"started": False, "status": _val_job}
    def run():
        _val_job.update(running=True, phase="starting", error=None)
        try:
            model_validation.pregame_test(Scope(season=season, stype=stype), from_date, to_date, max_games, progress=lambda ph: _val_job.__setitem__("phase", ph))
        except Exception as e:  # noqa: BLE001
            _val_job["error"] = f"{type(e).__name__}: {e}"
        finally:
            _val_job.update(running=False, phase=None)
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


@app.get("/api/validation")
def validation_list():
    return {"running": _val_job["running"], "status": _val_job, "results": model_validation.list_results()}


# ------------------------------------------------------------------ historical archive
@app.post("/api/historical/run")
def historical_run(seasons: str, max_games: int | None = None, espn_fill: bool = True):
    job = _jobs.get("historical")
    if job and job.running():
        return {"started": False, "status": job.status()}
    job = historical.HistoricalJob(seasons=[s_.strip() for s_ in seasons.split(",") if s_.strip()], max_games=max_games, espn_fill=espn_fill).start()
    _jobs["historical"] = job
    threading.Thread(target=lambda: (job._thread.join(), invalidate_cache()), daemon=True).start()
    return {"started": True, "status": job.status()}


@app.post("/api/historical/stop")
def historical_stop():
    job = _jobs.get("historical")
    if job:
        job.stop()
    return {"stopping": bool(job and job.running())}


@app.get("/api/historical/status")
def historical_status():
    job = _jobs.get("historical")
    return {"running": bool(job and job.running()), "status": job.status() if job else None, "progress": {k: {kk: (len(vv) if isinstance(vv, (list, dict)) else vv) for kk, vv in v.items()} for k, v in historical.load_progress().items()}}


@app.get("/api/historical/coverage")
def historical_coverage():
    return {"seasons": cached("hist-coverage", 120, historical.coverage_report), "supported_seasons": list(config.SUPPORTED_SEASONS), "livedata_from": config.LIVEDATA_FROM_SEASON}


# ------------------------------------------------------------------ historical replay / backtests / walk-forward
@app.get("/api/historical/day")
def historical_day(date: str, cutoff: str | None = None, mode: str = "completed_game"):
    """Games on a day with their status at the cutoff (default: end of that day)."""
    d = dt.date.fromisoformat(date)
    cut = parse_as_of(cutoff) or dt.datetime.combine(d, dt.time(23, 59), tzinfo=dt.timezone.utc)
    games = db.q("SELECT gid, season, stype, date, tip, final_at, home, away, home_pts, away_pts, periods, source_pbp FROM games WHERE date = ? ORDER BY tip, gid", [d])
    out = []
    for g in games:
        tip, fin = g["tip"], g["final_at"]
        status = "not_started" if (tip and tip > cut) else ("final_known" if (fin and fin + pit.FINAL_BUFFER <= cut) else ("in_progress_or_unpublished" if tip else "unknown"))
        out.append({**{k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in g.items()}, "status_at_cutoff": status})
    known = db.q("SELECT count(*) n FROM games g WHERE g.date < ? AND final", [d])[0]["n"]
    return {"date": date, "cutoff": cut.isoformat(), "mode": mode, "integrity": pit.describe(mode, cut), "games": out, "games_final_before_day": known}


@app.get("/api/historical/replay/{gid}")
def historical_replay(gid: str, elapsed: float | None = None, mode: str = "reconstructed_intragame", bundle_id: str | None = None, retrospective: bool = False, offense: str | None = None, infer: bool = True):
    if elapsed is None:
        t = hist_replay.timeline(gid)
        if t is None:
            raise HTTPException(404, "game not stored")
        return t
    st = hist_replay.state_at(gid, elapsed, mode)
    if st is None:
        raise HTTPException(404, "game not stored")
    if not infer:
        return {"state": st}
    return hist_replay.infer_at(gid, elapsed, mode=mode, bundle_id=bundle_id, retrospective=retrospective, offense=offense)


@app.get("/api/historical/pregame/{gid}")
def historical_pregame(gid: str, mode: str = "completed_game", bundle_id: str | None = None, retrospective: bool = False, offense: str | None = None):
    r = hist_replay.infer_at(gid, None, mode=mode, bundle_id=bundle_id, retrospective=retrospective, offense=offense)
    if r is None:
        raise HTTPException(404, "game not stored")
    return r


_hist_job: dict = {"running": False, "phase": None, "kind": None, "error": None}


def _bg(kind, fn):
    if _hist_job["running"]:
        return {"started": False, "status": _hist_job}
    def run():
        _hist_job.update(running=True, phase="starting", kind=kind, error=None)
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            _hist_job["error"] = f"{type(e).__name__}: {e}"
        finally:
            _hist_job.update(running=False, phase=None)
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


@app.post("/api/historical/repair-final-at")
def historical_repair_final_at():
    """Backfill games.final_at (last event wallclock) for games stored before the column existed. Idempotent."""
    c = db.connect()
    before = c.execute("SELECT count(*) FROM games WHERE final_at IS NULL").fetchone()[0]
    c.execute("""UPDATE games SET final_at = sub.t FROM (SELECT gid, max(try_cast(time_actual AS TIMESTAMPTZ)) t FROM events WHERE time_actual IS NOT NULL GROUP BY gid) sub
                 WHERE games.gid = sub.gid AND games.final_at IS NULL""")
    after = c.execute("SELECT count(*) FROM games WHERE final_at IS NULL").fetchone()[0]
    _cache.clear()
    return {"missing_before": before, "missing_after": after, "repaired": before - after}


@app.get("/api/historical/quality")
def historical_quality(season: str, stype: str | None = None, limit: int = 100):
    """Per-game reconciliation of the reconstruction against the source box (team level): games whose play-by-play
    totals differ from the box, largest first. Read-only; gaps are reported, never filled in."""
    w, p = ["g.season = ?"], [season]
    if stype:
        w.append("g.stype = ?"); p.append(stype)
    rows = db.q(f"""SELECT g.gid, g.date, g.stype, t.team, t.box_pts, t.pbp_pts, t.box_fgm, t.pbp_fgm, t.box_fga, t.pbp_fga, t.box_ftm, t.pbp_ftm, t.box_tov, t.pbp_tov, g.max_pts_diff, g.max_min_diff, g.engine_version
                    FROM team_game t JOIN games g USING (gid) WHERE {' AND '.join(w)}
                    ORDER BY abs(coalesce(t.box_fgm, 0) - coalesce(t.pbp_fgm, 0)) + abs(coalesce(t.box_pts, 0) - coalesce(t.pbp_pts, 0)) DESC LIMIT ?""", p + [limit])
    summ = db.q(f"""SELECT count(*) teams, sum(CASE WHEN t.box_fgm = t.pbp_fgm THEN 1 ELSE 0 END) fgm_exact, sum(CASE WHEN t.box_pts = t.pbp_pts THEN 1 ELSE 0 END) pts_exact,
                           sum(CASE WHEN coalesce(t.box_fgm, 0) = 0 THEN 1 ELSE 0 END) box_missing, avg(t.box_fgm - t.pbp_fgm) fgm_gap_mean
                    FROM team_game t JOIN games g USING (gid) WHERE {' AND '.join(w)}""", p)[0]
    return {"season": season, "stype": stype, "summary": summ, "worst": rows}


@app.post("/api/historical/repair-empty-games")
def historical_repair_empty_games():
    """Remove stored games that have no events (an empty source play feed stored before the MIN_PLAYS guard): box-only
    rows would otherwise distort per-player rates. The games stay listed in the ingestion checkpoint as pbp_unavailable."""
    c = db.connect()
    gids = [r[0] for r in c.execute("SELECT g.gid FROM games g WHERE NOT EXISTS (SELECT 1 FROM events e WHERE e.gid = g.gid)").fetchall()]
    if gids:
        with db._lock:
            c.execute("BEGIN")
            for t in db.GAME_TABLES:
                c.execute(f"DELETE FROM {t} WHERE gid IN ({','.join('?' * len(gids))})", gids)
            c.execute("COMMIT")
        prog = historical.load_progress()
        for g in gids:
            season = config.season_of(g)
            prog.setdefault(season, {}).setdefault("pbp_unavailable", {})[g] = 0
        historical.save_progress(prog)
    _cache.clear()
    return {"removed": gids}


@app.post("/api/historical/repair-unsupported-feed")
def historical_repair_unsupported_feed(season: str):
    """Purge stored mirror games whose play-by-play is an unsupported legacy variant and ESPN duplicates of mirror games;
    the next /api/historical/run for the season fills the purged games from ESPN."""
    job = _jobs.get("historical")
    if job and job.running():
        raise HTTPException(409, "historical job running")
    out = historical.repair_unsupported_feed(season)
    _cache.clear()
    return out


@app.post("/api/historical/demo")
def historical_demo(gid: str, train: bool = True, mode: str = "completed_game"):
    """Mandatory demonstration record for one game (pregame cutoff = tip): permitted state, eligible bundle, inference, exclusions, determinism."""
    return hist_demo.run_game(gid, train_if_missing=train, mode=mode)


@app.post("/api/historical/demo/replay")
def historical_demo_replay(gid: str, n_points: int = 5, mode: str = "reconstructed_intragame"):
    return hist_demo.replay_possessions(gid, n_points=n_points, mode=mode)


@app.get("/api/historical/demo")
def historical_demo_list():
    out = []
    for p in sorted(hist_demo.OUT.glob("*.json")) if hist_demo.OUT.exists() else []:
        try:
            out.append(json.loads(p.read_text()))
        except ValueError:
            continue
    return {"records": out}


@app.post("/api/historical/bundle")
def historical_bundle(season: str, stype: str, cutoff: str, mode: str = "completed_game"):
    """Train (reproducibly) and register a bundle using only games eligible before the cutoff."""
    sc = Scope(season=season, stype=stype, as_of=parse_as_of(cutoff), mode=mode)
    return _bg("cutoff_bundle", lambda: models.fit(sc, publish=True))


@app.post("/api/historical/walkforward")
def historical_walkforward(season: str, stype: str = "regular", step_days: int = 30, warmup_days: int = 30, max_steps: int | None = None):
    return _bg("walkforward", lambda: walkforward.run(season, stype, step_days, warmup_days, max_steps, progress=lambda ph: _hist_job.__setitem__("phase", ph)))


@app.get("/api/historical/walkforward")
def historical_walkforward_results():
    return {"job": _hist_job, "results": walkforward.results()}


@app.post("/api/historical/backtest/pregame")
def historical_backtest_pregame(season: str, stype: str, from_date: str, to_date: str, max_games: int = 30, train_cutoff: bool = False, mode: str = "completed_game"):
    return _bg("backtest_pregame", lambda: hist_backtest.pregame(season, stype, from_date, to_date, max_games, train_cutoff, mode, progress=lambda ph: _hist_job.__setitem__("phase", ph)))


@app.post("/api/historical/backtest/ingame")
def historical_backtest_ingame(gid: str, points: str = "300,900,1500,2100,2600", mode: str = "reconstructed_intragame", bundle_id: str | None = None, retrospective: bool = False):
    return hist_backtest.ingame(gid, [float(x) for x in points.split(",") if x], mode, bundle_id, retrospective)


@app.get("/api/historical/backtests")
def historical_backtests(run_id: str | None = None):
    if run_id:
        p = hist_backtest.OUT / f"{run_id}.json"
        if not p.exists():
            raise HTTPException(404)
        import json as _json
        return _json.loads(p.read_text())
    return {"job": _hist_job, "runs": hist_backtest.results()}


# ------------------------------------------------------------------ autonomous learning
@app.get("/api/learning/status")
def learning_status():
    return {"supervisor": supervisor.status(), "published": model_registry.published(), "registry": model_registry.registry(), "models_running": models.status()["status"]}


@app.get("/api/learning/registry")
def learning_registry(key: str | None = None):
    bundles = model_registry.list_bundles(key)
    pub = model_registry.published()
    out = []
    for b in bundles:
        full = models.load(Scope(season=b["season"], stype=b["stype"]), bundle_id=b["bundle_id"])
        cal = (full["meta"].get("cal") if full else None) or {}
        out.append({**b, "champion": pub.get(b["key"]) == b["bundle_id"], "cal": {k: cal.get(k) for k in ("make", "usage", "zone", "usage_nocontext", "zone_nocontext", "possession", "usage_unseen_lineups", "make_interval_coverage", "serve_levels", "split")},
                    "online": full["meta"].get("online") if full else None})
    return {"bundles": out, "published": pub, "events": model_registry.history(key, 300)}


@app.get("/api/learning/history")
def learning_history(limit: int = 200):
    return {"jobs": supervisor.jobs(limit), "events": model_registry.history(None, limit), "rotation": rotation_learning.summary()}


@app.get("/api/learning/drift")
def learning_drift(season: str, stype: str, since: str | None = None):
    sc = Scope(season=season, stype=stype)
    b = models.load(sc)
    if b is None:
        raise HTTPException(404, "no bundle")
    since = since or b["meta"].get("train_through") or "1900-01-01"
    st = supervisor.state()
    return {"since": since, "players": drift_mod.player_drift(sc, b, since), "defense": drift_mod.team_defense_drift(sc, b, since),
            "predictive": drift_mod.predictive_drift(st.get("monitor", {}).get(models.key_of(sc), [])), "monitor": st.get("monitor", {}).get(models.key_of(sc), [])[-60:]}


@app.post("/api/learning/control")
def learning_control(action: str, reason: str = "manual", force: bool = False, hp_search: bool = False, key: str | None = None, bundle_id: str | None = None, season: str | None = None, stype: str | None = None):
    if action == "pause":
        return supervisor.set_enabled(False)
    if action == "resume":
        return supervisor.set_enabled(True)
    if action == "run":
        return supervisor.request_run(reason, force, hp_search, season, stype)
    if action == "rollback" and key:
        ev = model_registry.rollback(key, reason=reason, to=bundle_id, actor="manual")
        if ev is None:
            raise HTTPException(409, "no previous bundle to roll back to")
        with models._lock:
            models._loaded.pop(key, None)
        return ev
    if action == "promote" and key and bundle_id:
        ev = model_registry.publish(key, bundle_id, reason=reason, actor="manual")
        with models._lock:
            models._loaded.pop(key, None)
        return ev
    raise HTTPException(422, "unknown action")


@app.get("/api/learning/archetypes")
def learning_archetypes(season: str, stype: str):
    return cached(f"arch|{season}|{stype}", 3600, lambda: unsupervised.archetypes(Scope(season=season, stype=stype)))


@app.get("/api/learning/rotation")
def learning_rotation(team: str, season: str, stype: str, as_of: str | None = None, game: str | None = None):
    sc = _scope(season, stype, as_of)
    g = None
    if game:
        g = next((x for x in cal.schedule_games(cal.load_schedule()) if x["gid"] == game), None)
    jf = rotation_learning.joint_starting_five(sc, team_tri(team) or team, game=g)
    md = rotation_learning.minutes_distribution(sc, team_tri(team) or team, jf["projection"]) if jf.get("projection") else None
    return {"joint": {k: v for k, v in jf.items() if k != "projection"}, "minutes": md, "substitutions": rotation_learning.substitution_stats(sc, team_tri(team) or team), "summary": rotation_learning.summary()}


@app.get("/api/learning/report")
def learning_report():
    import json as _json
    st = supervisor.state()
    return {"generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "published": model_registry.published(), "registry": model_registry.registry(),
            "bundles": model_registry.list_bundles(), "events": model_registry.history(None, 500), "runs": st.get("runs", []), "rotation": rotation_learning.summary(),
            "audit_files": sorted(p.name for p in (config.STATE / "audit").glob("*.json")) if (config.STATE / "audit").exists() else []}


# ------------------------------------------------------------------ static frontend (production) — registered LAST so the
# catch-all never shadows an API route
DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        f = DIST / path
        if path and f.is_file():
            return FileResponse(f)
        return FileResponse(DIST / "index.html")


