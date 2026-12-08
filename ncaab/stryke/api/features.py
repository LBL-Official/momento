"""STRYKE-NCAAB advanced-stats routes: /api/features/* (same paths and payload names as the NBA STRYKE API so the UI is
reusable), plus player search, D-I team list and rosters. Read-only research service: reads the derived store and
writes only its own payload cache."""
from __future__ import annotations

import threading
import time

from fastapi import APIRouter, HTTPException

from ..features import db
from ..features import frames as F
from ..features import registry as R
from ..features import service as FS
from ..features.scope import Scope, parse_as_of

router = APIRouter()
CURRENT = "2026-27"


def _scope(season: str, stype: str, as_of: str | None, mode: str | None = None, last_n: int | None = None) -> Scope:
    return Scope(season=season, stype=stype or "regular", as_of=parse_as_of(as_of), mode=mode or "completed_game", last_n=last_n)


def _ctx(teammate_on, teammate_off, opp_player_on, period, margin_band, origin, is_home, opp, stint_age_min, stint_age_max, last_n_games, lineup, def_lineup) -> dict:
    ctx = {"teammate_on": teammate_on, "teammate_off": teammate_off, "opp_player_on": opp_player_on, "period": [int(x) for x in period.split(",")] if period else None,
           "margin_band": margin_band.split(",") if margin_band else None, "origin": origin.split(",") if origin else None,
           "is_home": None if is_home is None else (is_home == "true"), "opp": opp.split(",") if opp else None, "stint_age_min": stint_age_min,
           "stint_age_max": stint_age_max, "last_n_games": last_n_games, "lineup": lineup, "def_lineup": def_lineup}
    return {k: v for k, v in ctx.items() if v not in (None, "", [])}


# ------------------------------------------------------------------ registry / coverage
@router.get("/api/features/definitions")
def feature_definitions():
    return R.definitions()


@router.get("/api/features/definitions/{fid}")
def feature_definition(fid: str):
    if fid not in R.BY_ID:
        raise HTTPException(404, "unknown feature")
    return R.BY_ID[fid]


@router.get("/api/features/coverage")
def feature_coverage(season: str = CURRENT):
    """Per-feature availability for the college feed (registry `college` blocks) + measured 2026-27 data coverage."""
    g = db.q("""SELECT count(*) games, sum(CASE WHEN gq.five_per_side AND gq.final_score_match AND gq.no_duplicate_player AND gq.inactive_never_on_court
                                          AND gq.clock_monotonic AND gq.oreb_not_double_counted THEN 1 ELSE 0 END) eligible
                FROM games g JOIN game_quality gq USING (gid) WHERE g.season = ?""", [season])[0]
    s = db.q("""SELECT count(*) shots, sum(located::int) located, sum(is3::int) threes FROM shots s JOIN games g USING (gid) WHERE g.season = ?""", [season])[0]
    return {"season": season, "games_derived": g["games"], "games_eligible": g["eligible"], "shots": s["shots"], "shots_located": s["located"],
            "features": [{"id": x["id"], "name": x["name"], "family": x["family"], "college": x.get("college", {"status": "supported", "reason": None})} for x in R.FEATURES],
            "unavailable_data": ["shot clock", "touches / passes / time of possession", "shot contest, catch-and-shoot vs off-the-dribble", "who drew a non-shooting foul",
                                 "tracking (speed, distance)", "official lineups on court (only substitutions)", "starter flag before tip (box starter flags are post-game)"]}


# ------------------------------------------------------------------ player payloads
@router.get("/api/features/player/{pid}")
def player_features(pid: int, season: str = CURRENT, stype: str = "regular", as_of: str | None = None, mode: str | None = None, last_n: int | None = None, refresh: bool = False,
                    teammate_on: int | None = None, teammate_off: int | None = None, opp_player_on: int | None = None, period: str | None = None, margin_band: str | None = None,
                    origin: str | None = None, is_home: str | None = None, opp: str | None = None, stint_age_min: float | None = None, stint_age_max: float | None = None,
                    last_n_games: int | None = None, lineup: str | None = None, def_lineup: str | None = None):
    sc = _scope(season, stype, as_of, mode, last_n)
    ctx = _ctx(teammate_on, teammate_off, opp_player_on, period, margin_band, origin, is_home, opp, stint_age_min, stint_age_max, last_n_games, lineup, def_lineup)
    return FS.get(pid, sc, ctx or None, refresh=refresh)


