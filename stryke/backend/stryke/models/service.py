"""Fit / store / serve the Phase II model bundle per (season, competition).

fit(scope):
  1. load shots + possessions in scope (dates kept); load the previous competition's bundle as a PRIOR if present
     (regular -> previous regular season; preseason -> previous regular season)
  2. calibration.run(): chronological holdout, prior-strength grid, baselines; everything scored out of sample
  3. refit on all games in scope with the validated prior strengths; save JSON artifacts + calibration + lineage
Bundle: defense (personnel indices), baselines, fatigue (rebuilt on load), usage, selection, make, possession, meta.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time

import numpy as np

from .. import config
from ..metrics import registry
from ..metrics.scope import Scope
from ..reconstruct.shots import ZONE11, ZONE11_PRIMARY
from ..store import db
from . import calibration
from . import data as D
from .defense import DefenseModel
from .features import Fatigue, PlayerBaselines, game_state_features
from .make import MakeModel
from .possession import PossessionModel
from .selection import SelectionModel, ctx as sel_ctx
from .usage import UsageModel

_loaded: dict[str, dict] = {}
_lock = threading.Lock()
_job: dict = {"running": False, "phase": None, "key": None, "started_at": None, "error": None}


def key_of(scope: Scope) -> str:
    """Bundle key. A cutoff scope (as_of set) gets its own key so cutoff bundles are stored and resolved separately."""
    if scope.as_of is not None:
        return f"{scope.season}_{scope.stype}@{scope.as_of.date().isoformat()}"
    return f"{scope.season}_{scope.stype}"


def _ts(x) -> dt.datetime | None:
    if x in (None, "", "None"):
        return None
    if isinstance(x, dt.datetime):
        t = x
    else:
        try:
            t = dt.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
        except ValueError:
            return None
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def bundle_eligible(meta: dict, cutoff: dt.datetime | dt.date) -> bool:
    """Timestamp-precise knowledge check. A bundle may serve a prediction at `cutoff` when everything it learned from
    was eligible before that instant: its own knowledge cutoff (lineage.cutoff, for cutoff bundles) is <= cutoff AND
    its last eligible observation (max(final_at, tip) of the training games) is < cutoff; a full-season bundle is
    judged by the last observation alone.
    Without lineage the check falls back to the training date (train_through < cutoff date)."""
    if isinstance(cutoff, dt.date) and not isinstance(cutoff, dt.datetime):
        cut = dt.datetime.combine(cutoff, dt.time.min, tzinfo=dt.timezone.utc)
    else:
        cut = _ts(cutoff)
    lin = meta.get("lineage") or {}
    own = _ts(lin.get("cutoff"))
    mo = _ts(lin.get("max_eligible_observation"))
    if own is not None:
        # both bounds: the bundle's own knowledge cutoff and the last observation it actually saw must precede T
        # (a bundle fitted under an earlier tip-based rule can hold a game that ended after its own cutoff)
        return own <= cut and (mo is None or mo < cut)
    if mo is not None:
        return mo < cut
    tt = meta.get("train_through")
    return bool(tt) and tt < cut.date().isoformat()


def eligible_bundle(scope: Scope, cutoff) -> dict | None:
    """The newest registered bundle for the season/competition that is `bundle_eligible` at `cutoff` (date or
    datetime). Full-season bundles qualify only if their last eligible observation precedes the cutoff. None when no
    eligible bundle exists (callers may then train a reproducible cutoff bundle with fit(Scope(as_of=cutoff)))."""
    from ..learning import registry as model_registry
    cands = [b for b in model_registry.list_bundles() if b["season"] == scope.season and b["stype"] == scope.stype and b.get("train_through") and bundle_eligible(b, cutoff)]
    if not cands:
        return None
    best = max(cands, key=lambda b: (b["train_through"], b["fitted_at"]))
    return load(scope, bundle_id=best["bundle_id"])


def art_dir(scope: Scope):
    return config.MODELS / key_of(scope).replace("@", "_at_")


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def prior_scope(scope: Scope) -> Scope | None:
    y = int(scope.season[:4])
    prev = f"{y - 1}-{str(y)[-2:]}"
    if scope.stype in ("regular", "preseason", "playoffs", "cup", "playin"):
        return Scope(season=prev, stype="regular")
    return None


def _prior_from_bundle(b: dict | None) -> dict | None:
    if not b:
        return None
    mm: MakeModel = b["make"]
    sm: SelectionModel = b["selection"]
    um: UsageModel = b["usage"]
    return {"key": b["meta"]["key"], "usage_u": {str(k): v for k, v in um.u.items()},
            "make_offsets": {f"{p}|{f}": v for (p, f), v in mm.offsets.items()}, "make_nk": {f"{p}|{f}": list(v) for (p, f), v in mm.nk.items()},
            "sel_counts": {str(k): (v + sm.prior_counts.get(k, np.zeros(6))).tolist() for k, v in sm.counts.items()}}


def fit(scope: Scope, holdout_frac: float = 0.2, hp: dict | None = None, publish: bool = True) -> dict:
    """Fit a bundle. hp = per-model hyperparameters {usage:{}, selection:{}, make:{}, possession:{}}. The bundle is
    stored immutably under MODELS/bundles/<bundle_id>; with publish=True it is also published as the champion for the
    key when no champion exists yet (first fit), otherwise promotion is the learning supervisor's decision."""
    hp = hp or {}
    t0 = time.time()
    _job.update(running=True, phase="loading", key=key_of(scope), started_at=_now(), error=None)
    try:
        shots = D.shots(scope)
        poss = D.possessions(scope)
        if len(shots) < 500 or len(poss) < 500:
            raise ValueError(f"not enough data in scope ({len(shots)} shots, {len(poss)} possessions)")
        ps = prior_scope(scope)
        prior_bundle = load(ps) if ps else None
        if prior_bundle and scope.as_of is not None:
            # a prior must itself be eligible: its last training game before the cutoff
            lt = prior_bundle["meta"].get("train_through") or ""
            if lt >= scope.as_of.date().isoformat():
                prior_bundle = None
        prior = _prior_from_bundle(prior_bundle)
        cal = calibration.run(scope, shots, poss, holdout_frac, prior=prior, progress=lambda ph: _job.__setitem__("phase", ph), hp=hp)
        last_train = cal["split"]["last_train_date"]
        bps = cal["best_prior_strength"]
        _job["phase"] = "refit on all games"
        dm = DefenseModel().fit(scope).fit_online(scope)
        base = PlayerBaselines().fit(scope)
        fat = Fatigue(scope)
        mz = D.miss_zone_by_possession(scope)
        um, sm, mm, pm = UsageModel(), SelectionModel(), MakeModel(), PossessionModel()
        lv = cal["serve_levels"]
        info_u = um.fit(poss, base, dm, prior=prior, prior_strength=bps["usage"], context=(lv["usage"] == "context"), hp=hp.get("usage"))
        info_s = sm.fit(shots, base, dm, prior=prior, prior_strength=bps["selection"], context=(lv["selection"] == "context"), hp=hp.get("selection"))
        mm.league_fg = float(np.mean([1.0 if s["made"] else 0.0 for s in shots]))
        info_m = mm.fit(shots, dm, base, fat, prior=prior, prior_strength=bps["make"], hp=hp.get("make"))
        mm.serve_level = lv["make"]
        info_p = pm.fit(poss, mz, base, dm, made_value=D.made_value_by_possession(scope), hp=hp.get("possession"))
        pm.serve_context = lv["possession"] == "context"
        d = art_dir(scope)
        d.mkdir(parents=True, exist_ok=True)
        lineage = {"store_engine": db.ENGINE_VERSION, "games": db.q(f"SELECT count(*) AS n, min(date) AS first_date, max(date) AS last_date FROM games g WHERE {scope.game_where('g')[0]}", scope.game_where("g")[1])[0],
                   "prior_bundle": prior["key"] if prior else None, "prior_fitted_at": prior_bundle["meta"]["fitted_at"] if prior_bundle else None,
                   "cutoff": scope.as_of.isoformat() if scope.as_of else None, "knowledge_mode": scope.mode,
                   "max_eligible_observation": str(db.q(f"SELECT max(coalesce(final_at, tip)) AS t FROM games g WHERE {scope.game_where('g')[0]}", scope.game_where("g")[1])[0]["t"])}
        lineage["games"] = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in lineage["games"].items()}
        meta = {"key": key_of(scope), "season": scope.season, "stype": scope.stype, "fitted_at": _now(), "model_version": registry.MODEL_VERSION,
                "engine_version": db.ENGINE_VERSION, "n_shots": len(shots), "n_poss": len(poss),
                "train_through": lineage["games"]["last_date"], "calibration_train_through": last_train, "calibration_holdout_from": cal["split"]["first_holdout_date"],
                "lineage": lineage,
                "prior_strength": bps, "serve_levels": lv, "hp": hp, "info": {"usage": info_u, "selection": info_s, "make": info_m, "possession": info_p}, "cal": cal, "seconds": round(time.time() - t0, 1)}
        for name, obj in (("usage", um), ("selection", sm), ("make", mm), ("possession", pm), ("defense", dm), ("baselines", base)):
            dd = obj.to_dict()
            if name == "possession":
                dd["serve_context"] = pm.serve_context
            (d / f"{name}.json").write_text(json.dumps(dd))
        (d / "meta.json").write_text(json.dumps(meta, indent=1, default=str))
        from ..learning import registry as model_registry
        bid = model_registry.store_bundle(d, meta)
        meta["bundle_id"] = bid
        model_registry.record(key_of(scope), "trained", bundle_id=bid, seconds=meta["seconds"], cal={k: v for k, v in cal.items() if k in ("usage", "zone", "make", "possession", "serve_levels", "best_prior_strength")})
        if publish and model_registry.published_for(key_of(scope)) is None:
            model_registry.publish(key_of(scope), bid, reason="first bundle for this scope (no champion existed)", actor="fit")
        with _lock:
            _loaded.pop(key_of(scope), None)
            _loaded.pop(bid, None)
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
    except Exception:  # noqa: BLE001
        pass


