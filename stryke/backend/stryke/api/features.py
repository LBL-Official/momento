"""Advanced statistical intelligence routes (/api/features/*) and the MACHINE v2 feature contract
(/api/machine/v2/*). Mounted by api/app.py with one include line."""
from __future__ import annotations

import datetime as dt
import json
import threading

from fastapi import APIRouter, HTTPException, Query

from ..metrics.scope import Scope, parse_as_of
from ..features import contract as C
from ..features import discovery as DI
from ..features import frames as F
from ..features import lineups as LU
from ..features import possession as PO
from ..features import registry as R
from ..features import service as FS
from ..features import shots as SH
from ..features import store as ST
from ..features import temporal as T
from ..features import usage as U
from ..features import validation as V

router = APIRouter()
_jobs: dict = {"validation": {"running": False, "phase": None, "error": None, "result": None}, "materialize": {"running": False, "done": 0, "total": 0, "error": None}}


def _scope(season: str, stype: str, as_of: str | None, mode: str | None, last_n: int | None = None) -> Scope:
    return Scope(season=season, stype=stype, as_of=parse_as_of(as_of), mode=mode or "completed_game", last_n=last_n)


def _ctx(teammate_on, teammate_off, opp_player_on, period, margin_band, origin, is_home, opp, stint_age_min, stint_age_max, last_n_games, lineup, def_lineup) -> dict:
    ctx = {"teammate_on": teammate_on, "teammate_off": teammate_off, "opp_player_on": opp_player_on, "period": [int(x) for x in period.split(",")] if period else None,
           "margin_band": margin_band.split(",") if margin_band else None, "origin": origin.split(",") if origin else None, "is_home": None if is_home is None else (is_home == "true"),
           "opp": opp.split(",") if opp else None, "stint_age_min": stint_age_min, "stint_age_max": stint_age_max, "last_n_games": last_n_games, "lineup": lineup, "def_lineup": def_lineup}
    return {k: v for k, v in ctx.items() if v not in (None, "", [])}


# ------------------------------------------------------------------ registry / definitions
@router.get("/api/features/definitions")
def feature_definitions():
    return R.definitions()


@router.get("/api/features/definitions/{fid}")
def feature_definition(fid: str):
    if fid not in R.BY_ID:
        raise HTTPException(404, "unknown feature")
    return R.BY_ID[fid]


# ------------------------------------------------------------------ player payloads
@router.get("/api/features/player/{pid}")
def player_features(pid: int, season: str, stype: str, as_of: str | None = None, mode: str | None = None, last_n: int | None = None, refresh: bool = False,
                    teammate_on: int | None = None, teammate_off: int | None = None, opp_player_on: int | None = None, period: str | None = None, margin_band: str | None = None, origin: str | None = None,
                    is_home: str | None = None, opp: str | None = None, stint_age_min: float | None = None, stint_age_max: float | None = None, last_n_games: int | None = None, lineup: str | None = None, def_lineup: str | None = None):
    sc = _scope(season, stype, as_of, mode, last_n)
    ctx = _ctx(teammate_on, teammate_off, opp_player_on, period, margin_band, origin, is_home, opp, stint_age_min, stint_age_max, last_n_games, lineup, def_lineup)
    out = FS.compute(pid, sc, ctx or None, use_cache=not refresh and not ctx, persist=not ctx)
    out.pop("shots", None) if len(out.get("shots", [])) > 4000 else None
    return out


