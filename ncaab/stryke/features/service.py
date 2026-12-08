"""Orchestration for the NCAAB Advanced Stats payload (fork of stryke/features/service.py, NBA, read-only reference).

compute() builds the full payload for a player under a Scope and optional context filters; get() is the cached entry
point used by the API: a payload is keyed by (player, scope, filters) + FEATURE_VERSION and VALID FOR A DATA VERSION
(the derived store's content hash), served instantly when fresh, served stale-while-revalidate for up to STALE_MAX_S
after the data moved, and only computed synchronously on a true miss (which the precompute job tries to make
impossible for every rotation player). One feature failing never fails the payload (it degrades to an unsupported block).
"""
from __future__ import annotations

import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import cache as CA
from . import db
from . import frames as F
from . import registry as R
from .scope import Scope

_inflight: dict[str, threading.Event] = {}
_inflight_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ncaab-warm")   # one heavy job at a time


def _mod(name: str):
    import importlib
    return importlib.import_module(f"{__package__}.{name}")


def _ctx_key(ctx: dict | None) -> str:
    return "" if not ctx else "|".join(f"{k}={v}" for k, v in sorted(ctx.items()) if v not in (None, "", []))


def _safe(name: str, fn, *args, **kw) -> dict:
    try:
        return fn(*args, **kw)
    except Exception as e:  # noqa: BLE001
        return {"feature": name, "unsupported": True, "reason": f"computation failed: {type(e).__name__}: {e}", "error": True}


def player_identity(pid: int, season: str) -> dict:
    r = db.q("""SELECT r.name, r.team_id, r.jersey, r.position, r.height_in, r.weight_lb, r.class_year, t.name AS team_name, t.abbr, t.logo, t.conference
                FROM rosters r LEFT JOIN teams t ON t.season = r.season AND t.team_id = r.team_id
                WHERE r.season = ? AND r.pid = ? LIMIT 1""", [season, pid])
    if r:
        d = r[0]
    else:
        n = db.q("SELECT max(name) AS name, max(team) AS team_id FROM player_game WHERE pid = ?", [pid])
        d = {"name": n[0]["name"] if n else None, "team_id": n[0]["team_id"] if n else None}
    d["pid"] = pid
    d["headshot"] = f"https://a.espncdn.com/i/headshots/mens-college-basketball/players/full/{pid}.png"
    return d