def load(scope: Scope, bundle_id: str | None = None) -> dict | None:
    """The published champion bundle for the scope (or a pinned bundle_id); legacy MODELS/<key> as fallback."""
    from ..learning import registry as model_registry
    pub = model_registry.published_for(key_of(scope))
    k = bundle_id or pub or key_of(scope)
    with _lock:
        if k in _loaded:
            return _loaded[k]
    d = model_registry.bundle_dir(k) if (bundle_id or pub) else None
    if d is None:
        d = art_dir(scope)
    if not (d / "meta.json").exists() or not (d / "possession.json").exists():
        return None
    rd = lambda n: json.loads((d / f"{n}.json").read_text())  # noqa: E731
    bundle = {"meta": rd("meta"), "usage": UsageModel.from_dict(rd("usage")), "selection": SelectionModel.from_dict(rd("selection")), "make": MakeModel.from_dict(rd("make")),
              "possession": PossessionModel.from_dict(rd("possession")), "defense": DefenseModel.from_dict(rd("defense")), "baselines": PlayerBaselines.from_dict(rd("baselines")),
              "fatigue": Fatigue(scope)}
    bundle["possession"].serve_context = rd("possession").get("serve_context", True)
    # online layer (learning supervisor): refreshed baselines + defensive indices over the bundle's static versions
    if (d / "online.json").exists():
        try:
            on = json.loads((d / "online.json").read_text())
            bundle["defense_static"], bundle["baselines_static"] = bundle["defense"], bundle["baselines"]
            bundle["defense"] = DefenseModel.from_dict(on["defense"])
            bundle["baselines"] = PlayerBaselines.from_dict(on["baselines"])
            bundle["meta"]["online"] = {"at": on.get("at"), "games_through": on.get("games_through")}
        except (ValueError, KeyError):
            pass
    with _lock:
        _loaded[k] = bundle
    return bundle