@router.get("/api/features/player/{pid}/{feature}")
def player_feature(pid: int, feature: str, season: str, stype: str, as_of: str | None = None, mode: str | None = None, gid: str | None = None, teammate: int | None = None, event: str = "fga",
                   teammate_on: int | None = None, teammate_off: int | None = None, period: str | None = None, margin_band: str | None = None, origin: str | None = None, is_home: str | None = None, opp: str | None = None,
                   stint_age_min: float | None = None, stint_age_max: float | None = None, last_n_games: int | None = None, lineup: str | None = None, def_lineup: str | None = None):
    sc = _scope(season, stype, as_of, mode)
    ctx = _ctx(teammate_on, teammate_off, None, period, margin_band, origin, is_home, opp, stint_age_min, stint_age_max, last_n_games, lineup, def_lineup) or None
    poss = F.possession_frame(sc, pid, "off"); shots = F.shot_frame(sc, pid)
    b = SH.bundle_for(sc)
    if feature == "css":
        return U.css(sc, pid, ctx, poss)
    if feature == "css_by":
        key = (ctx or {}).get("by", "period")
        return {"by": key, "rows": U.css_by_context(sc, pid, key, poss)}
    if feature == "ure":
        return U.ure(sc, pid, poss, bundle=b)
    if feature == "uef":
        xs = SH.xsv(sc, pid, shots, b)
        return U.uef(sc, pid, poss, shots, {k: v["xpts_quality"] for k, v in xs.get("per_shot", {}).items()} if not xs.get("unsupported") else None)
    if feature == "oei":
        return U.oei(sc, pid, poss, ctx)
    if feature == "rsi":
        return U.rsi(sc, pid, poss, shots)
    if feature == "uss":
        return U.uss(sc, pid, poss, bundle=b)
    if feature == "xsv":
        return {k: v for k, v in SH.xsv(sc, pid, U._filter(shots, ctx), b).items() if k != "per_shot"}
    if feature == "csmr":
        return SH.csmr(sc, pid, U._filter(shots, ctx), b)
    if feature == "sdd":
        return SH.sdd(sc, pid, shots, ctx)
    if feature == "sdd_drift":
        return SH.sdd_drift(sc, pid, shots, teammate=teammate)
    if feature == "sgp":
        return SH.sgp(sc, pid, shots, ctx)
    if feature == "sss":
        return SH.sss(sc, pid, U._filter(shots, ctx), b)
    if feature == "scev":
        return PO.scev(sc, pid=pid, league=PO.league_scev(sc))
    if feature == "orrp":
        return PO.orrp(sc, pid=pid)
    if feature == "fgi":
        return PO.fgi(sc, pid, poss, ctx)
    if feature == "tsm":
        return PO.tsm(sc, pid, U._filter(poss, ctx))
    if feature == "poe":
        return PO.poe(sc, pid, poss=U._filter(poss, ctx))
    if feature == "tacr":
        xs = SH.xsv(sc, pid, U._filter(shots, ctx), b)
        return PO.tacr(sc, pid, U._filter(poss, ctx), U._filter(shots, ctx), xs)
    if feature == "lie":
        return LU.lie_for_player(sc, pid)
    if feature == "tsmi":
        return LU.tsmi(sc, pid, shots, SH.xsv(sc, pid, shots, b))
    if feature == "sce":
        return LU.sce(sc, pid, poss, shots, SH.xsv(sc, pid, shots, b))
    if feature == "psa":
        return LU.psa(sc, pid, poss)
    if feature == "ore":
        return LU.ore(sc, pid, gid=gid)
    if feature == "cps":
        return LU.cps(sc, pid, poss, shots, SH.xsv(sc, pid, shots, b))
    if feature == "timeline":
        g = gid or (poss[-1]["gid"] if poss else None)
        if not g:
            raise HTTPException(404, "no games")
        return T.game_timeline(sc, pid, g, poss)
    if feature == "multi_horizon":
        return T.multi_horizon(sc, pid, poss)
    if feature == "changepoints":
        return T.changepoints(sc, pid, poss, gid=gid, event=event)
    if feature == "discovery":
        return DI.screen_player(sc, pid, poss, shots)
    if feature == "shots":
        xs = SH.xsv(sc, pid, shots, b)
        return {"n": len(shots), "shots": [{k: s.get(k) for k in ("gid", "date", "action_number", "period", "clock_s", "x", "y", "dist", "angle", "zone", "zone11", "family", "is3", "made", "pts", "origin", "assisted", "after_oreb", "transition_proxy", "stint_age_s", "margin_band", "off_lineup", "def_lineup")}
                                           | ({"xpts_quality": xs["per_shot"].get((s["gid"], s["action_number"]), {}).get("xpts_quality"), "p_conversion": xs["per_shot"].get((s["gid"], s["action_number"]), {}).get("p_conversion")} if not xs.get("unsupported") else {}) for s in U._filter(shots, ctx)]}
    if feature == "games":
        return {"games": sorted({(r["date"], r["gid"]) for r in poss})}
    raise HTTPException(404, f"unknown feature {feature}")


@router.get("/api/features/compare")
def compare(pids: str, season: str, stype: str, as_of: str | None = None, mode: str | None = None):
    ids = [int(x) for x in pids.split(",") if x.strip()][:4]
    return FS.compare(ids, _scope(season, stype, as_of, mode))