@router.get("/api/features/player/{pid}/games")
def player_games(pid: int, season: str = CURRENT, stype: str = "regular"):
    poss = F.possession_frame(_scope(season, stype, None), pid, "off")
    return {"games": sorted({(r["date"], r["gid"]) for r in poss})}


@router.get("/api/features/player/{pid}/{feature}")
def player_feature(pid: int, feature: str, season: str = CURRENT, stype: str = "regular", as_of: str | None = None, mode: str | None = None, gid: str | None = None,
                   teammate: int | None = None, event: str = "fga", teammate_on: int | None = None, teammate_off: int | None = None, period: str | None = None,
                   margin_band: str | None = None, origin: str | None = None, is_home: str | None = None, opp: str | None = None, stint_age_min: float | None = None,
                   stint_age_max: float | None = None, last_n_games: int | None = None, lineup: str | None = None, def_lineup: str | None = None):
    """Single feature from the cached default payload when no filter is set; with filters the payload for that context is
    fetched through the same cache (so the answer is identical to what the main endpoint returns)."""
    sc = _scope(season, stype, as_of, mode)
    ctx = _ctx(teammate_on, teammate_off, None, period, margin_band, origin, is_home, opp, stint_age_min, stint_age_max, last_n_games, lineup, def_lineup) or None
    if feature in ("timeline", "changepoints_game") or gid:
        from ..features import temporal as T
        poss = F.possession_frame(sc, pid, "off")
        g = gid or (poss[-1]["gid"] if poss else None)
        if not g:
            raise HTTPException(404, "no games")
        if feature == "timeline":
            return T.game_timeline(sc, pid, g, poss)
        if feature == "changepoints":
            return T.changepoints(sc, pid, poss, gid=g, event=event)
    p = FS.get(pid, sc, ctx)
    if feature == "shots":
        return {"n": len(p.get("shots", [])), "shots": p.get("shots", [])}
    if feature == "games":
        return {"games": p.get("games", [])}
    if feature in p:
        return p[feature]
    raise HTTPException(404, f"unknown feature {feature}")


@router.get("/api/features/compare")
def compare(pids: str, season: str = CURRENT, stype: str = "regular", as_of: str | None = None, mode: str | None = None):
    ids = [int(x) for x in pids.split(",") if x.strip()][:4]
    sc = _scope(season, stype, as_of, mode)
    rows = []
    for pid in ids:
        b = FS.get(pid, sc)
        if b.get("unsupported"):
            rows.append({"pid": pid, "unsupported": True, "reason": b.get("reason")}); continue
        g = lambda blk, k: (b.get(blk) or {}).get(k)        # noqa: E731
        rows.append({"pid": pid, "name": (b.get("identity") or {}).get("name"), "team": b.get("team"), "css": g("css", "shrunk"),
                     "oei_fga_per_min": ((b.get("oei") or {}).get("rate_per_off_min") or {}).get("fga"), "xsv_quality": g("xsv", "xpts_per_fga_quality"),
                     "xsv_conversion": g("xsv", "xpts_per_fga_conversion"), "actual_pts_per_fga": g("xsv", "actual_pts_per_fga"), "csmr_per_fga": g("csmr", "per_fga_shrunk"),
                     "sss_per_fga": g("sss", "surplus_per_fga"), "fgi_trips_per_100": g("fgi", "trips_per_100_poss"), "tov_per_100": g("tsm", "tov_per_100_poss"),
                     "tacr_per_100": g("tacr", "tacr_per_100_poss"), "uss_z": g("uss", "z"), "exposure": b.get("exposure")})
    return {"scope": {"season": sc.season, "stype": sc.stype, "as_of": sc.as_of.isoformat() if sc.as_of else None}, "players": rows}


