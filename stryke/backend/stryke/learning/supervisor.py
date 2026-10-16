"""Autonomous learning supervisor: the 12-step lifecycle, persisted so it survives restarts.

State file STATE/learning/supervisor.json: {enabled, window_hour_local, last_run, next_run, runs:[...], monitor:{key:[...]},
pending:{...}}. Jobs log: STATE/learning/jobs.jsonl.

run_cycle(scope):
  1  data arrival      new final games from the schedule not yet in the store -> ingest (incremental)
  2  verification      reconstruction checks of the new games (minutes, points, 5v5); failures are flagged, not trained on
  3  feature update    cheap online components (baselines, defensive indices) refreshed for the champion ("online" layer)
  4  drift             data drift (player usage / zone mix, team defence) and predictive drift (champion on new games)
  5  decision          retrain when: no champion; >= RETRAIN_GAMES new games since champion cutoff; predictive drift; weekly
  6  challenger        service.fit (chronological holdout inside) with optional hp search
  7  backtest          forward shadow test: champion vs challenger on games after the champion's training cutoff
  8  calibration       ECE / coverage from the challenger's holdout, serve levels
  9  promotion         criteria in decide_promotion(): never promote on "newer"; need non-worse forward log loss with a
                       game-clustered bootstrap, calibration within bounds, integrity checks
 10  deployment        registry.publish (atomic pointer); Machine callers holding a bundle_id keep it
 11  monitoring        per-game champion scoring appended to monitor rows
 12  rollback          when the rolling monitor says the champion is worse than its baselines -> previous bundle
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback

import numpy as np

from .. import calendar as cal
from .. import config
from ..ingest import backfill
from ..metrics.scope import Scope
from ..models import audit as audit_mod
from ..models import data as D
from ..models import service
from ..models.defense import DefenseModel
from ..models.features import PlayerBaselines
from ..store import db
from . import drift as drift_mod
from . import optimize, registry, rotation

STATE_FILE = config.STATE / "learning" / "supervisor.json"
JOBS_FILE = config.STATE / "learning" / "jobs.jsonl"
RETRAIN_GAMES = 10
MIN_FORWARD_GAMES = 20
PROMOTE_MAX_CI_UPPER = 0.0005      # challenger − champion forward log loss: 95% CI upper bound must be below this
PROMOTE_MAX_ECE = 0.03
_lock = threading.RLock()
_thread: threading.Thread | None = None
_stop = threading.Event()
_current: dict = {"running": False, "phase": None, "key": None, "started_at": None}


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return {"enabled": True, "window_hour_local": 4, "last_run": None, "next_run": None, "runs": [], "monitor": {}, "pending": {}}


def save_state(st: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str))
    tmp.replace(STATE_FILE)


def log_job(ev: dict) -> None:
    JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
    with JOBS_FILE.open("a") as f:
        f.write(json.dumps({"at": _now(), **ev}, default=str) + "\n")


def jobs(limit: int = 200) -> list[dict]:
    if not JOBS_FILE.exists():
        return []
    out = []
    for line in JOBS_FILE.read_text().splitlines()[-2000:]:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out[-limit:]


# ------------------------------------------------------------------ steps
def step_data_arrival(scope: Scope) -> dict:
    before = set(db.stored_gids())
    job = backfill.Job(seasons=[scope.season], batch=40)
    st = job.run()
    after = set(db.stored_gids())
    new = sorted(after - before)
    return {"new_games": new, "ingest": {k: st[k] for k in ("done", "failed", "fetched")}}


def step_verify(gids: list[str]) -> dict:
    if not gids:
        return {"ok": [], "flagged": []}
    rows = db.q("SELECT gid, max_min_diff, max_pts_diff, segments_not_5v5, inferred_gaps FROM games WHERE gid IN (SELECT UNNEST(?::VARCHAR[]))", [gids])
    ok, flagged = [], []
    for r in rows:
        bad = (r["max_min_diff"] or 0) > 1.0 or (r["max_pts_diff"] or 0) > 0 or (r["segments_not_5v5"] or 0) > 2
        (flagged if bad else ok).append({"gid": r["gid"], **{k: r[k] for k in ("max_min_diff", "max_pts_diff", "segments_not_5v5", "inferred_gaps")}})
    return {"ok": ok, "flagged": flagged}


def step_feature_update(scope: Scope) -> dict:
    """Online layer: refresh baselines + defensive indices on the published bundle (cheap, seconds). Stored next to
    the bundle as online_<date>.json and loaded over the bundle's static versions by service.load."""
    b = service.load(scope)
    if b is None:
        return {"updated": False, "reason": "no bundle"}
    dm = DefenseModel().fit(scope)
    base = PlayerBaselines().fit(scope)
    bid = b["meta"].get("bundle_id")
    d = registry.bundle_dir(bid) if bid else None
    if d is None:
        return {"updated": False, "reason": "legacy bundle"}
    online = {"at": _now(), "defense": dm.to_dict(), "baselines": base.to_dict(), "games_through": str(db.q(f"SELECT max(date) d FROM games g WHERE {scope.game_where('g')[0]}", scope.game_where("g")[1])[0]["d"])}
    p = d / "online.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(online))
    tmp.replace(p)
    with service._lock:
        service._loaded.pop(bid, None)
        service._loaded.pop(service.key_of(scope), None)
    return {"updated": True, "bundle_id": bid, "games_through": online["games_through"]}


