"""Availability, injury-report, knowledge-snapshot, rotation-forecast and Q2-context routes (/api/availability/*,
/api/rotation/*, /api/machine/v2/q2context). Mounted by api/app.py with one include line."""
from __future__ import annotations

import datetime as dt
import threading

from fastapi import APIRouter, HTTPException

from ..availability import injury_reports as IR
from ..availability import snapshot as SN
from ..availability import store as AS
from ..metrics.scope import parse_as_of
from ..rotation import backtest as RB
from ..rotation import context as CX
from ..rotation import labels as LB
from ..rotation import parity as RP
from ..rotation import training as RT

router = APIRouter()
_jobs: dict = {"injury_backfill": None, "rotation_train": {"running": False, "phase": None, "error": None, "result": None}, "rotation_backtest": {"running": False, "phase": None, "error": None, "result": None},
               "availability_calibration": {"running": False, "phase": None, "error": None, "result": None}}


# ------------------------------------------------------------------ availability / injury reports
@router.get("/api/availability/status")
def availability_status():
    j = _jobs["injury_backfill"]
    return {"store": AS.metrics(), "injury_backfill": j.status if j else None, "coverage": IR.coverage()}


@router.post("/api/availability/injury-reports/backfill")
def injury_backfill(seasons: str, slots_per_day: int | None = None):
    j = _jobs["injury_backfill"]
    if j and j.status["running"]:
        return {"started": False, "status": j.status}
    j = IR.BackfillJob([s.strip() for s in seasons.split(",") if s.strip()], slots_per_day).run()
    _jobs["injury_backfill"] = j
    return {"started": True, "status": j.status}


@router.post("/api/availability/injury-reports/day")
def injury_day(date: str):
    res = IR.ingest_day(dt.date.fromisoformat(date))
    IR.rebuild_history()
    return res


@router.post("/api/availability/injury-reports/stop")
def injury_stop():
    j = _jobs["injury_backfill"]
    if j:
        j.stop()
    return {"stopping": bool(j)}


@router.get("/api/availability/game/{gid}/history")
def game_history(gid: str, pid: int | None = None):
    return {"gid": gid, "rows": IR.history(gid, pid)}


@router.get("/api/availability/game/{gid}/status")
def game_status(gid: str, cutoff: str | None = None):
    g = SN.game_meta(gid)
    if not g:
        raise HTTPException(404)
    cut = parse_as_of(cutoff) or g["tip"]
    return {"gid": gid, "cutoff": cut.isoformat() if cut else None, "status": {str(k): v for k, v in IR.status_as_of(gid, cut).items()} if cut else {}}


@router.get("/api/availability/player/{pid}/history")
def player_history(pid: int, season: str | None = None, limit: int = 300):
    w, p = ["h.pid = ?"], [pid]
    if season:
        w.append("g.season = ?"); p.append(season)
    rows = AS.q(f"SELECT h.*, g.date, g.home, g.away FROM player_availability_history h JOIN games g ON g.gid = h.gid WHERE {' AND '.join(w)} ORDER BY h.known_at DESC LIMIT ?", p + [limit])
    return {"pid": pid, "rows": rows}


@router.get("/api/availability/snapshot/{gid}")
def snapshot(gid: str, cutoff_kind: str = "q1_end", cutoff: str | None = None, oracle: bool = False):
    snap = SN.build(gid, cutoff_kind, cutoff=parse_as_of(cutoff), oracle=oracle, persist=not oracle)
    snap["validation"] = SN.validate(snap) if not snap.get("unsupported") else None
    return snap