def compute(pid: int, scope: Scope, ctx: dict | None = None) -> dict:
    """Full payload (no cache). ctx = {teammate_on, teammate_off, opp_player_on, period, margin_band, origin, is_home, opp,
    stint_age_min/max, last_n_games, lineup, def_lineup}."""
    U, SH, PO, LU, T, DI = (_mod(m) for m in ("usage", "shots", "possession", "lineups", "temporal", "discovery"))
    t0 = time.time()
    scope = scope.require("possessions")
    poss = F.possession_frame(scope, pid, "off")
    shots = F.shot_frame(scope, pid)
    team = F.player_team(scope, pid)
    bundle = _safe("bundle", SH.bundle_for, scope)
    if isinstance(bundle, dict) and bundle.get("unsupported"):
        bundle = None
    poss_c = U._filter(poss, ctx); shots_c = U._filter(shots, ctx)
    meta = (bundle or {}).get("meta", {})
    out = {"schema": R.SCHEMA_VERSION, "version": R.FEATURE_VERSION, "league": "ncaab-m", "pid": pid, "team": team, "identity": player_identity(pid, scope.season),
           "scope": {"season": scope.season, "stype": scope.stype, "as_of": scope.as_of.isoformat() if scope.as_of else None, "mode": scope.mode, "last_n": scope.last_n},
           "context": ctx or {}, "exposure": U.exposure(poss_c), "exposure_all": U.exposure(poss), "n_shots": len(shots_c),
           "n_shots_located": sum(1 for s in shots_c if s.get("located")),
           "bundle": {"bundle_id": meta.get("bundle_id") or meta.get("key") or "none", "train_through": meta.get("train_through"), "model_version": meta.get("model_version"),
                      "lineage": meta.get("lineage")} if bundle else None,
           "data": {"source": "ESPN college play-by-play (STRYKE-NCAAB store), reconstructed", "periods": "2 halves of 20 min + 5-min overtimes", "fit_seasons": [scope.season],
                    "derived_version": db.derived_version()}}
    if not poss:
        out["unsupported"] = True; out["reason"] = "no eligible possessions for this player in scope (games quarantined by reconstruction quality or none played)"
        return out
    # Family A
    out["css"] = _safe("css", U.css, scope, pid, ctx, poss)
    out["css_by"] = {k: [{kk: vv for kk, vv in x.items() if kk in ("value", "fga", "team_fga_on", "raw", "shrunk", "shrink_lo", "shrink_hi", "quality")} for x in U.css_by_context(scope, pid, k, poss_c)]
                     for k in ("period", "origin", "margin_band", "is_home")} if not out["css"].get("unsupported") else {}
    out["ure"] = _safe("ure", U.ure, scope, pid, poss, bundle=bundle)
    xs = _safe("xsv", SH.xsv, scope, pid, shots, bundle)
    out["xsv"] = {k: v for k, v in xs.items() if k != "per_shot"}
    xs_c = _safe("xsv", SH.xsv, scope, pid, shots_c, bundle) if ctx else xs
    per_shot = xs.get("per_shot", {}) if not xs.get("unsupported") else {}
    out["uef"] = _safe("uef", U.uef, scope, pid, poss, shots, {k: v["xpts_quality"] for k, v in per_shot.items()} if per_shot else None, league_curve=None)
    out["oei"] = _safe("oei", U.oei, scope, pid, poss, ctx)
    out["rsi"] = _safe("rsi", U.rsi, scope, pid, poss, shots)
    out["uss"] = _safe("uss", U.uss, scope, pid, poss, bundle=bundle)
    # Family B
    out["csmr"] = _safe("csmr", SH.csmr, scope, pid, shots_c, bundle, xs_c)
    out["sdd"] = _safe("sdd", SH.sdd, scope, pid, shots, ctx)
    out["sdd_drift"] = _safe("sdd_drift", SH.sdd_drift, scope, pid, shots)
    out["sgp"] = _safe("sgp", SH.sgp, scope, pid, shots, ctx)
    out["sss"] = _safe("sss", SH.sss, scope, pid, shots_c, bundle, xs_c)
    keep = ("gid", "date", "action_number", "period", "clock_s", "x", "y", "dist", "zone", "zone11", "family", "is3", "made", "pts", "origin", "assisted", "after_oreb", "transition_proxy",
            "stint_age_s", "margin_band", "off_lineup", "located")
    out["shots"] = [{k: s.get(k) for k in keep} | ({"xpts_quality": per_shot.get((s["gid"], s["action_number"]), {}).get("xpts_quality"),
                                                    "p_conversion": per_shot.get((s["gid"], s["action_number"]), {}).get("p_conversion")} if per_shot else {}) for s in shots_c]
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
    # temporal + discovery
    out["multi_horizon"] = _safe("multi_horizon", T.multi_horizon, scope, pid, poss)
    out["changepoints"] = _safe("changepoints", T.changepoints, scope, pid, poss)
    last_gid = poss[-1]["gid"]
    out["last_game_timeline"] = _safe("last_game_timeline", T.game_timeline, scope, pid, last_gid, poss)
    out["last_game_changepoints"] = _safe("last_game_changepoints", lambda: T.changepoints(scope, pid, poss, gid=last_gid)["within_game"])
    out["discovery"] = _safe("discovery", DI.screen_player, scope, pid, poss, shots)
    out["games"] = sorted({(r["date"], r["gid"]) for r in poss})
    out["seconds"] = round(time.time() - t0, 3)
    return out


# ------------------------------------------------------------------ cached entry point
def _key(pid: int, scope: Scope, ctx: dict | None) -> str:
    return CA.bundle_key(pid, scope, _ctx_key(ctx), R.FEATURE_VERSION)


def get(pid: int, scope: Scope, ctx: dict | None = None, *, refresh: bool = False, background_revalidate: bool = True) -> dict:
    """Cached payload. `cache` field: fresh | stale (revalidating in the background) | miss (computed now) | refresh."""
    dv = db.derived_version()
    key = _key(pid, scope, ctx)
    if not refresh:
        payload, state, info = CA.lookup(key, dv)
        if payload is not None:
            payload["cache"] = {"state": state, "computed_at": info.get("computed_at"), "data_version": info.get("data_version"), "current_data_version": dv}
            if state == "stale" and background_revalidate:
                _revalidate_async(pid, scope, ctx, key, dv)
            return payload
    t0 = time.time()
    payload = _compute_single_flight(pid, scope, ctx, key, dv)
    payload["cache"] = {"state": "refresh" if refresh else "miss", "computed_at": dt.datetime.now(dt.timezone.utc).isoformat(), "data_version": dv, "current_data_version": dv,
                        "seconds": round(time.time() - t0, 3)}
    return payload