def step_monitor(scope: Scope, gids: list[str]) -> list[dict]:
    """Score the champion on new games: per-game log loss of make / usage / zone vs baselines (true forward scoring)."""
    b = service.load(scope)
    if b is None or not gids:
        return []
    from ..models.selection import _shot_ctx
    rows = []
    shots_all = [s for s in D.shots(scope) if s["gid"] in set(gids)]
    poss_all = [p for p in D.possessions(scope) if p["gid"] in set(gids)]
    for gid in gids:
        ss = [s for s in shots_all if s["gid"] == gid]
        pp = [p for p in poss_all if p["gid"] == gid]
        row = {"gid": gid, "date": str(ss[0]["date"]) if ss else None, "bundle_id": b["meta"].get("bundle_id")}
        if ss:
            y = np.array([1.0 if s["made"] else 0.0 for s in ss])
            pf = b["make"].predict(ss, b["defense"], b["baselines"], b["fatigue"], "serve")
            pl = np.full(len(ss), b["make"].league_fg)
            row["make_ll_model"] = float(-(y * np.log(np.clip(pf, 1e-9, 1)) + (1 - y) * np.log(np.clip(1 - pf, 1e-9, 1))).mean())
            row["make_ll_league"] = float(-(y * np.log(pl) + (1 - y) * np.log(1 - pl)).mean())
            zs = np.array([D.ZIDX[s["zone"]] for s in ss])
            P = np.array([b["selection"].probs(s["pid"], _shot_ctx(s, b["baselines"], b["defense"])) for s in ss])
            row["zone_ll_model"] = float(-np.log(np.clip(P[np.arange(len(zs)), zs], 1e-9, 1)).mean())
            row["zone_ll_league"] = float(-np.log(np.clip(b["selection"].league[zs], 1e-9, 1)).mean())
        if pp:
            X, pids5, yy = b["usage"]._build(pp, b["baselines"], b["defense"])
            if len(yy):
                P = b["usage"].predict_rows(pids5, X)
                bb = np.array([[b["baselines"].get(int(q))["usg"] for q in r_] for r_ in pids5])
                Pb = bb / bb.sum(1, keepdims=True)
                row["usage_ll_model"] = float(-np.log(np.clip(P[np.arange(len(yy)), yy], 1e-9, 1)).mean())
                row["usage_ll_player"] = float(-np.log(np.clip(Pb[np.arange(len(yy)), yy], 1e-9, 1)).mean())
        rows.append(row)
    st = state()
    st.setdefault("monitor", {}).setdefault(service.key_of(scope), [])
    st["monitor"][service.key_of(scope)] = (st["monitor"][service.key_of(scope)] + rows)[-400:]
    save_state(st)
    return rows