@router.get("/api/features/team/{team}/{feature}")
def team_feature(team: str, feature: str, season: str = CURRENT, stype: str = "regular", as_of: str | None = None, mode: str | None = None):
    sc = _scope(season, stype, as_of, mode)
    from ..features import discovery as DI, lineups as LU, possession as PO
    if feature == "lie":
        return LU.lie(sc, team)
    if feature == "ore":
        return LU.ore(sc, team=team)
    if feature == "poe":
        return PO.poe(sc, team=team)
    if feature == "orrp":
        return PO.orrp(sc, team=team)
    if feature == "scev":
        return PO.scev(sc, team=team, league=PO.league_scev(sc))
    if feature == "sequences":
        return DI.sequences(sc, team=team)
    raise HTTPException(404, "unknown team feature")


@router.get("/api/features/league/{what}")
def league_feature(what: str, season: str = CURRENT, stype: str = "regular", as_of: str | None = None, mode: str | None = None):
    sc = _scope(season, stype, as_of, mode)
    from ..features import discovery as DI, possession as PO
    if what == "archetypes":
        return DI.archetypes(sc)
    if what == "lineup_archetypes":
        return DI.lineup_archetypes(sc)
    if what == "sequences":
        return DI.sequences(sc)
    if what == "tov_severity":
        return PO.league_tov_severity(sc)
    if what == "origin":
        return PO.league_origin_reference(sc)
    raise HTTPException(404, "unknown league feature")


# ------------------------------------------------------------------ cache / warm
@router.get("/api/features/cache")
def cache_stats():
    from ..features import cache as CA
    return {"cache": CA.stats(), "warm": dict(FS.warm_state), "data_version": db.derived_version()}


@router.post("/api/features/precompute")
def precompute(season: str = CURRENT, stype: str = "regular", force: bool = False, max_players: int | None = None, filters: bool = True):
    sc = _scope(season, stype, None)
    started = FS.start_precompute(sc, force=force, max_players=max_players, filters=None if filters else [None])
    return {"started": started, "warm": dict(FS.warm_state)}


@router.get("/api/features/warm")
def warm_status():
    return dict(FS.warm_state)


@router.post("/api/features/invalidate")
def invalidate(season: str | None = None):
    from ..features import cache as CA
    return {"removed": CA.invalidate(season)}


# ------------------------------------------------------------------ players / teams
@router.get("/api/players/search")
def player_search(q: str, season: str = CURRENT, limit: int = 20):
    like = f"%{q.strip().lower()}%"
    rows = db.q("""SELECT pg.pid, max(pg.name) AS name, any_value(pg.team) AS team_id, count(*) FILTER (WHERE pg.played) AS gp,
                          avg(pg.min_box) FILTER (WHERE pg.played) AS mpg, avg(pg.pts) FILTER (WHERE pg.played) AS ppg
                   FROM player_game pg JOIN games g USING (gid) WHERE g.season = ? AND lower(pg.name) LIKE ? GROUP BY pg.pid ORDER BY gp DESC, mpg DESC LIMIT ?""", [season, like, limit])
    teams = {t["team_id"]: t for t in db.q("SELECT * FROM teams WHERE season = ?", [season])}
    for r in rows:
        r["team"] = (teams.get(r["team_id"]) or {}).get("abbr"); r["team_name"] = (teams.get(r["team_id"]) or {}).get("name"); r["logo"] = (teams.get(r["team_id"]) or {}).get("logo")
        r["headshot"] = f"https://a.espncdn.com/i/headshots/mens-college-basketball/players/full/{r['pid']}.png"
    return rows


