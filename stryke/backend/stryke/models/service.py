"""Fit / store / serve the conditional models per (season, competition).

fit(scope):
  1. chronological split: train = first ~80% of game dates, holdout = the rest (never used to fit anything scored)
  2. defensive indices from TRAIN shots only; usage, selection and make models fitted on train; scored on holdout
     (log loss, Brier, reliability, baselines)
  3. refit on all games in scope for serving; artifacts + the holdout calibration saved under MODELS/<season>_<stype>/
Artifacts are plain JSON so a fit is reproducible from the stored observations.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

import numpy as np

from .. import config
from ..metrics.scope import Scope
from ..metrics import registry
from ..reconstruct.shots import ZONE11, ZONE11_PRIMARY
from ..store import db
from . import data as D
from .make import MakeModel, _ctx as make_ctx
from .selection import SelectionModel, _ctx as sel_ctx
from .usage import UsageModel
from . import calibration

_loaded: dict[str, dict] = {}
_lock = threading.Lock()
_job: dict = {"running": False, "phase": None, "key": None, "started_at": None, "error": None}


def key_of(scope: Scope) -> str:
    return f"{scope.season}_{scope.stype}"


def art_dir(scope: Scope):
    return config.MODELS / key_of(scope)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def fit(scope: Scope, holdout_frac: float = 0.2) -> dict:
    t0 = time.time()
    _job.update(running=True, phase="loading", key=key_of(scope), started_at=_now(), error=None)
    try:
        shots = D.shots(scope)
        poss = D.possessions(scope)
        if len(shots) < 500 or len(poss) < 500:
            raise ValueError(f"not enough data in scope ({len(shots)} shots, {len(poss)} possessions)")
        cal = calibration.run(scope, shots, poss, holdout_frac, progress=lambda ph: _job.__setitem__("phase", ph))
        last_train = cal["split"]["last_train_date"]
        _job["phase"] = "refit on all games"
        defidx = D.defensive_indices(scope)
        um_all, sm_all, mm_all = UsageModel(), SelectionModel(), MakeModel()
        info_u = um_all.fit(poss, D.player_usage_baseline(poss), defidx)
        info_s = sm_all.fit(shots, defidx)
        info_m = mm_all.fit(shots, defidx)
        d = art_dir(scope)
        d.mkdir(parents=True, exist_ok=True)
        meta = {"key": key_of(scope), "season": scope.season, "stype": scope.stype, "fitted_at": _now(), "model_version": registry.MODEL_VERSION,
                "engine_version": db.ENGINE_VERSION, "n_shots": len(shots), "n_poss": len(poss), "train_through": last_train,
                "info": {"usage": info_u, "selection": info_s, "make": info_m}, "cal": cal, "seconds": round(time.time() - t0, 1)}
        (d / "usage.json").write_text(json.dumps(um_all.to_dict()))
        (d / "selection.json").write_text(json.dumps(sm_all.to_dict()))
        (d / "make.json").write_text(json.dumps(mm_all.to_dict()))
        (d / "defidx.json").write_text(json.dumps({str(k): v for k, v in defidx.items()}))
        (d / "meta.json").write_text(json.dumps(meta, indent=1))
        with _lock:
            _loaded.pop(key_of(scope), None)
        return meta
    except Exception as e:  # noqa: BLE001
        _job["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        _job.update(running=False, phase=None)


def fit_async(scope: Scope) -> bool:
    if _job["running"]:
        return False
    threading.Thread(target=lambda: _safe_fit(scope), daemon=True).start()
    return True


def _safe_fit(scope: Scope):
    try:
        fit(scope)
    except Exception:  # noqa: BLE001 - recorded in _job
        pass


def load(scope: Scope) -> dict | None:
    k = key_of(scope)
    with _lock:
        if k in _loaded:
            return _loaded[k]
    d = art_dir(scope)
    if not (d / "meta.json").exists():
        return None
    bundle = {"meta": json.loads((d / "meta.json").read_text()), "usage": UsageModel.from_dict(json.loads((d / "usage.json").read_text())),
              "selection": SelectionModel.from_dict(json.loads((d / "selection.json").read_text())), "make": MakeModel.from_dict(json.loads((d / "make.json").read_text())),
              "defidx": {int(k_): v for k_, v in json.loads((d / "defidx.json").read_text()).items()}}
    with _lock:
        _loaded[k] = bundle
    return bundle


def status() -> dict:
    fitted = []
    if config.MODELS.exists():
        for d in sorted(config.MODELS.iterdir()):
            mp = d / "meta.json"
            if mp.exists():
                try:
                    fitted.append(json.loads(mp.read_text()))
                except ValueError:
                    pass
    return {"running": _job["running"], "status": dict(_job), "fitted": fitted, "model_version": registry.MODEL_VERSION}


# ------------------------------------------------------------------ player-facing
def player_conditional(scope: Scope, pid: int, filters: dict | None = None) -> dict | None:
    """Per-zone11 model expectations over the player's own attempts (optionally filtered like the shot profile) + usage."""
    b = load(scope)
    if b is None:
        return None
    from ..metrics import shotprofile
    sw, sp = shotprofile._shot_where(scope, pid, filters=filters)
    rows = db.q(f"""SELECT s.gid, g.date, s.pid, s.zone, s.zone11, s.dist, s.angle, s.is3, s.made, s.pts, s.mech_class, s.period, s.clock_s, s.score_diff,
                           s.off_lineup, s.def_lineup FROM shots s JOIN games g USING (gid) WHERE {sw}""", sp)
    out: dict = {"model_version": b["meta"]["model_version"], "fitted_at": b["meta"]["fitted_at"], "zones": {}, "usage": None}
    if rows:
        p_full = b["make"].predict(rows, b["defidx"], "full")
        p_player = b["make"].predict(rows, b["defidx"], "player")
        z11 = np.array([r["zone11"] for r in rows])
        made = np.array([1.0 if r["made"] else 0.0 for r in rows])
        for z in ZONE11:
            m = z11 == z
            if m.sum() == 0:
                continue
            val = 3 if ZONE11_PRIMARY[z] in ("corner3", "atb3") else 2
            xfg = float(p_full[m].mean())
            out["zones"][z] = {"n": int(m.sum()), "xfg": xfg, "xfg_nocontext": float(p_player[m].mean()), "obs": float(made[m].mean()),
                               "resid": float(made[m].mean() - xfg), "xppa": xfg * val, "sel_share": None}
        # context-conditional selection share per primary zone, averaged over the attempts' contexts
        sel = np.array([b["selection"].probs(pid, sel_ctx(r, b["defidx"])) for r in rows]).mean(0)
        for z in ZONE11:
            if z in out["zones"]:
                out["zones"][z]["sel_share_primary"] = float(sel[D.ZIDX[ZONE11_PRIMARY[z]]])
        out["selection_primary"] = {z: float(sel[i]) for z, i in D.ZIDX.items()}
        out["selection_unconditional"] = {z: float(v) for z, v in zip(D.ZONES, b["selection"].probs(pid))}
    um: UsageModel = b["usage"]
    if pid in um.u:
        team_row = db.q("SELECT arg_max(team, date) AS team FROM (SELECT p.team, g.date FROM player_game p JOIN games g USING (gid) WHERE p.pid = ?)", [pid])
        team = team_row[0]["team"] if team_row else None
        gw, gp = scope.game_where("g")
        top = db.q(f"""SELECT off_lineup, count(*) n, sum(CASE WHEN end_pid = ? THEN 1 ELSE 0 END) k FROM possessions p JOIN games g USING (gid)
                       WHERE {gw} AND p.off = ? AND list_contains(string_split(off_lineup, '-'), ?) GROUP BY 1 ORDER BY n DESC LIMIT 6""", [pid] + gp + [team, str(pid)])
        scenarios = []
        names = {}
        allp = sorted({int(q) for r in top for q in r["off_lineup"].split("-")})
        if allp:
            names = {r["pid"]: r["name_i"] for r in db.q("SELECT pid, any_value(name_i) AS name_i FROM player_game WHERE pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1", [allp])}
        for r in top:
            five = [int(q) for q in r["off_lineup"].split("-")]
            if len(five) != 5:
                continue
            pr = um.context_probs(five, "", b["defidx"])
            scenarios.append({"label": "with " + ", ".join(names.get(q, str(q)) for q in five if q != pid), "model": pr[five.index(pid)], "observed": r["k"] / r["n"], "n": r["n"]})
        base = um.base.get(pid)
        out["usage"] = {"baseline": base, "with_starters": scenarios[0]["model"] if scenarios else None, "scenarios": scenarios,
                        "intercept": um.u.get(pid), "beta": dict(zip(um.feature_names, um.beta.tolist()))}
    return out