def forward_compare(scope: Scope, champion: dict, challenger: dict, since: str) -> dict:
    """Both bundles scored on games strictly after `since` (the champion's training cutoff): game-clustered bootstrap on
    the per-observation log-loss difference (challenger − champion) for make, usage and zone."""
    from ..models.selection import _shot_ctx
    shots = [s for s in D.shots(scope) if str(s["date"]) > since]
    poss = [p for p in D.possessions(scope) if str(p["date"]) > since]
    out = {"since": since, "games": len({s["gid"] for s in shots})}
    if not shots:
        return out
    y = np.array([1.0 if s["made"] else 0.0 for s in shots])
    g = np.array([s["gid"] for s in shots])
    def ll_make(b):
        p = b["make"].predict(shots, b["defense"], b["baselines"], b["fatigue"], "serve")
        return -(y * np.log(np.clip(p, 1e-9, 1)) + (1 - y) * np.log(np.clip(1 - p, 1e-9, 1)))
    out["make"] = audit_mod.boot_diff(ll_make(challenger), ll_make(champion), g, nboot=400)
    zs = np.array([D.ZIDX[s["zone"]] for s in shots])
    def ll_zone(b):
        P = np.array([b["selection"].probs(s["pid"], _shot_ctx(s, b["baselines"], b["defense"])) for s in shots])
        return -np.log(np.clip(P[np.arange(len(zs)), zs], 1e-9, 1))
    out["zone"] = audit_mod.boot_diff(ll_zone(challenger), ll_zone(champion), g, nboot=400)
    if poss:
        def ll_use(b):
            X, pids5, yy = b["usage"]._build(poss, b["baselines"], b["defense"])
            P = b["usage"].predict_rows(pids5, X)
            return -np.log(np.clip(P[np.arange(len(yy)), yy], 1e-9, 1)), np.array([p["gid"] for p in poss if len([q for q in (p["off_lineup"] or "").split("-") if q]) == 5 and p["end_pid"] in [int(q) for q in p["off_lineup"].split("-")]])
        a, ga = ll_use(challenger)
        c, _ = ll_use(champion)
        out["usage"] = audit_mod.boot_diff(a, c, ga, nboot=400)
    return out


def decide_promotion(forward: dict | None, challenger_meta: dict, champion_meta: dict | None) -> tuple[bool, str]:
    """Promotion rules (never 'because it is newer'):
      - no champion: promote (first bundle) if its holdout calibration is sane
      - forward games < MIN_FORWARD_GAMES: inconclusive -> keep champion, collect data
      - otherwise promote only if, for make AND usage AND zone, the forward log-loss difference (challenger − champion)
        has mean <= 0 and 95% CI upper bound < PROMOTE_MAX_CI_UPPER, and the challenger's holdout ECE (make) <= PROMOTE_MAX_ECE
    """
    cal = challenger_meta.get("cal", {})
    mk = cal.get("make", {})
    ece_ok = True
    rel = mk.get("reliability")
    if rel:
        ece = sum(r["n"] * abs(r["pred"] - r["obs"]) for r in rel) / max(1, sum(r["n"] for r in rel))
        ece_ok = ece <= PROMOTE_MAX_ECE
    if champion_meta is None:
        return (ece_ok, "first champion for this scope" if ece_ok else f"rejected: holdout ECE above {PROMOTE_MAX_ECE}")
    if not forward or forward.get("games", 0) < MIN_FORWARD_GAMES:
        return (False, f"inconclusive: only {forward.get('games', 0) if forward else 0} forward games (< {MIN_FORWARD_GAMES}); champion kept")
    reasons = []
    ok = ece_ok
    for k in ("make", "usage", "zone"):
        d = forward.get(k)
        if not d:
            continue
        good = d["mean_diff"] <= 0 and d["ci95"][1] < PROMOTE_MAX_CI_UPPER
        reasons.append(f"{k}: Δ={d['mean_diff']:+.5f} CI[{d['ci95'][0]:+.5f},{d['ci95'][1]:+.5f}] {'ok' if good else 'fail'}")
        ok = ok and good
    if not ece_ok:
        reasons.append(f"ECE > {PROMOTE_MAX_ECE}")
    return (ok, ("promoted: " if ok else "rejected: ") + "; ".join(reasons))