@router.get("/api/features/team/{team}/{feature}")
def team_feature(team: str, feature: str, season: str, stype: str, as_of: str | None = None, mode: str | None = None):
    sc = _scope(season, stype, as_of, mode)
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
def league_feature(what: str, season: str, stype: str, as_of: str | None = None, mode: str | None = None):
    sc = _scope(season, stype, as_of, mode)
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


# ------------------------------------------------------------------ feature store / validation / discovery registry
@router.get("/api/features/store")
def store_query(feature_id: str | None = None, subject_id: str | None = None, season: str | None = None, stype: str | None = None, limit: int = 200):
    return {"rows": ST.query(feature_id, subject_id, season, stype, limit), "metrics": ST.metrics()}


@router.get("/api/features/validation")
def validation_results(season: str | None = None, task: str | None = None):
    return {"job": _jobs["validation"], "rows": ST.validations(season, task)}


@router.post("/api/features/validation/run")
def validation_run(season: str, stype: str = "regular", max_players: int = 60):
    j = _jobs["validation"]
    if j["running"]:
        return {"started": False, "job": j}
    sc = Scope(season=season, stype=stype)

    def run():
        j.update(running=True, phase="running", error=None)
        try:
            j["result"] = V.run_all(sc, max_players=max_players)
            j["phase"] = "done"
        except Exception as e:  # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {e}"; j["phase"] = "failed"
        finally:
            j["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


@router.get("/api/features/discoveries")
def discoveries(season: str | None = None, retained_only: bool = False, limit: int = 200):
    return {"rows": ST.discoveries(season, retained_only, limit)}


@router.post("/api/features/materialize")
def materialize(season: str, stype: str = "regular", min_min: float = 300.0, max_players: int = 150):
    """Precompute and cache the full payload for the season's rotation players (feature windows for the UI)."""
    j = _jobs["materialize"]
    if j["running"]:
        return {"started": False, "job": j}
    sc = Scope(season=season, stype=stype)
    pids = V._players(sc, min_min)[:max_players]

    def run():
        j.update(running=True, done=0, total=len(pids), error=None)
        try:
            for pid in pids:
                FS.compute(pid, sc, use_cache=False)
                j["done"] += 1
        except Exception as e:  # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {e}"
        finally:
            j["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"started": True, "total": len(pids)}


@router.post("/api/features/invalidate")
def invalidate(season: str | None = None):
    return {"removed": ST.invalidate_bundles(season)}


# ------------------------------------------------------------------ MACHINE v2 contract
@router.get("/api/machine/v2/schema")
def machine_schema():
    return C.schema()


@router.get("/api/machine/v2/player/{pid}/features")
def machine_player_features(pid: int, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game"):
    return C.player_features_asof(pid, _scope(season, stype, cutoff, mode))


@router.get("/api/machine/v2/player/{pid}/usage")
def machine_player_usage(pid: int, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game", teammate_off: int | None = None):
    return C.player_usage_distribution(pid, _scope(season, stype, cutoff, mode), teammate_off)


@router.get("/api/machine/v2/player/{pid}/shots")
def machine_player_shots(pid: int, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game"):
    return C.player_shot_distribution(pid, _scope(season, stype, cutoff, mode))


@router.get("/api/machine/v2/player/{pid}/efficiency")
def machine_player_efficiency(pid: int, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game"):
    return C.player_efficiency_profile(pid, _scope(season, stype, cutoff, mode))


@router.get("/api/machine/v2/player/{pid}/temporal")
def machine_player_temporal(pid: int, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game"):
    return C.temporal_player_profile(pid, _scope(season, stype, cutoff, mode))


@router.get("/api/machine/v2/lineup/features")
def machine_lineup_features(lineup: str, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game", opponent: str | None = None):
    return C.lineup_features_asof(lineup, _scope(season, stype, cutoff, mode), opponent)


@router.get("/api/machine/v2/team/{team}/possession")
def machine_team_possession(team: str, season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game"):
    return C.team_possession_profile(team, _scope(season, stype, cutoff, mode))


@router.get("/api/machine/v2/feature/{fid}")
def machine_feature_definition(fid: str):
    return C.feature_definition(fid)


@router.get("/api/machine/v2/provenance")
def machine_provenance(season: str, stype: str, cutoff: str | None = None, mode: str = "completed_game"):
    return C.provenance(_scope(season, stype, cutoff, mode))
