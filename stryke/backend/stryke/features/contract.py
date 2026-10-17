"""MACHINE v2 feature contract (backend only; no simulation logic). Every response carries the schema version, the
subject, the requested cutoff, the actual availability cutoff (last eligible observation / bundle training cutoff),
model version, conditional context, estimates with uncertainty and effective n, and a quality status. Probability
distributions are normalized; missing data yields documented fallbacks with reliability flags, never fabricated
precision."""
from __future__ import annotations

import datetime as dt

import numpy as np

from ..metrics.scope import Scope
from ..metrics import pit
from ..models import service as MS
from . import frames as F
from . import lineups as LU
from . import possession as PO
from . import registry as R
from . import shots as SH
from . import stats as S
from . import temporal as T
from . import usage as U

CONTRACT_VERSION = "machine-features/2.0.0"


def _envelope(scope: Scope, subject: dict, bundle: dict | None, body: dict, quality: str, fallbacks: list[str] | None = None) -> dict:
    meta = (bundle or {}).get("meta") or {}
    lin = meta.get("lineage") or {}
    avail = _availability(scope)
    return {"schema": CONTRACT_VERSION, "feature_version": R.FEATURE_VERSION, "subject": subject,
            "requested_cutoff": scope.as_of.isoformat() if scope.as_of else None, "knowledge_mode": scope.mode, "actual_availability_cutoff": avail,
            "model": {"bundle_id": meta.get("bundle_id"), "model_version": meta.get("model_version"), "train_through": meta.get("train_through"), "knowledge_cutoff": lin.get("cutoff"), "max_eligible_observation": lin.get("max_eligible_observation")} if bundle else None,
            "replay_integrity": pit.describe(scope.mode, scope.as_of), "quality": quality, "fallbacks": fallbacks or [], "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), **body}


def _availability(scope: Scope) -> str | None:
    from ..store import db
    gw, gp = scope.game_where("g")
    r = db.q(f"SELECT max(coalesce(final_at, tip)) t FROM games g WHERE {gw}", gp)
    return str(r[0]["t"]) if r and r[0]["t"] else None


def _norm(d: dict) -> dict:
    tot = sum(v for v in d.values() if v is not None)
    return {k: (v / tot if tot > 0 else 1 / len(d)) for k, v in d.items()} if d else {}


def schema() -> dict:
    return {"schema": CONTRACT_VERSION, "feature_version": R.FEATURE_VERSION, "knowledge_modes": list(pit.MODES),
            "operations": {"player_features_asof": "/api/machine/v2/player/{pid}/features", "player_usage_distribution": "/api/machine/v2/player/{pid}/usage", "player_shot_distribution": "/api/machine/v2/player/{pid}/shots",
                           "player_efficiency_profile": "/api/machine/v2/player/{pid}/efficiency", "temporal_player_profile": "/api/machine/v2/player/{pid}/temporal", "lineup_features_asof": "/api/machine/v2/lineup/features",
                           "team_possession_profile": "/api/machine/v2/team/{team}/possession", "feature_definition": "/api/machine/v2/feature/{fid}", "provenance": "/api/machine/v2/provenance"},
            "envelope": ["schema", "feature_version", "subject", "requested_cutoff", "knowledge_mode", "actual_availability_cutoff", "model", "replay_integrity", "quality", "fallbacks", "generated_at"],
            "distributions": "every *_distribution field sums to 1 (normalized Dirichlet-smoothed estimates); eff_n and intervals accompany estimates",
            "compatibility": "additive changes bump the minor version; renamed or removed fields bump the major version; bundle ids pin model artifacts"}


def feature_definition(fid: str) -> dict:
    if fid not in R.BY_ID:
        return {"schema": CONTRACT_VERSION, "error": "unknown feature", "known": sorted(R.BY_ID)}
    return {"schema": CONTRACT_VERSION, **R.BY_ID[fid]}


def provenance(scope: Scope) -> dict:
    from ..store import db
    gw, gp = scope.game_where("g")
    g = db.q(f"SELECT count(*) n, min(date) d0, max(date) d1, sum(CASE WHEN source_pbp LIKE 'espn%' THEN 1 ELSE 0 END) espn, max(engine_version) ev FROM games g WHERE {gw}", gp)[0]
    b = SH.bundle_for(scope)
    return _envelope(scope, {"type": "scope"}, b, {"games_eligible": g["n"], "first_date": str(g["d0"]), "last_date": str(g["d1"]), "espn_era_games": g["espn"], "engine_version": g["ev"],
                                                  "sources": ["NBA liveData play-by-play (S3 mirror) 2019-20+", "ESPN site API plays 2015-16..2018-19 (normalized)"], "unavailable_inputs": ["touches / passes", "defender distance / contests", "shot clock", "tracking", "historical injury reports & lineup announcements"]},
                     "high" if g["n"] >= 200 else "low")


# ------------------------------------------------------------------ operations
def player_features_asof(pid: int, scope: Scope) -> dict:
    poss = F.possession_frame(scope, pid, "off"); shots = F.shot_frame(scope, pid)
    b = SH.bundle_for(scope)
    fb = []
    if not poss:
        return _envelope(scope, {"type": "player", "pid": pid}, b, {"features": {}, "unsupported": True, "reason": "no eligible possessions before the cutoff"}, "insufficient", ["no data: caller should fall back to league priors"])
    ex = U.exposure(poss)
    css = U.css(scope, pid, None, poss); oei = U.oei(scope, pid, poss); fgi = PO.fgi(scope, pid, poss); tsm = PO.tsm(scope, pid, poss); orr = PO.orrp(scope, pid=pid)
    xs = SH.xsv(scope, pid, shots, b)
    if xs.get("unsupported"):
        fb.append("xsv unavailable (no eligible bundle): efficiency fields are null")
    body = {"features": {
        "css": {"estimate": css["shrunk"], "raw": css["raw"], "lo": css["shrink_lo"], "hi": css["shrink_hi"], "eff_n": css["eff_n"], "quality": css["quality"], "unit": "probability"},
        "oei_per_off_min": {k: {"estimate": oei["rate_per_off_min"][k], "raw": oei["rate_raw"][k], "lo": oei["rate_lo"][k], "hi": oei["rate_hi"][k]} for k in oei["rate_per_off_min"]} | {"eff_n": ex["team_poss"], "quality": oei["quality"]},
        "fgi": {"trips_per_off_min": fgi["trips_per_off_min"], "lo": fgi["trips_lo"], "hi": fgi["trips_hi"], "fta_per_trip": fgi["fta_per_trip"], "ft_pct": fgi["ft_pct_shrunk"], "eff_n": ex["team_poss"], "quality": fgi["quality"]},
        "tsm": {"type_distribution": _norm(tsm["type_probs"]), "expected_opponent_pts_per_tov": tsm["expected_opponent_pts_per_tov"], "eff_n": tsm["n_turnovers"], "quality": tsm["quality"]},
        "orrp_player": {"credited_oreb_per_reboundable_miss_on": orr.get("player_oreb_per_reboundable_miss_on"), "eff_n": orr["reboundable_misses"], "quality": orr["quality"]},
        "xsv": None if xs.get("unsupported") else {"xpts_per_fga_quality": xs["xpts_per_fga_quality"], "xpts_per_fga_conversion": xs["xpts_per_fga_conversion"], "actual": xs["actual_pts_per_fga"], "eff_n": xs["n"], "quality": xs["quality"]},
    }, "exposure": ex}
    q = css["quality"]
    return _envelope(scope, {"type": "player", "pid": pid, "team": F.player_team(scope, pid)}, b, body, q, fb)


def player_usage_distribution(pid: int, scope: Scope, teammate_off: int | None = None) -> dict:
    poss = F.possession_frame(scope, pid, "off")
    b = SH.bundle_for(scope)
    ctx = {"teammate_off": teammate_off} if teammate_off else None
    if not poss:
        return _envelope(scope, {"type": "player", "pid": pid}, b, {"unsupported": True, "terminal_event_distribution": None}, "insufficient", ["no data"])
    oei = U.oei(scope, pid, poss, ctx)
    css = U.css(scope, pid, ctx, poss)
    dist = {k: v for k, v in oei["per_possession_distribution"].items() if v is not None}
    return _envelope(scope, {"type": "player", "pid": pid}, b, {"context": ctx or {}, "shot_share": {"estimate": css["shrunk"], "lo": css["shrink_lo"], "hi": css["shrink_hi"], "eff_n": css["eff_n"]},
                                                              "terminal_event_distribution": _norm(dist), "distribution_note": "per team possession while on court: player FGA / FT trip / turnover / other player's ending / team-attributed ending",
                                                              "eff_n": oei["exposure"]["team_poss"]}, oei["quality"])


def player_shot_distribution(pid: int, scope: Scope) -> dict:
    shots = F.shot_frame(scope, pid)
    b = SH.bundle_for(scope)
    if not shots:
        return _envelope(scope, {"type": "player", "pid": pid}, b, {"unsupported": True}, "insufficient", ["no attempts before the cutoff: use league zone mix"])
    sdd = SH.sdd(scope, pid, shots)
    xs = SH.xsv(scope, pid, shots, b)
    fam_zone = {}
    if not xs.get("unsupported"):
        fam_zone = {z: {"p_make_quality": None, "p_make_conversion": None} for z in SH.ZONES}
        for z, d in xs["by_zone"].items():
            fam_zone[z] = {"n": d["n"], "xpts_quality": d["xpts_quality"], "xpts_conversion": d["xpts_conversion"], "p_make_quality": d["xpts_quality"] / (3 if z in ("corner3", "atb3") else 2), "p_make_conversion": d["xpts_conversion"] / (3 if z in ("corner3", "atb3") else 2)}
    return _envelope(scope, {"type": "player", "pid": pid}, b, {"zone_distribution": _norm(sdd["zone"]), "family_distribution": _norm(sdd["family"]), "two_three": sdd["two_three"], "make_by_zone": fam_zone,
                                                              "eff_n": sdd["n"], "quality": sdd["quality"]}, sdd["quality"], [] if not xs.get("unsupported") else ["make probabilities unavailable (no eligible bundle)"])


def player_efficiency_profile(pid: int, scope: Scope) -> dict:
    poss = F.possession_frame(scope, pid, "off"); shots = F.shot_frame(scope, pid)
    b = SH.bundle_for(scope)
    if not poss:
        return _envelope(scope, {"type": "player", "pid": pid}, b, {"unsupported": True}, "insufficient", ["no data"])
    xs = SH.xsv(scope, pid, shots, b)
    fgi = PO.fgi(scope, pid, poss)
    body = {"fgi": {"trips_per_100": fgi["trips_per_100_poss"], "fta_per_trip": fgi["fta_per_trip"], "ft_pct": fgi["ft_pct_shrunk"]}, "poe": {o: {"n": v["n"], "ppp_shrunk": v["ppp_shrunk"], "player_fga_share": v.get("player_fga_share")} for o, v in PO.poe(scope, pid, poss=poss)["origins"].items()}}
    if not xs.get("unsupported"):
        cs = SH.csmr(scope, pid, shots, b, xs); ss = SH.sss(scope, pid, shots, b, xs); ta = PO.tacr(scope, pid, poss, shots, xs, fgi)
        body.update(xsv={"quality": xs["xpts_per_fga_quality"], "conversion": xs["xpts_per_fga_conversion"], "actual": xs["actual_pts_per_fga"], "eff_n": xs["n"]}, csmr={"per_fga_shrunk": cs["per_fga_shrunk"], "lo": cs["boot_lo"], "hi": cs["boot_hi"]},
                    sss={"per_fga": ss["surplus_per_fga"], "lo": ss["boot_lo"], "hi": ss["boot_hi"]}, tacr={"per_100": ta["tacr_per_100_poss"], "per_off_min": ta["tacr_per_off_min"], "actual_per_100": ta["actual_per_100_poss"]})
        q = xs["quality"]; fb = []
    else:
        q = "low"; fb = ["no eligible bundle before the cutoff: xSV / CSMR / SSS / TACR null"]
    return _envelope(scope, {"type": "player", "pid": pid}, b, body, q, fb)


def temporal_player_profile(pid: int, scope: Scope) -> dict:
    poss = F.possession_frame(scope, pid, "off")
    b = SH.bundle_for(scope)
    if not poss:
        return _envelope(scope, {"type": "player", "pid": pid}, b, {"unsupported": True}, "insufficient", ["no data"])
    mh = T.multi_horizon(scope, pid, poss); cp = T.changepoints(scope, pid, poss)
    return _envelope(scope, {"type": "player", "pid": pid}, b, {"season_rates_per_off_min": mh["season"], "horizons": mh["horizons"], "decayed": mh["decayed"], "changepoints": cp["across_games"]["changepoints"], "n_games": mh["n_games"]},
                     "high" if mh["n_games"] >= 20 else "moderate" if mh["n_games"] >= 8 else "low")


def lineup_features_asof(lineup: str, scope: Scope, opponent: str | None = None) -> dict:
    scope = scope.require("possessions")
    pids = F.lineup_pids(lineup)
    b = SH.bundle_for(scope)
    if len(pids) != 5:
        return _envelope(scope, {"type": "lineup", "lineup": lineup}, b, {"unsupported": True, "reason": "a lineup is five player ids joined by '-'"}, "insufficient")
    team = F.player_team(scope, pids[0])
    from ..store import db
    gw, gp = scope.game_where("g")
    key = "-".join(str(p) for p in sorted(pids))
    rows = db.q(f"SELECT count(*) n, avg(p.pts) ppp, avg(p.end_s - p.start_s) dur, avg(p.oreb) oreb, avg(p.tov) tov FROM possessions p JOIN games g USING (gid) WHERE {gw} AND p.off_lineup = ?", gp + [key])[0]
    n = int(rows["n"] or 0)
    shares = {}
    if n:
        cnt = db.q(f"SELECT s.pid, count(*) c FROM shots s JOIN games g USING (gid) WHERE {gw} AND s.off_lineup = ? GROUP BY 1", gp + [key])
        c = {int(r["pid"]): r["c"] for r in cnt}
        shares = _norm({str(p): c.get(p, 0) + 0.5 for p in pids})
    lg = PO.league_origin_reference(scope)
    lg_ppp = float(np.average([v["ppp"] for v in lg["origins"].values()], weights=[v["n"] for v in lg["origins"].values()])) if lg["origins"] else 1.1
    sh = S.shrink_mean(rows["ppp"] * n if n else 0, n, lg_ppp, 100.0)
    ent = S.entropy_norm(list(shares.values())) if shares else None
    inter = []
    if team:
        full = LU.lie(scope, team)
        if not full.get("unsupported"):
            inter = [p for p in full["pairs"] if set(p["pair"]) <= set(pids)]
    return _envelope(scope, {"type": "lineup", "lineup": key, "team": team}, b, {"possessions": n, "ppp_raw": rows["ppp"], "ppp_shrunk": sh["posterior"], "league_ppp": lg_ppp, "duration_s": rows["dur"], "oreb_rate": rows["oreb"], "tov_rate": rows["tov"],
                                                                                 "shot_share_distribution": shares, "role_entropy": ent, "pair_interactions_per_100": inter, "opponent": opponent},
                     "high" if n >= 300 else "moderate" if n >= 100 else "low", [] if n >= 100 else ["lineup has < 100 possessions: PPP shrunk toward league"])


def team_possession_profile(team: str, scope: Scope) -> dict:
    b = SH.bundle_for(scope)
    poe = PO.poe(scope, team=team); orr = PO.orrp(scope, team=team); sev = PO.league_tov_severity(scope)
    rows = F.team_frame(scope, team)
    dur = [r["dur"] for r in rows]
    body = {"origins": {o: {"share": v["share"], "ppp_shrunk": v["ppp_shrunk"], "duration_s": v["duration_s"], "fga_rate": v["fga_rate"], "tov_rate": v["tov_rate"], "oreb_rate": v["oreb_rate"], "ft_trip_rate": v["ft_trip_rate"], "n": v["n"]} for o, v in poe["origins"].items()},
            "origin_distribution": _norm({o: v["n"] for o, v in poe["origins"].items()}), "orrp_live": orr["orrp_live_shrunk"], "orrp_lo": orr["orrp_lo"], "orrp_hi": orr["orrp_hi"],
            "possession_duration": {"mean_s": float(np.mean(dur)) if dur else None, "quantiles_s": {str(q): float(np.quantile(dur, q)) for q in (0.1, 0.25, 0.5, 0.75, 0.9)} if dur else {}},
            "tov_severity": sev["severity"], "n_possessions": len(rows)}
    return _envelope(scope, {"type": "team", "team": team}, b, body, "high" if len(rows) >= 2000 else "moderate" if len(rows) >= 500 else "low")