def run_cycle(scope: Scope, force_retrain: bool = False, hp_search: bool = False, reason: str = "scheduled") -> dict:
    """One full lifecycle pass for a scope. Returns the run record (also persisted)."""
    key = service.key_of(scope)
    rec = {"key": key, "started_at": _now(), "reason": reason, "steps": {}}
    _current.update(running=True, phase="data arrival", key=key, started_at=rec["started_at"])
    try:
        arr = step_data_arrival(scope)
        rec["steps"]["data_arrival"] = {"new_games": len(arr["new_games"]), "ingest": arr["ingest"]}
        _current["phase"] = "verification"
        ver = step_verify(arr["new_games"])
        rec["steps"]["verification"] = {"ok": len(ver["ok"]), "flagged": ver["flagged"]}
        new_ok = [x["gid"] for x in ver["ok"]]
        champion = service.load(scope)
        champ_meta = champion["meta"] if champion else None
        if champion and new_ok:
            _current["phase"] = "monitoring"
            rec["steps"]["monitor"] = step_monitor(scope, new_ok)
            _current["phase"] = "rotation evaluation"
            rec["steps"]["rotation"] = [rotation.evaluate_game(scope, g) for g in new_ok[:30]]
        _current["phase"] = "feature update"
        rec["steps"]["feature_update"] = step_feature_update(scope) if champion else {"updated": False, "reason": "no champion"}
        _current["phase"] = "drift"
        st = state()
        if champion:
            since = champ_meta.get("train_through") or "1900-01-01"
            rec["steps"]["drift"] = {"players": {k: v for k, v in drift_mod.player_drift(scope, champion, since).items() if k != "players"},
                                     "defense": {k: v for k, v in drift_mod.team_defense_drift(scope, champion, since).items() if k != "teams"},
                                     "predictive": drift_mod.predictive_drift(st.get("monitor", {}).get(key, []))}
        # decision
        games_since = 0
        if champ_meta:
            games_since = db.q(f"SELECT count(*) n FROM games g WHERE {scope.game_where('g')[0]} AND g.date > ?", scope.game_where("g")[1] + [dt.date.fromisoformat(champ_meta["train_through"])])[0]["n"]
        last_train = (st.get("last_train") or {}).get(key)
        stale = (not last_train) or (dt.datetime.fromisoformat(last_train) < dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=7))
        pdrift = rec["steps"].get("drift", {}).get("predictive", {}).get("degraded", False) if champion else False
        retrain = force_retrain or champion is None or games_since >= RETRAIN_GAMES or pdrift or stale
        rec["steps"]["decision"] = {"retrain": retrain, "games_since_cutoff": games_since, "predictive_drift": pdrift, "stale_weekly": stale, "forced": force_retrain}
        if retrain:
            n_games = db.q(f"SELECT count(*) n FROM games g WHERE {scope.game_where('g')[0]}", scope.game_where("g")[1])[0]["n"]
            if n_games < 12:
                rec["steps"]["challenger"] = {"skipped": f"only {n_games} games in scope"}
            else:
                hp = None
                if hp_search:
                    _current["phase"] = "hyperparameter search"
                    ps = service.prior_scope(scope)
                    prior = service._prior_from_bundle(service.load(ps)) if ps else None
                    srch = optimize.search(scope, budget_per_model=4, prior=prior, prior_strength=(champ_meta or {}).get("prior_strength"), progress=lambda ph: _current.__setitem__("phase", ph))
                    hp = {m: v["best_hp"] for m, v in srch["models"].items() if isinstance(v, dict) and v.get("best_hp") is not None and v.get("improvement", 0) > 0}
                    rec["steps"]["hp_search"] = {m: {k: v[k] for k in ("default_score", "best_score", "best_hp", "improvement")} for m, v in srch["models"].items() if isinstance(v, dict) and "best_hp" in v}
                _current["phase"] = "challenger training"
                meta = service.fit(scope, hp=hp or {}, publish=False)
                bid = meta["bundle_id"]
                rec["steps"]["challenger"] = {"bundle_id": bid, "seconds": meta["seconds"], "serve_levels": meta["serve_levels"], "prior_strength": meta["prior_strength"]}
                challenger = service.load(scope, bundle_id=bid)
                _current["phase"] = "forward backtest"
                fwd = forward_compare(scope, champion, challenger, champ_meta["train_through"]) if champion else None
                rec["steps"]["forward"] = fwd
                # a legacy (unregistered) bundle is not a champion for promotion purposes: the first registered bundle takes over
                ok, why = decide_promotion(fwd, meta, champ_meta if registry.published_for(key) else None)
                rec["steps"]["promotion"] = {"promoted": ok, "reason": why}
                if ok:
                    registry.publish(key, bid, reason=why, evaluation={"forward": fwd, "holdout": {k: meta["cal"].get(k) for k in ("make", "usage", "zone", "possession", "serve_levels")}})
                    with service._lock:
                        service._loaded.pop(key, None)
                else:
                    registry.reject(key, bid, reason=why, evaluation={"forward": fwd})
                st = state()
                st.setdefault("last_train", {})[key] = _now()
                save_state(st)
        # rollback check
        st = state()
        pd = drift_mod.predictive_drift(st.get("monitor", {}).get(key, []))
        if champion and pd.get("degraded") and pd.get("n", 0) >= 20 and registry.registry().get(key, {}).get("previous"):
            ev = registry.rollback(key, reason=f"rolling predictive degradation over {pd['n']} games: {json.dumps({k: pd[k] for k in ('make', 'usage', 'zone')})}")
            rec["steps"]["rollback"] = ev
            with service._lock:
                service._loaded.pop(key, None)
        rec["finished_at"] = _now()
        rec["ok"] = True
    except Exception as e:  # noqa: BLE001
        rec["ok"] = False
        rec["error"] = f"{type(e).__name__}: {e}"
        rec["trace"] = traceback.format_exc()[-2000:]
    finally:
        _current.update(running=False, phase=None)
    st = state()
    st["last_run"] = rec["finished_at"] if rec.get("ok") else _now()
    st["runs"] = (st.get("runs", []) + [{k: v for k, v in rec.items() if k not in ("trace",)}])[-60:]
    save_state(st)
    log_job({"job": "cycle", **{k: v for k, v in rec.items() if k != "steps"}, "promoted": rec.get("steps", {}).get("promotion", {}).get("promoted"), "new_games": rec.get("steps", {}).get("data_arrival", {}).get("new_games")})
    return rec


