"""STRYKE API (FastAPI, loopback only). Every statistical endpoint takes the same scope query parameters:
    season   e.g. 2026-27            stype  preseason | regular | playoffs | ...
    as_of    ISO UTC cutoff          last_n  int
The frontend is served by Vite in dev (proxying /api and /img here) and from frontend/dist in production mode.
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query, Request
from ..models.data import FAMILY as D_FAMILY
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .. import __version__, calendar as cal, config
from ..ingest import backfill
from ..lineup import engine as lineup_engine
from ..metrics import lineups as lineup_metrics, players as player_metrics, registry, shotprofile
from ..metrics.scope import Scope, parse_as_of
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
           opp: str | None = None, home: bool | None = None, date_from: str | None = None, date_to: str | None = None) -> Scope:
    return Scope(season=season, stype=stype, as_of=parse_as_of(as_of), last_n=last_n, exclude_gid=exclude_gid, opp=team_tri(opp) if opp else None,
                 home=home, date_from=date_from, date_to=date_to)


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
    out = machine.infer(Scope(season=body["season"], stype=body["stype"]), body.get("states", [])[:1000], bundle_id=body.get("bundle_id"))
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


