"""Orchestration: compute the full Advanced Stats payload for a player under a Scope (all 24 features + temporal +
discovery), share frames and bundle across features, cache it in the feature store, and persist key estimates as
as-of feature records. Context filters (dict) re-run the context-dependent features without the cache."""
from __future__ import annotations

import time

from ..metrics.scope import Scope
from . import discovery as DI
from . import frames as F
from . import lineups as LU
from . import possession as PO
from . import registry as R
from . import shots as SH
from . import store as ST
from . import temporal as T
from . import usage as U


def _ctx_key(ctx: dict | None) -> str:
    return "" if not ctx else "|".join(f"{k}={v}" for k, v in sorted(ctx.items()) if v not in (None, "", []))


def _safe(name: str, fn, *args, **kw) -> dict:
    """One feature failing never fails the payload: it degrades to an unsupported block with the reason."""
    try:
        return fn(*args, **kw)
    except Exception as e:  # noqa: BLE001
        return {"feature": name, "unsupported": True, "reason": f"computation failed: {type(e).__name__}: {e}", "error": True}


def compute(pid: int, scope: Scope, ctx: dict | None = None, use_cache: bool = True, persist: bool = True) -> dict:
    """Full payload. ctx (teammate_on/off, period, margin_band, origin, is_home, opp, stint_age_min/max, last_n_games,
    lineup, def_lineup) filters the context-aware features; the point-in-time cutoff lives in `scope`."""
    key = ST.bundle_key(pid, scope, _ctx_key(ctx))
    if use_cache:
        hit = ST.cached_bundle(key)
        if hit:
            hit["cache"] = "hit"
            return hit
    t0 = time.time()
    poss = F.possession_frame(scope, pid, "off")
    shots = F.shot_frame(scope, pid)
    team = F.player_team(scope, pid)
    bundle = SH.bundle_for(scope)
    from .usage import _filter
    poss_c = _filter(poss, ctx); shots_c = _filter(shots, ctx)
    out = {"schema": R.SCHEMA_VERSION, "version": R.FEATURE_VERSION, "pid": pid, "team": team, "scope": {"season": scope.season, "stype": scope.stype, "as_of": scope.as_of.isoformat() if scope.as_of else None, "mode": scope.mode, "last_n": scope.last_n},
           "context": ctx or {}, "exposure": U.exposure(poss_c), "exposure_all": U.exposure(poss), "n_shots": len(shots_c),
           "bundle": {"bundle_id": bundle["meta"].get("bundle_id") or bundle["meta"].get("key") or "legacy", "train_through": bundle["meta"].get("train_through"), "model_version": bundle["meta"].get("model_version"), "lineage": bundle["meta"].get("lineage")} if bundle else None}
    if not poss:
        out["unsupported"] = True; out["reason"] = "no possessions for this player in scope"
        return out
    # Family A
    out["css"] = _safe("css", U.css, scope, pid, ctx, poss)
    out["css_by"] = {k: [{kk: vv for kk, vv in x.items() if kk in ("value", "fga", "team_fga_on", "raw", "shrunk", "shrink_lo", "shrink_hi", "quality")} for x in U.css_by_context(scope, pid, k, poss_c)] for k in ("period", "origin", "margin_band", "is_home")}
    out["ure"] = _safe("ure", U.ure, scope, pid, poss, bundle=bundle)
    xs = _safe("xsv", SH.xsv, scope, pid, shots, bundle)
    out["xsv"] = {k: v for k, v in xs.items() if k != "per_shot"}
    xs_c = (_safe("xsv", SH.xsv, scope, pid, shots_c, bundle) if ctx else xs)
    out["uef"] = _safe("uef", lambda: U.uef(scope, pid, poss, shots, {k: v["xpts_quality"] for k, v in xs.get("per_shot", {}).items()} if not xs.get("unsupported") else None, league_curve=None))
    out["oei"] = _safe("oei", U.oei, scope, pid, poss, ctx)
    out["rsi"] = _safe("rsi", U.rsi, scope, pid, poss, shots)
    out["uss"] = _safe("uss", U.uss, scope, pid, poss, bundle=bundle)
    # Family B
    out["csmr"] = _safe("csmr", SH.csmr, scope, pid, shots_c, bundle, xs_c)
    out["sdd"] = _safe("sdd", SH.sdd, scope, pid, shots, ctx)
    out["sdd_drift"] = _safe("sdd_drift", SH.sdd_drift, scope, pid, shots)
    out["sgp"] = _safe("sgp", SH.sgp, scope, pid, shots, ctx)
    out["sss"] = _safe("sss", SH.sss, scope, pid, shots_c, bundle, xs_c)
    out["shots"] = [{k: s.get(k) for k in ("gid", "date", "action_number", "period", "clock_s", "x", "y", "dist", "zone", "zone11", "family", "is3", "made", "pts", "origin", "assisted", "after_oreb", "transition_proxy", "stint_age_s", "margin_band", "off_lineup")} | {"xpts_quality": xs["per_shot"].get((s["gid"], s["action_number"]), {}).get("xpts_quality"), "p_conversion": xs["per_shot"].get((s["gid"], s["action_number"]), {}).get("p_conversion")} for s in shots_c] if not xs.get("unsupported") else [{k: s.get(k) for k in ("gid", "date", "action_number", "period", "x", "y", "dist", "zone", "family", "is3", "made", "pts", "origin")} for s in shots_c]
    # Family C
    out["scev"] = _safe("scev", lambda: PO.scev(scope, pid=pid, league=PO.league_scev(scope)))
    out["orrp"] = _safe("orrp", lambda: PO.orrp(scope, pid=pid))
    out["fgi"] = _safe("fgi", PO.fgi, scope, pid, poss, ctx)
    out["tsm"] = _safe("tsm", PO.tsm, scope, pid, poss_c)
    out["poe"] = _safe("poe", PO.poe, scope, pid, poss=poss_c)
    out["tacr"] = _safe("tacr", PO.tacr, scope, pid, poss_c, shots_c, xs_c, out["fgi"])
    # Family D
    out["lie"] = _safe("lie", LU.lie_for_player, scope, pid, team)
    out["tsmi"] = _safe("tsmi", LU.tsmi, scope, pid, shots, xs)
    out["sce"] = _safe("sce", LU.sce, scope, pid, poss, shots, xs)
    out["psa"] = _safe("psa", LU.psa, scope, pid, poss, team)
    out["ore"] = _safe("ore", LU.ore, scope, pid, team)
    out["cps"] = _safe("cps", LU.cps, scope, pid, poss, shots, xs)
    # temporal
    out["multi_horizon"] = _safe("multi_horizon", T.multi_horizon, scope, pid, poss)
    out["changepoints"] = _safe("changepoints", T.changepoints, scope, pid, poss)
    last_gid = poss[-1]["gid"]
    out["last_game_timeline"] = _safe("last_game_timeline", T.game_timeline, scope, pid, last_gid, poss)
    out["last_game_changepoints"] = _safe("last_game_changepoints", lambda: T.changepoints(scope, pid, poss, gid=last_gid)["within_game"])
    # discovery
    out["discovery"] = _safe("discovery", DI.screen_player, scope, pid, poss, shots)
    out["seconds"] = time.time() - t0
    out["cache"] = "miss"
    if persist:
        try:
            ST.put_bundle(key, pid, scope, out, out["seconds"])
            _persist_estimates(pid, scope, ctx, out, bundle)
            if not ctx:
                ST.record_discoveries(scope, pid, out["discovery"])
        except Exception as e:  # noqa: BLE001
            out["persist_error"] = f"{type(e).__name__}: {e}"
    return out