# ------------------------------------------------------------------ scheduler thread
def _scope_now() -> Scope:
    w = cal.season_windows([{**r, "date": r["date"].isoformat()} for r in db.q("SELECT gid, season, stype, date FROM games WHERE final")])
    season, stype = cal.current_default(w)
    return Scope(season=season, stype=stype)


def next_window(st: dict) -> dt.datetime:
    local = dt.datetime.now(cal.ET)
    hour = int(st.get("window_hour_local", 4))
    nxt = local.replace(hour=hour, minute=0, second=0, microsecond=0)
    if nxt <= local:
        nxt += dt.timedelta(days=1)
    return nxt


def _loop():
    while not _stop.is_set():
        st = state()
        if st.get("enabled", True):
            nxt = next_window(st)
            st["next_run"] = nxt.isoformat()
            save_state(st)
            pending = st.get("pending", {}).get("run")
            if pending or dt.datetime.now(cal.ET) >= nxt - dt.timedelta(minutes=1):
                st = state()
                st["pending"] = {}
                save_state(st)
                try:
                    sc = Scope(season=pending["season"], stype=pending["stype"]) if pending and pending.get("season") and pending.get("stype") else _scope_now()
                    with _lock:
                        run_cycle(sc, force_retrain=bool(pending and pending.get("force")), hp_search=bool(pending and pending.get("hp_search")), reason=(pending or {}).get("reason", "scheduled window"))
                except Exception as e:  # noqa: BLE001
                    log_job({"job": "cycle", "ok": False, "error": str(e)})
        for _ in range(30):
            if _stop.is_set():
                return
            time.sleep(2)


def start() -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="stryke-learning", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()


def request_run(reason: str = "manual", force: bool = False, hp_search: bool = False, season: str | None = None, stype: str | None = None) -> dict:
    st = state()
    st["pending"] = {"run": {"reason": reason, "force": force, "hp_search": hp_search, "at": _now(), "season": season, "stype": stype}}
    save_state(st)
    return st["pending"]


def set_enabled(flag: bool) -> dict:
    st = state()
    st["enabled"] = bool(flag)
    save_state(st)
    log_job({"job": "control", "enabled": flag})
    return st


def status() -> dict:
    st = state()
    import resource
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return {"enabled": st.get("enabled", True), "window_hour_local": st.get("window_hour_local", 4), "last_run": st.get("last_run"), "next_run": st.get("next_run"),
            "current": dict(_current), "pending": st.get("pending", {}), "runs": st.get("runs", [])[-15:], "thread_alive": bool(_thread and _thread.is_alive()),
            "resources": {"cpu_user_s": ru.ru_utime, "cpu_sys_s": ru.ru_stime, "max_rss_mb": round(ru.ru_maxrss / (1024 * 1024), 1)},
            "monitor_keys": {k: len(v) for k, v in st.get("monitor", {}).items()}, "criteria": {"retrain_games": RETRAIN_GAMES, "min_forward_games": MIN_FORWARD_GAMES,
                                                                                                 "promote_max_ci_upper": PROMOTE_MAX_CI_UPPER, "promote_max_ece": PROMOTE_MAX_ECE}}