@router.get("/api/teams/list")
def teams_list(season: str = CURRENT):
    return db.q("""SELECT t.team_id, t.name, t.abbr, t.short_name, t.logo, t.conference, count(DISTINCT g.gid) AS games
                   FROM teams t LEFT JOIN games g ON g.season = t.season AND (g.home = t.team_id OR g.away = t.team_id)
                   WHERE t.season = ? GROUP BY ALL HAVING count(DISTINCT g.gid) > 0 ORDER BY t.name""", [season])


@router.get("/api/teams/{team_id}/roster")
def team_roster(team_id: str, season: str = CURRENT):
    rows = db.q("""SELECT pg.pid, max(pg.name) AS name, count(*) FILTER (WHERE pg.played) AS gp, avg(pg.min_box) FILTER (WHERE pg.played) AS mpg,
                          avg(pg.pts) FILTER (WHERE pg.played) AS ppg, avg(pg.fga) FILTER (WHERE pg.played) AS fga, sum(pg.starter::int) AS starts
                   FROM player_game pg JOIN games g USING (gid) WHERE g.season = ? AND pg.team = ? GROUP BY pg.pid ORDER BY mpg DESC NULLS LAST""", [season, team_id])
    ro = {r["pid"]: r for r in db.q("SELECT * FROM rosters WHERE season = ? AND team_id = ?", [season, team_id])}
    for r in rows:
        x = ro.get(r["pid"]) or {}
        r.update(jersey=x.get("jersey"), position=x.get("position"), height_in=x.get("height_in"), class_year=x.get("class_year"),
                 headshot=f"https://a.espncdn.com/i/headshots/mens-college-basketball/players/full/{r['pid']}.png")
    t = db.q("SELECT * FROM teams WHERE season = ? AND team_id = ?", [season, team_id])
    return {"team": t[0] if t else {"team_id": team_id}, "players": rows}


@router.get("/api/players")
def players_list(season: str = CURRENT, min_games: int = 3, limit: int = 300, team_id: str | None = None):
    """Rotation players for the Players page (sorted by minutes)."""
    w = " AND pg.team = ?" if team_id else ""
    rows = db.q(f"""SELECT pg.pid, max(pg.name) AS name, any_value(pg.team) AS team_id, count(*) FILTER (WHERE pg.played) AS gp, avg(pg.min_box) FILTER (WHERE pg.played) AS mpg,
                          avg(pg.pts) FILTER (WHERE pg.played) AS ppg
                   FROM player_game pg JOIN games g USING (gid) WHERE g.season = ?{w} GROUP BY pg.pid HAVING count(*) FILTER (WHERE pg.played) >= ? ORDER BY mpg DESC NULLS LAST LIMIT ?""",
                  [season] + ([team_id] if team_id else []) + [min_games, limit])
    teams = {t["team_id"]: t for t in db.q("SELECT * FROM teams WHERE season = ?", [season])}
    for r in rows:
        t = teams.get(r["team_id"]) or {}
        r.update(team=t.get("abbr"), team_name=t.get("name"), logo=t.get("logo"), headshot=f"https://a.espncdn.com/i/headshots/mens-college-basketball/players/full/{r['pid']}.png")
    return rows


def start_background_warm(delay_s: float = 20.0) -> None:
    """On API start: after a short delay, precompute any rotation player not fresh for the current data version."""
    def run():
        time.sleep(delay_s)
        try:
            FS.precompute(_scope(CURRENT, "regular", None))
        except Exception as e:  # noqa: BLE001
            FS.warm_state["last_error"] = f"startup warm: {type(e).__name__}: {e}"
    threading.Thread(target=run, daemon=True, name="ncaab-startup-warm").start()


@router.get("/api/players/{pid}")
def player_identity(pid: int, season: str = CURRENT):
    d = FS.player_identity(pid, season)
    if not d.get("name"):
        raise HTTPException(404, "unknown player")
    h = d.get("height_in")
    d["team"] = d.get("abbr"); d["pos"] = d.get("position"); d["class"] = d.get("class_year")
    d["height"] = f"{int(h // 12)}'{int(h % 12)}\"" if h else None
    return d