def _persist_estimates(pid: int, scope: Scope, ctx: dict | None, out: dict, bundle: dict | None) -> None:
    c = out["css"]
    ST.record("css", "player", pid, scope, ctx, {"numerator": c["fga"], "denominator": c["team_fga_on"], "estimate": c["shrunk"], "raw": c["raw"], "shrunk": c["shrunk"], "lo": c["shrink_lo"], "hi": c["shrink_hi"], "eff_n": c["eff_n"], "quality": c["quality"]}, bundle=bundle)
    x = out["xsv"]
    if not x.get("unsupported"):
        ST.record("xsv", "player", pid, scope, ctx, {"numerator": x["xpts_per_fga_quality"] * x["n"], "denominator": x["n"], "estimate": x["xpts_per_fga_quality"], "raw": x["actual_pts_per_fga"], "adjusted": x["xpts_per_fga_conversion"], "eff_n": x["n"], "quality": x["quality"]}, bundle=bundle)
        cs = out["csmr"]
        if not cs.get("unsupported"):
            ST.record("csmr", "player", pid, scope, ctx, {"numerator": cs["total_points_above_expected"], "denominator": cs["n"], "estimate": cs["per_fga_shrunk"], "raw": cs["per_fga"], "shrunk": cs["per_fga_shrunk"], "lo": cs["boot_lo"], "hi": cs["boot_hi"], "eff_n": cs["n"], "quality": cs["quality"]}, bundle=bundle)
        ss = out["sss"]
        if not ss.get("unsupported"):
            ST.record("sss", "player", pid, scope, ctx, {"numerator": ss["total_surplus"], "denominator": ss["n"], "estimate": ss["surplus_per_fga"], "raw": ss["surplus_per_fga"], "lo": ss["boot_lo"], "hi": ss["boot_hi"], "eff_n": ss["n"], "quality": ss["quality"]}, bundle=bundle)
    o = out["oei"]
    ST.record("oei", "player", pid, scope, ctx, {"numerator": o["counts"].get("fga", 0), "denominator": o["exposure"]["off_minutes"], "estimate": o["rate_per_off_min"]["fga"], "raw": o["rate_raw"]["fga"], "shrunk": o["rate_per_off_min"]["fga"], "lo": o["rate_lo"]["fga"], "hi": o["rate_hi"]["fga"], "eff_n": o["exposure"]["team_poss"], "quality": o["quality"]}, unit="FGA per offensive minute", bundle=bundle)
    f = out["fgi"]
    ST.record("fgi", "player", pid, scope, ctx, {"numerator": f["trips"], "denominator": f["exposure"]["off_minutes"], "estimate": f["trips_per_off_min"], "raw": f["trips_per_off_min_raw"], "shrunk": f["trips_per_off_min"], "lo": f["trips_lo"], "hi": f["trips_hi"], "eff_n": f["exposure"]["team_poss"], "quality": f["quality"]}, bundle=bundle)
    orr = out["orrp"]
    if orr.get("player_credited_oreb") is not None:
        ST.record("orrp", "player", pid, scope, ctx, {"numerator": orr["player_credited_oreb"], "denominator": orr["reboundable_misses"], "estimate": orr["player_oreb_per_reboundable_miss_on"], "raw": orr["player_oreb_per_reboundable_miss_on"], "eff_n": orr["reboundable_misses"], "quality": orr["quality"]}, bundle=bundle)
    t = out["tacr"]
    if not t.get("unsupported"):
        ST.record("tacr", "player", pid, scope, ctx, {"numerator": t["expected_value"], "denominator": t["exposure"]["team_poss"], "estimate": t["tacr_per_100_poss"], "raw": t["actual_per_100_poss"], "eff_n": t["exposure"]["team_poss"], "quality": t["quality"]}, bundle=bundle)
    for w in out["rsi"].get("windows", []):
        ST.record("rsi", "player", pid, scope, {"window": w["window"]}, {"estimate": w["rsi"], "raw": w["rsi"], "eff_n": sum((c or {}).get("n_recent", 0) for c in w["components"].values()), "quality": "moderate"}, bundle=bundle)
    u = out["uss"]
    if not u.get("unsupported"):
        ST.record("uss", "player", pid, scope, {"window": u["window_games"]}, {"numerator": u["actual_fga"], "denominator": u["eligible_team_fga"], "estimate": u["z"], "raw": u["actual_share"], "adjusted": u["expected_share"], "eff_n": u["eligible_team_fga"], "quality": u["evidence"]}, bundle=bundle)