def status() -> dict:
    fitted = []
    if config.MODELS.exists():
        for d in sorted(config.MODELS.iterdir()):
            mp = d / "meta.json"
            if mp.exists() and (d / "possession.json").exists():
                try:
                    m = json.loads(mp.read_text())
                    fitted.append({k: m[k] for k in m if k != "cal"} | {"cal": {kk: vv for kk, vv in m["cal"].items() if kk != "by_prior_strength"}, "cal_by_prior": m["cal"].get("by_prior_strength")})
                except ValueError:
                    pass
    return {"running": _job["running"], "status": dict(_job), "fitted": fitted, "model_version": registry.MODEL_VERSION}


# ------------------------------------------------------------------ player-facing
def player_conditional(scope: Scope, pid: int, filters: dict | None = None) -> dict | None:
    b = load(scope)
    if b is None:
        return None
    from ..metrics import shotprofile
    sw, sp = shotprofile._shot_where(scope, pid, filters=filters)
    rows = db.q(f"""SELECT s.gid, g.date, s.pid, s.zone, s.zone11, s.dist, s.angle, s.is3, s.made, s.pts, s.mech_class, s.period, s.clock_s, s.elapsed_s, s.score_diff,
                           s.off_lineup, s.def_lineup FROM shots s JOIN games g USING (gid) WHERE {sw}""", sp)
    dm, base, fat, mm, sm, um = b["defense"], b["baselines"], b["fatigue"], b["make"], b["selection"], b["usage"]
    out: dict = {"model_version": b["meta"]["model_version"], "fitted_at": b["meta"]["fitted_at"], "train_through": b["meta"]["train_through"], "zones": {}, "usage": None,
                 "lineage": b["meta"].get("lineage")}
    if rows:
        p_full, sd_full = mm.predict(rows, dm, base, fat, "full", with_sd=True)
        p_player = mm.predict(rows, dm, base, fat, "player")
        p_league = mm.predict(rows, dm, base, fat, "league")
        diff = mm.difficulty(rows)
        z11 = np.array([r["zone11"] for r in rows])
        made = np.array([1.0 if r["made"] else 0.0 for r in rows])
        for z in ZONE11:
            m = z11 == z
            if m.sum() == 0:
                continue
            val = 3 if ZONE11_PRIMARY[z] in ("corner3", "atb3") else 2
            fam = D.FAMILY[ZONE11_PRIMARY[z]]
            xfg = float(p_full[m].mean())
            ability = float(p_player[m].mean())
            pred = mm.predictive(pid, fam, max(10, int(m.sum())), p_ctx=xfg)
            out["zones"][z] = {"n": int(m.sum()), "xfg": xfg, "xfg_sd": float(np.sqrt((sd_full[m] ** 2).mean())), "xfg_nocontext": ability, "surface": float(p_league[m].mean()),
                               "obs": float(made[m].mean()), "resid": float(made[m].mean() - xfg), "xppa": xfg * val, "difficulty": float(diff[m].mean()),
                               "context_effect": float(xfg - ability), "ability_effect": float(ability - p_league[m].mean()),
                               "offset": mm.offsets.get((pid, fam)), "offset_sd": mm.offset_sd.get((pid, fam)), "eff_n": mm.nk.get((pid, fam), (0, 0))[0],
                               "predictive": pred}
        out["decomposition"] = mm.decompose(rows, dm, base, fat)
        sel = np.array([sm.probs(pid, sel_ctx(pid, [int(q) for q in (r["off_lineup"] or "").split("-") if q], r["def_lineup"], r["period"] or 1, float(r["clock_s"] or 0), r["score_diff"] or 0, base, dm)) for r in rows]).mean(0)
        for z in ZONE11:
            if z in out["zones"]:
                out["zones"][z]["sel_share_primary"] = float(sel[D.ZIDX[ZONE11_PRIMARY[z]]])
        out["selection_primary"] = {z: float(sel[i]) for z, i in D.ZIDX.items()}
        out["selection_unconditional"] = {z: float(v) for z, v in zip(D.ZONES, sm.probs(pid))}
        out["selection_sd"] = {z: float(v) for z, v in zip(D.ZONES, sm.share_sd(pid))}
    if pid in um.u:
        team_row = db.q("SELECT arg_max(team, date) AS team FROM (SELECT p.team, g.date FROM player_game p JOIN games g USING (gid) WHERE p.pid = ?)", [pid])
        team = team_row[0]["team"] if team_row else None
        gw, gp = scope.game_where("g")
        top = db.q(f"""SELECT off_lineup, count(*) n, sum(CASE WHEN end_pid = ? THEN 1 ELSE 0 END) k FROM possessions p JOIN games g USING (gid)
                       WHERE {gw} AND p.off = ? AND list_contains(string_split(off_lineup, '-'), ?) GROUP BY 1 ORDER BY n DESC LIMIT 6""", [pid] + gp + [team, str(pid)])
        allp = sorted({int(q) for r in top for q in r["off_lineup"].split("-")})
        names = {r["pid"]: r["name_i"] for r in db.q("SELECT pid, any_value(name_i) AS name_i FROM player_game WHERE pid IN (SELECT UNNEST(?::BIGINT[])) GROUP BY 1", [allp])} if allp else {}
        scenarios = []
        for r in top:
            five = [int(q) for q in r["off_lineup"].split("-")]
            if len(five) != 5:
                continue
            pr, sd, ci = um.context_probs(five, "", base, dm, with_sd=True)
            i = five.index(pid)
            scenarios.append({"label": "with " + ", ".join(names.get(q, str(q)) for q in five if q != pid), "model": pr[i], "sd": sd[i], "ci95": ci[i], "observed": r["k"] / r["n"], "n": r["n"]})
        out["usage"] = {"baseline": base.get(pid)["usg"], "intercept": um.u.get(pid), "intercept_sd": um.u_sd.get(pid), "eff_n": um.n_on.get(pid, 0),
                        "with_starters": scenarios[0]["model"] if scenarios else None, "scenarios": scenarios, "beta": dict(zip(um.feature_names, um.beta.tolist())),
                        "beta_sd": dict(zip(um.feature_names, um.beta_sd.tolist()))}
    return out