def _compute_single_flight(pid, scope, ctx, key, dv):
    with _inflight_lock:
        ev = _inflight.get(key)
        mine = ev is None
        if mine:
            ev = _inflight[key] = threading.Event()
    if not mine:
        ev.wait(timeout=300)
        payload, state, _ = CA.lookup(key, dv)
        if payload is not None:
            return payload
    try:
        t0 = time.time()
        payload = compute(pid, scope, ctx)
        CA.put(key, pid, scope, _ctx_key(ctx), payload, time.time() - t0, dv)
        return payload
    finally:
        with _inflight_lock:
            _inflight.pop(key, None)
        ev.set()


def _revalidate_async(pid, scope, ctx, key, dv) -> None:
    with _inflight_lock:
        if key in _inflight:
            return
    _pool.submit(lambda: _safe("revalidate", _compute_single_flight, pid, scope, ctx, key, dv))


# ------------------------------------------------------------------ precompute (warm)
COMMON_FILTERS: list[dict | None] = [None, {"is_home": True}, {"is_home": False}, {"period": [1]}, {"period": [2]}, {"margin_band": ["close"]}]


def rotation_players(scope: Scope, min_games: int = 3, min_min: float = 40.0) -> list[int]:
    gw, gp = scope.require("possessions").game_where("g")
    rows = db.q(f"""SELECT pg.pid, count(*) gp, sum(coalesce(pg.min, 0)) mins FROM player_game pg JOIN games g USING (gid)
                    WHERE {gw} AND pg.played GROUP BY 1 HAVING count(*) >= ? AND sum(coalesce(pg.min, 0)) >= ? ORDER BY mins DESC""", gp + [min_games, min_min])
    return [int(r["pid"]) for r in rows]


warm_state = {"running": False, "done": 0, "total": 0, "started": None, "finished": None, "errors": 0, "data_version": None, "seconds": 0.0, "last_error": None}


def precompute(scope: Scope, *, filters: list | None = None, min_games: int = 3, min_min: float = 40.0, force: bool = False, max_players: int | None = None) -> dict:
    """Compute and cache every rotation player's payload (default view + common filter combos) for the current data version.
    Skips entries that are already fresh. Runs in the caller's thread (the API starts it in a background thread)."""
    if warm_state["running"]:
        return dict(warm_state)
    dv = db.derived_version()
    pids = rotation_players(scope, min_games, min_min)[:max_players]
    filters = COMMON_FILTERS if filters is None else filters
    # tier 1: the default view of EVERY player with games (first open is never a cold compute); tier 2: the common filter
    # combos for the core rotation (>= 8 games, >= 150 min), where the filter bar is actually used
    core = set(rotation_players(scope, 8, 150.0))
    jobs = [(p, None) for p in pids] + [(p, f) for p in pids if p in core for f in filters if f]
    warm_state.update(running=True, done=0, total=len(jobs), started=time.time(), finished=None, errors=0, data_version=dv, last_error=None)
    t0 = time.time()
    try:
        for pid, f in jobs:
            key = _key(pid, scope, f)
            if not force:
                payload, state, _ = CA.lookup(key, dv, light=True)
                if state == "fresh":
                    warm_state["done"] += 1
                    continue
            try:
                _compute_single_flight(pid, scope, f, key, dv)
            except Exception as e:  # noqa: BLE001
                warm_state["errors"] += 1; warm_state["last_error"] = f"{pid}: {type(e).__name__}: {e}"
            warm_state["done"] += 1
            time.sleep(0.02)
    finally:
        warm_state.update(running=False, finished=time.time(), seconds=time.time() - t0)
    return dict(warm_state)


def start_precompute(scope: Scope, **kw) -> bool:
    if warm_state["running"]:
        return False
    threading.Thread(target=precompute, args=(scope,), kwargs=kw, daemon=True, name="ncaab-precompute").start()
    return True