def compare(pids: list[int], scope: Scope) -> dict:
    """Side-by-side summary for two or more players (same scope)."""
    rows = []
    for pid in pids:
        b = compute(pid, scope)
        if b.get("unsupported"):
            rows.append({"pid": pid, "unsupported": True, "reason": b.get("reason")}); continue
        rows.append({"pid": pid, "team": b["team"], "css": b["css"]["shrunk"], "oei_fga_per_min": b["oei"]["rate_per_off_min"]["fga"], "xsv_quality": b["xsv"].get("xpts_per_fga_quality"), "xsv_conversion": b["xsv"].get("xpts_per_fga_conversion"),
                     "actual_pts_per_fga": b["xsv"].get("actual_pts_per_fga"), "csmr_per_fga": b["csmr"].get("per_fga_shrunk"), "sss_per_fga": b["sss"].get("surplus_per_fga"), "fgi_trips_per_100": b["fgi"]["trips_per_100_poss"],
                     "tov_per_100": b["tsm"]["tov_per_100_poss"], "tacr_per_100": b["tacr"].get("tacr_per_100_poss"), "rsi_10": next((w["rsi"] for w in b["rsi"].get("windows", []) if w["window"] == 10), None),
                     "uss_z": b["uss"].get("z"), "three_share": b["sdd"]["two_three"].get("three"), "rim_share": b["sdd"]["zone"].get("ra"), "exposure": b["exposure"]})
    return {"scope": {"season": scope.season, "stype": scope.stype, "as_of": scope.as_of.isoformat() if scope.as_of else None}, "players": rows}