# ------------------------------------------------------------------ state inference (used by sim_context and the Machine interface)
ZONE_CENTROID = {"ra": (0.0, 2.0, 2.0), "paint": (0.0, 9.0, 9.0), "mid_short": (8.0, 11.0, 13.6), "mid_long": (6.0, 17.0, 18.0), "corner3": (22.5, 2.0, 22.6), "atb3": (6.0, 24.0, 24.7)}
ZONE_MECH = {"ra": "layup", "paint": "floater", "mid_short": "pullup", "mid_long": "pullup", "corner3": "jump", "atb3": "jump"}


def infer_state(b: dict, off: list[int], defl: list[int], period: int = 1, clock_rem: float = 720.0, score_diff: int = 0, gid: str | None = None, date: str | None = None) -> dict:
    um, sm, mm, pm, dm, base, fat = b["usage"], b["selection"], b["make"], b["possession"], b["defense"], b["baselines"], b["fatigue"]
    def_key = "-".join(str(x) for x in sorted(defl))
    use, use_sd, use_ci = um.context_probs(off, def_key, base, dm, period, score_diff, clock_rem, with_sd=True)
    outcome = pm.outcome_probs(off, def_key, period, clock_rem, score_diff, base, dm) if getattr(pm, "serve_context", True) else pm.league_outcome_probs()
    pbo = pm.pts_by_outcome or {}
    e_made2, e_made3 = pbo.get("made_2", {}).get("mean", 2.1), pbo.get("made_3", {}).get("mean", 3.1)
    e_missed, e_ft, e_tov = pbo.get("missed", {}).get("mean", 0.0), pbo.get("ft_trip", {}).get("mean", 1.6), pbo.get("turnover", {}).get("mean", 0.0)
    L = dm.lineup(def_key)
    players = []
    xpts_action = 0.0
    p_miss_total = 0.0
    oreb_weighted = 0.0
    for q, pu, psd, pci in zip(off, use, use_sd, use_ci):
        zp = sm.probs(q, sel_ctx(q, off, def_key, period, clock_rem, score_diff, base, dm))
        zsd = sm.share_sd(q)
        zones = {}
        bq = base.get(q)
        p_tov = bq["tov_per_ue"]
        p_ft = bq["ft_per_ue"]
        exp_pts_fga = 0.0
        for z, pz, zs in zip(D.ZONES, zp, zsd):
            x, y, dist = ZONE_CENTROID[z]
            dq = sm.dist_q.get((q, z))
            if dq:
                dist = dq[2]
            shot = {"gid": gid or "", "date": date or "", "pid": q, "zone": z, "dist": dist, "angle": float(np.degrees(np.arctan2(x, y))), "is3": z in ("corner3", "atb3"),
                    "mech_class": ZONE_MECH[z], "period": period, "clock_s": clock_rem, "elapsed_s": 0.0, "score_diff": score_diff, "def_lineup": def_key, "off_lineup": "-".join(str(v) for v in sorted(off)), "made": False}
            pmk, psdk = mm.predict([shot], dm, base, fat, "serve", with_sd=True)
            val = 3 if shot["is3"] else 2
            po = pm.p_oreb(off, def_key, z, base, dm)
            e_made = e_made3 if val == 3 else e_made2
            # terminal-attempt make probability: a miss rebounded by the offence is retried (renewal), so the attempt that
            # ENDS the possession is made with p / (1 - (1 - p) c); E[pts | outcome] are empirical per terminal class
            p_term = float(pmk[0] / max(1e-6, 1 - (1 - pmk[0]) * po))
            zones[z] = {"p_zone": float(pz), "p_zone_sd": float(zs), "p_make": float(pmk[0]), "p_make_sd": float(psdk[0]), "value": val, "xppa": float(pmk[0] * val),
                        "p_make_terminal": p_term, "xppa_terminal": float(p_term * e_made + (1 - p_term) * e_missed), "p_oreb_if_miss": po, "dist_q": dq, "eff_n_family": mm.nk.get((q, D.FAMILY[z]), (0, 0))[0]}
            exp_pts_fga += pz * (p_term * e_made + (1 - p_term) * e_missed)
            p_miss_total += pu * outcome["fga"] * pz * (1 - pmk[0])
            oreb_weighted += pu * outcome["fga"] * pz * (1 - pmk[0]) * po
        ftp = bq.get("ft_pct") if "ft_pct" in bq else None
        players.append({"pid": q, "p_use": pu, "p_use_sd": psd, "p_use_ci95": pci, "baseline_usg": bq["usg"], "eff_n_usage": um.n_on.get(q, 0), "zones": zones,
                        "p_tov_given_use": p_tov, "p_ft_trip_given_use": p_ft, "exp_pts_per_fga": exp_pts_fga})
    # xPPP = sum over TERMINAL outcomes of P(outcome) x E[points of the whole possession | outcome]; the per-outcome
    # expectations are empirical from training (and-ones, 3-shot trips, continuations and technicals included), the
    # made/missed split of a terminal FGA comes from the usage -> selection -> make composition.
    first = outcome["fga"] * sum(p["p_use"] * p["exp_pts_per_fga"] for p in players) + outcome["ft_trip"] * e_ft + outcome["turnover"] * e_tov
    c = oreb_weighted  # P(an attempt is missed and rebounded by the offence): reported, already inside E[pts | outcome]
    xppp = first
    dur = pm.duration
    return {"state": {"off": off, "def": defl, "period": period, "clock_rem": clock_rem, "score_diff": score_diff},
            "def_indices": {k: L[k] for k in L if isinstance(L[k], float)}, "outcome": outcome, "players": players,
            "xppp": float(xppp), "xpts_first_action": float(first), "p_oreb_continuation": float(c), "pts_by_outcome": pbo,
            "serve_levels": b["meta"].get("serve_levels"),
            "duration": {k: v for k, v in dur.items()}, "model_version": b["meta"]["model_version"], "train_through": b["meta"]["train_through"]}


def sim_context(scope: Scope, off: list[int], defl: list[int], period: int = 1, clock_rem: float = 720.0, score_diff: int = 0) -> dict | None:
    b = load(scope)
    if b is None:
        return None
    out = infer_state(b, off, defl, period, clock_rem, score_diff)
    out["scope"] = {"season": scope.season, "stype": scope.stype}
    out["fitted_at"] = b["meta"]["fitted_at"]
    out["notes"] = ["usage: softmax over the five (sd = epistemic, from intercept posterior)", "zone: Dirichlet-shrunk shares + context slopes; sums to 1 per player",
                    "make: league surface + player offset + defensive personnel / lineup / fatigue / state; sd = parameter uncertainty only",
                    "outcome: P(fga / ft_trip / turnover) from offensive composition, defensive personnel and state", "xppp: closed-form composition incl. OREB continuation",
                    "no shot clock, defender distance, assignments or contestedness in public data"]
    return out