# ------------------------------------------------------------------ simulation feature service
ZONE_CENTROID = {"ra": (0.0, 2.0, 2.0), "paint": (0.0, 9.0, 9.0), "mid_short": (8.0, 11.0, 13.6), "mid_long": (6.0, 17.0, 18.0), "corner3": (22.5, 2.0, 22.6), "atb3": (6.0, 24.0, 24.7)}


def sim_context(scope: Scope, off: list[int], defl: list[int], period: int = 1, clock_rem: float = 720.0, score_diff: int = 0) -> dict | None:
    """Predictive distributions for one simulation state. Coherent by construction: usage sums to 1 over the five, zone
    probabilities sum to 1 per player, make probabilities are per (player, zone)."""
    b = load(scope)
    if b is None:
        return None
    um, sm, mm, defidx = b["usage"], b["selection"], b["make"], b["defidx"]
    def_key = "-".join(str(x) for x in sorted(defl))
    use = um.context_probs(off, def_key, defidx, period, score_diff, clock_rem)
    rim = D.lineup_index(def_key, defidx, "rim")
    th = D.lineup_index(def_key, defidx, "three")
    diff = abs(score_diff)
    late = float(clock_rem < 30)
    ctx_sel = [rim, th, float(period >= 4), float(diff <= 5), float(diff >= 16), late]
    rates = {r["pid"]: r for r in db.q(f"""SELECT p.pid, sum(p.fga) fga, sum(p.fta) fta, sum(p.tov) tov, sum(p.ftm) ftm, sum(p.oreb) oreb, sum(p.on_sec) on_sec
                                           FROM player_game p JOIN games g USING (gid) WHERE {scope.game_where('g')[0]} AND p.pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1""",
                                      scope.game_where("g")[1] + [list(off)])}
    players = []
    for q, pu in zip(off, use):
        zp = sm.probs(q, ctx_sel)
        zones = {}
        for z, pz in zip(D.ZONES, zp):
            x, y, dist = ZONE_CENTROID[z]
            shot = {"pid": q, "zone": z, "dist": dist, "angle": float(np.degrees(np.arctan2(x, y))), "is3": z in ("corner3", "atb3"), "mech_class": "jump" if z not in ("ra",) else "layup",
                    "period": period, "clock_s": clock_rem, "score_diff": score_diff, "def_lineup": def_key, "made": False}
            pm = float(mm.predict([shot], defidx, "full")[0])
            fam = D.FAMILY[z]
            n, k = mm.nk.get((q, fam), (0, 0))
            kappa = mm.kappa.get(fam, 300.0)
            sd = float(np.sqrt(pm * (1 - pm) / (n + kappa + 1)))
            zones[z] = {"p_zone": float(pz), "p_make": pm, "p_make_sd": sd, "value": 3 if z in ("corner3", "atb3") else 2, "n_family": n}
        r = rates.get(q, {})
        ue = (r.get("fga") or 0) + 0.44 * (r.get("fta") or 0) + (r.get("tov") or 0)
        players.append({"pid": q, "p_use": pu, "zones": zones,
                        "p_tov_given_use": ((r.get("tov") or 0) / ue) if ue else None, "p_ft_trip_given_use": (0.44 * (r.get("fta") or 0) / ue) if ue else None,
                        "ft_pct": ((r.get("ftm") or 0) / r["fta"]) if r.get("fta") else None, "usage_events": ue})
    team_or = db.q(f"""SELECT sum(t.pbp_oreb) o, sum(t.pbp_fga - t.pbp_fgm) miss FROM team_game t JOIN games g USING (gid) WHERE {scope.game_where('g')[0]}""", scope.game_where("g")[1])[0]
    return {"scope": {"season": scope.season, "stype": scope.stype}, "model_version": b["meta"]["model_version"], "fitted_at": b["meta"]["fitted_at"],
            "state": {"off": off, "def": defl, "period": period, "clock_rem": clock_rem, "score_diff": score_diff},
            "def_indices": {"rim": rim, "three": th}, "players": players,
            "league": {"p_oreb_after_miss": (team_or["o"] / team_or["miss"]) if team_or.get("miss") else None},
            "notes": ["usage: softmax over the five; zone: softmax over 6 primary zones; make: per (player, zone) at the zone centroid",
                      "p_make_sd is the posterior sd of the player x family offset (parameter uncertainty), not game-to-game noise",
                      "no shot clock, defender distance or contestedness in the data"]}