# ------------------------------------------------------------------ rotation
@router.post("/api/rotation/train")
def rotation_train(season: str, stype: str = "regular", before_date: str | None = None, limit: int | None = None):
    j = _jobs["rotation_train"]
    if j["running"]:
        return {"started": False, "job": j}

    def run():
        j.update(running=True, phase="starting", error=None)
        try:
            j["result"] = RT.train(season, stype, before_date, limit, progress=lambda ph: j.__setitem__("phase", ph)); j["phase"] = "done"
        except Exception as e:  # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {e}"; j["phase"] = "failed"
        finally:
            j["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


@router.get("/api/rotation/models")
def rotation_models():
    return {"registry": RT.registry(), "job": _jobs["rotation_train"]}


@router.get("/api/rotation/forecast/{gid}")
def rotation_forecast(gid: str, cutoff: str | None = None, model_id: str | None = None, oracle: bool = False, baselines: bool = True):
    return RT.forecast_game(gid, cutoff=parse_as_of(cutoff), model_id=model_id, oracle=oracle, persist=not oracle, include_baselines=baselines)


@router.get("/api/rotation/labels/{gid}")
def rotation_labels(gid: str, reveal: bool = False):
    """Realized Q2 facts — evaluation only; the UI asks for them explicitly after forecasts are frozen."""
    if not reveal:
        return {"gid": gid, "hidden": True, "note": "pass reveal=true to load realized Q2 outcomes (evaluation only)"}
    return {"gid": gid, "labels": LB.q2_facts(gid), "tier": "D (labels only)"}


@router.post("/api/rotation/backtest")
def rotation_backtest(season: str, stype: str = "regular", split_date: str | None = None, max_test_games: int = 60):
    j = _jobs["rotation_backtest"]
    if j["running"]:
        return {"started": False, "job": j}

    def run():
        j.update(running=True, phase="starting", error=None)
        try:
            j["result"] = RB.run(season, stype, split_date, max_test_games, progress=lambda ph: j.__setitem__("phase", ph)); j["phase"] = "done"
        except Exception as e:  # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {e}"; j["phase"] = "failed"
        finally:
            j["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


@router.get("/api/rotation/backtest")
def rotation_backtest_results(season: str | None = None):
    return {"job": _jobs["rotation_backtest"], "rows": RB.results(season)}


@router.post("/api/rotation/calibration/pregame")
def availability_calibration(train: str, test: str, stype: str = "regular"):
    """P(appears in Q1 | report status, hours to tip): fit on `train` seasons, score each `test` season (comma lists)."""
    j = _jobs["availability_calibration"]
    if j["running"]:
        return {"started": False, "job": j}
    tr = [s.strip() for s in train.split(",") if s.strip()]; te = [s.strip() for s in test.split(",") if s.strip()]

    def run():
        j.update(running=True, phase="starting", error=None)
        try:
            j["result"] = RB.calibrate_pregame(tr, te, stype, progress=lambda ph: j.__setitem__("phase", ph)); j["phase"] = "done"
        except Exception as e:  # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {e}"; j["phase"] = "failed"
        finally:
            j["running"] = False
    threading.Thread(target=run, daemon=True).start()
    return {"started": True}


@router.get("/api/rotation/calibration/pregame")
def availability_calibration_results(season: str | None = None):
    return {"job": _jobs["availability_calibration"], "rows": RB.calibration_results(season)}


@router.get("/api/rotation/parity/{gid}")
def rotation_parity(gid: str, latency_s: float = 45.0, model_id: str | None = None):
    return RP.shadow_compare(gid, latency_s, model_id)


@router.get("/api/rotation/forecasts")
def rotation_forecasts(gid: str | None = None, limit: int = 50):
    w, p = ["TRUE"], []
    if gid:
        w.append("gid = ?"); p.append(gid)
    return {"rows": AS.q(f"SELECT forecast_id, gid, cutoff, tier, mode, model_version, feature_version, train_through, snapshot_id, created_at, fingerprint FROM rotation_forecasts_asof WHERE {' AND '.join(w)} ORDER BY created_at DESC LIMIT ?", p + [limit])}


# ------------------------------------------------------------------ live archive (2026-27)
@router.post("/api/live/archive/start")
def live_archive_start(poll_s: float = 20.0):
    from ..live import archive as LA
    return LA.start_background(poll_s)


@router.get("/api/live/archive/status")
def live_archive_status():
    from ..live import archive as LA
    return LA.status()


@router.post("/api/live/archive/once/{gid}")
def live_archive_once(gid: str):
    from ..live import archive as LA
    return LA.archive_once(gid)


@router.post("/api/live/archive/freeze/{gid}")
def live_archive_freeze(gid: str):
    from ..live import archive as LA
    return LA.freeze_q1(gid)


# ------------------------------------------------------------------ MACHINE Q2 context
@router.get("/api/machine/v2/q2context/{gid}")
def q2_context(gid: str, cutoff: str | None = None, model_id: str | None = None, features: bool = True):
    return CX.build(gid, cutoff=parse_as_of(cutoff), model_id=model_id, with_features=features)


@router.post("/api/machine/v2/q2context/validate")
def q2_context_validate(ctx: dict):
    return CX.validate(ctx)
