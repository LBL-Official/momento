"""MACHINE readiness routes (/api/readiness/*) and Q2 research routes (/api/q2/*). Evidence endpoints read the
persisted JSON produced by stryke.readiness / stryke.q2; job endpoints run the audits and experiments in a background
thread inside the API process (the single DuckDB writer). Future-label reads require the explicit `reveal=true` flag
(evaluation mode) and are never joined into predictive responses."""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .. import config
from ..metrics.scope import parse_as_of
from ..q2 import assimilation as QA
from ..q2 import benchmarks as QB
from ..q2 import context as QC
from ..q2 import features as QF
from ..q2 import labels as QL
from ..q2 import paths as QP
from ..q2 import store as QS
from ..q2 import transitions as QT
from ..readiness import ablation as AB
from ..readiness import acceptance as AC
from ..readiness import coverage as CV
from ..readiness import dependence as DP
from ..readiness import features_audit as FA
from ..readiness import live as LV
from ..readiness import parity as PR
from ..readiness import reconstruction as RQ
from ..readiness import rotation_eval as RE
from ..readiness import status as ST
from ..store import db

router = APIRouter()
DOCS_DIR = Path(__file__).resolve().parents[3] / "docs" / "machine_readiness"
_jobs: dict = {}
_lock = threading.Lock()


def _job(name: str) -> dict:
    with _lock:
        return _jobs.setdefault(name, {"running": False, "phase": None, "error": None, "result": None, "started_at": None, "finished_at": None})


def _start(name: str, fn) -> dict:
    j = _job(name)
    if j["running"]:
        return {"started": False, "job": j}

    def run():
        j.update(running=True, phase="starting", error=None, started_at=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), finished_at=None)
        try:
            j["result"] = fn(lambda ph: j.__setitem__("phase", ph)); j["phase"] = "done"
        except Exception as e:  # noqa: BLE001
            j["error"] = f"{type(e).__name__}: {e}"; j["phase"] = "failed"
        finally:
            j["running"] = False; j["finished_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    threading.Thread(target=run, daemon=True, name=f"readiness-{name}").start()
    return {"started": True, "job": j}


def _seasons(s: str | None) -> list[str]:
    if s:
        return [x.strip() for x in s.split(",") if x.strip()]
    return [x for x in config.SUPPORTED_SEASONS if x != "2026-27"]


# ------------------------------------------------------------------ status / evidence
@router.get("/api/readiness/status")
def readiness_status(recompute: bool = False):
    if recompute:
        return ST.compute()
    p = ST.OUT / "status.json"
    return json.loads(p.read_text()) if p.exists() else ST.compute()


@router.get("/api/readiness/jobs")
def readiness_jobs():
    with _lock:
        return {k: {kk: vv for kk, vv in v.items() if kk != "result"} | {"has_result": v.get("result") is not None} for k, v in _jobs.items()}


@router.get("/api/readiness/jobs/{name}")
def readiness_job(name: str):
    return _job(name)


@router.get("/api/readiness/evidence")
def readiness_evidence():
    return {k: (v if k in ("coverage", "live", "parity", "acceptance", "tests") else ({"present": v is not None} | ({"ran_at": v.get("ran_at") or v.get("audited_at") or v.get("generated_at")} if v else {}))) for k, v in ST.evidence().items()}


@router.get("/api/readiness/coverage")
def readiness_coverage():
    return CV.latest() or {"missing": True}


@router.get("/api/readiness/reconstruction")
def readiness_reconstruction():
    return RQ.latest() or {"missing": True}


@router.get("/api/readiness/reconstruction/{gid}")
def readiness_reconstruction_game(gid: str):
    r = RQ.game(gid)
    if not r:
        raise HTTPException(404, "game not audited")
    return r


@router.get("/api/readiness/features")
def readiness_features():
    return FA.latest() or {"missing": True}


@router.get("/api/readiness/ablation")
def readiness_ablation():
    return {"events": AB.latest(), "q2_families": QB.latest("ablation-M7_full")}


@router.get("/api/readiness/rotation")
def readiness_rotation():
    return RE.latest() or {"missing": True}


@router.get("/api/readiness/benchmarks")
def readiness_benchmarks():
    b = QB.latest()
    if not b:
        return {"missing": True}
    return {k: v for k, v in b.items() if k != "_recs"}


@router.get("/api/readiness/assimilation")
def readiness_assimilation():
    return QA.latest() or {"missing": True}


@router.get("/api/readiness/transitions")
def readiness_transitions():
    return QT.latest_evaluation() or {"missing": True}


@router.get("/api/readiness/dependence")
def readiness_dependence():
    return DP.latest() or {"missing": True}


@router.get("/api/readiness/live")
def readiness_live(refresh: bool = False):
    return LV.audit() if refresh else (LV.latest() or LV.audit())


@router.get("/api/readiness/parity")
def readiness_parity():
    return PR.latest() or {"missing": True}


@router.get("/api/readiness/parity/{gid}")
def readiness_parity_game(gid: str):
    return PR.run_game(gid)


@router.get("/api/readiness/acceptance")
def readiness_acceptance():
    m = AC.latest()
    return m or {"missing": True}


@router.get("/api/readiness/acceptance/{run_id}/records")
def readiness_acceptance_records(run_id: str, limit: int = 2000):
    return {"run_id": run_id, "records": AC.records(run_id, limit)}


@router.get("/api/readiness/acceptance/{run_id}/game/{gid}")
def readiness_acceptance_game(run_id: str, gid: str, reveal: bool = False):
    r = AC.game_record(run_id, gid)
    if not r or not r["record"]:
        raise HTTPException(404, "no record")
    if not reveal:
        r["evaluation"] = {"hidden": True, "note": "pass reveal=true to load the realised Q2 evaluation (Tier D labels)"}
    return r


@router.get("/api/readiness/manifest")
def readiness_manifest():
    from ..readiness import manifest as MF
    return MF.build()


@router.get("/api/readiness/criteria")
def readiness_criteria():
    from ..readiness import criteria as CR
    return {"gates": CR.GATES, "statuses": CR.STATUSES, "doc": CR.__doc__}


# ------------------------------------------------------------------ jobs
@router.post("/api/readiness/run/coverage")
def run_coverage():
    return _start("coverage", lambda say: CV.report())


@router.post("/api/readiness/run/reconstruction")
def run_reconstruction():
    return _start("reconstruction", lambda say: (RQ.audit(progress=say), CV.report())[0])


@router.post("/api/readiness/run/features-audit")
def run_features_audit(season: str = "2025-26", as_of: str = "2026-02-01T00:00:00+00:00"):
    return _start("features_audit", lambda say: FA.run(season, "regular", as_of))


@router.post("/api/readiness/run/q2-dataset")
def run_q2_dataset(seasons: str | None = None):
    S_ = _seasons(seasons)
    def fn(say):
        a = QP.build(seasons=S_, progress=say); b = QL.build(seasons=S_, progress=say); c = QF.build(S_, progress=say)
        return {"paths": a, "labels": b, "features": c}
    return _start("q2_dataset", fn)


@router.post("/api/readiness/run/benchmarks")
def run_benchmarks(test_seasons: str | None = None, models: str | None = None):
    S_ = _seasons(test_seasons)
    ms = [m.strip() for m in models.split(",")] if models else (list(QB.MODELS) + list(QB.FORCE_RHO0))
    def fn(say):
        r = QB.run(S_, models=ms, progress=say); r.pop("_recs", None); return r
    return _start("benchmarks", fn)


@router.post("/api/readiness/run/assimilation")
def run_assimilation(train: str = "2019-20,2020-21,2021-22,2022-23,2023-24", test: str = "2024-25,2025-26"):
    return _start("assimilation", lambda say: QA.run(_seasons(train), _seasons(test), progress=say))


@router.post("/api/readiness/run/transitions")
def run_transitions(seasons: str | None = None):
    return _start("transitions", lambda say: QT.persist_evaluation(_seasons(seasons)))


@router.post("/api/readiness/run/rotation-eval")
def run_rotation_eval(seasons: str | None = None, max_test_games: int = 120):
    return _start("rotation_eval", lambda say: RE.run(_seasons(seasons), max_test_games=max_test_games, progress=say))


@router.post("/api/readiness/run/ablation-events")
def run_ablation_events(seasons: str = "2023-24,2024-25,2025-26", max_test_games: int = 60):
    def fn(say):
        return {s: {k: v for k, v in AB.run(s, max_test_games=max_test_games, progress=say).items() if k != "tasks"} for s in _seasons(seasons)}
    return _start("ablation_events", fn)


@router.post("/api/readiness/run/dependence")
def run_dependence(seasons: str = "2023-24,2024-25,2025-26"):
    return _start("dependence", lambda say: DP.run(_seasons(seasons)))


@router.post("/api/readiness/run/parity")
def run_parity(gids: str | None = None, n: int = 6):
    def fn(say):
        g = [x.strip() for x in gids.split(",")] if gids else [r["gid"] for r in db.q("SELECT gid FROM games WHERE final AND stype = 'regular' AND season >= '2019-20' ORDER BY random() LIMIT ?", [n])]
        return PR.run(g)
    return _start("parity", fn)


@router.post("/api/readiness/run/acceptance")
def run_acceptance(seasons: str = "2019-20,2020-21,2021-22,2022-23,2023-24,2024-25,2025-26", per_season: int = 40, run_id: str | None = None):
    return _start("acceptance", lambda say: AC.run(_seasons(seasons), per_season=per_season, progress=say, run_id=run_id))


@router.post("/api/readiness/run/status")
def run_status():
    return ST.compute()


@router.post("/api/readiness/run/tests")
def run_tests():
    """Run the backend test suite on a temp store (subprocess) and persist the summary as evidence."""
    def fn(say):
        backend = Path(__file__).resolve().parents[2]
        say("pytest running (10–20 min)")
        import os, re, tempfile
        env = dict(os.environ); env["STRYKE_DATA"] = tempfile.mkdtemp(prefix="stryke-test-")
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests", "-p", "no:cacheprovider"], cwd=str(backend), capture_output=True, text=True, timeout=3600, env=env)
        tail = re.sub(r"\x1b\[[0-9;]*m", "", r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else ""
        m = re.search(r"(\d+) passed", tail); f = re.search(r"(\d+) failed", tail)
        res = {"passed": int(m.group(1)) if m else 0, "failed": int(f.group(1)) if f else (0 if r.returncode == 0 else 1), "summary_line": tail, "returncode": r.returncode, "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "stderr_tail": r.stderr[-500:]}
        ST.OUT.mkdir(parents=True, exist_ok=True); (ST.OUT / "tests_latest.json").write_text(json.dumps(res, indent=1))
        return res
    return _start("tests", fn)


# ------------------------------------------------------------------ Q2 research routes
@router.get("/api/q2/context/schema")
def q2_context_schema():
    return QC.schema_doc()


@router.get("/api/q2/context/{gid}")
def q2_context(gid: str, cutoff: str | None = None, features: bool = True, transitions: bool = True):
    return QC.build(gid, cutoff=parse_as_of(cutoff), with_features=features, with_transitions=transitions)


@router.post("/api/q2/context/validate")
def q2_context_validate(ctx: dict):
    return QC.validate(ctx)


@router.get("/api/q2/transitions/{gid}")
def q2_transitions(gid: str, cutoff: str | None = None):
    c = QC.build(gid, cutoff=parse_as_of(cutoff), with_features=False, with_transitions=True)
    return c.get("predictive", {}).get("transitions") or c


@router.get("/api/q2/features/{gid}")
def q2_features(gid: str):
    rows = QF.game_rows(gids=[gid])
    if not rows:
        raise HTTPException(404, "no feature row (run the q2 dataset job)")
    return rows[0]


@router.get("/api/q2/player/{pid}/{gid}")
def q2_player(pid: int, gid: str):
    v = QA.player_view(QA.player_model(), gid, pid)
    if not v:
        raise HTTPException(404, "player not in game")
    return v


@router.get("/api/q2/path/{gid}")
def q2_path(gid: str, reveal: bool = False):
    """Realised Q2 trajectory — future labels; requires reveal=true (evaluation mode)."""
    if not reveal:
        return {"gid": gid, "hidden": True, "note": "pass reveal=true to load the realised Q2 path (Tier D labels, never a forecast input)"}
    acc = QS.labels_access("API evaluation-mode path read (reveal=true)")
    return QP.game_path(acc, gid)


@router.get("/api/q2/labels/{gid}")
def q2_labels(gid: str, reveal: bool = False):
    if not reveal:
        return {"gid": gid, "hidden": True, "note": "pass reveal=true to load the realised Q2 path labels (Tier D)"}
    acc = QS.labels_access("API evaluation-mode label read (reveal=true)")
    return {"gid": gid, "labels": QL.get(acc, gid), "tier": "D (labels only)"}


@router.get("/api/q2/dataset")
def q2_dataset():
    acc = QS.labels_access("dataset coverage summary for the dashboard (counts and descriptive distributions)")
    return {"coverage": QP.coverage(), "counts": QS.counts(), "label_distribution": QL.distribution_summary(acc)}


@router.get("/api/q2/forecasts/{gid}")
def q2_forecasts(gid: str):
    return {"gid": gid, "rows": QS.q("SELECT run_id, model, mu_home, mu_away, sd_home, sd_away, rho, train_through, tier, created_at FROM q2_forecasts WHERE gid = ? ORDER BY created_at DESC LIMIT 40", [gid])}


@router.get("/api/q2/games")
def q2_games(season: str, stype: str = "regular", limit: int = 1500):
    return {"games": db.q("""SELECT g.gid, g.date, g.home, g.away, q.quality, q.eligible_strict, q.eligible_reconstructed, (f.gid IS NOT NULL) AS has_features
                             FROM games g LEFT JOIN game_quality q USING (gid) LEFT JOIN (SELECT DISTINCT gid FROM q2_features) f USING (gid)
                             WHERE g.season = ? AND g.stype = ? AND g.final ORDER BY g.date, g.gid LIMIT ?""", [season, stype, limit])}


# ------------------------------------------------------------------ docs
@router.get("/api/readiness/docs")
def readiness_docs():
    if not DOCS_DIR.exists():
        return {"pages": []}
    pages = []
    for p in sorted(DOCS_DIR.glob("*.md")):
        title = next((l[2:].strip() for l in p.read_text().splitlines() if l.startswith("# ")), p.stem)
        pages.append({"slug": p.stem, "title": title})
    return {"pages": pages}


@router.get("/api/readiness/docs/{slug}")
def readiness_doc(slug: str):
    p = DOCS_DIR / f"{slug}.md"
    if not p.exists() or ".." in slug:
        raise HTTPException(404, "no such page")
    return {"slug": slug, "markdown": p.read_text()}


# ------------------------------------------------------------------ pre-MACHINE mandate additions
@router.post("/api/readiness/run/contamination")
def run_contamination(seasons: str = "2015-16,2018-19,2019-20,2024-25", per_season: int = 8):
    from ..readiness import contamination as CT
    def fn(say):
        try:
            from ..features import store as FST
            FST.ensure()
            with db._lock:
                db.connect().execute("DELETE FROM feature_bundles WHERE version <> ?", [__import__("stryke.features.registry", fromlist=["x"]).FEATURE_VERSION])
        except Exception:  # noqa: BLE001
            pass
        return {k: v for k, v in CT.run(_seasons(seasons), per_season, progress=say).items() if k != "seasons"}
    return _start("contamination", fn)


@router.get("/api/readiness/contamination")
def readiness_contamination():
    from ..readiness import contamination as CT
    return CT.latest() or {"missing": True}


@router.post("/api/readiness/run/kernel")
def run_kernel(seasons: str = "2018-19,2019-20,2020-21,2021-22,2022-23,2023-24,2024-25,2025-26", test_games: int = 250):
    from ..q2 import kernel as KR
    return _start("kernel", lambda say: {k: v for k, v in KR.run(_seasons(seasons), test_games=test_games, progress=say).items() if k != "seasons"})


@router.get("/api/readiness/kernel")
def readiness_kernel():
    from ..q2 import kernel as KR
    return KR.latest() or {"missing": True}


@router.get("/api/q2/kernel/{gid}")
def q2_kernel_state(gid: str, phase: str = "LIVE", origin: str = "period_start", sc: int = 0, margin: int | None = None, bonus: int = 0, rem: float = 720.0):
    """Typed joint P(next event class, elapsed game clock | state) from the kernel trained on the seasons before the game's."""
    from ..q2 import kernel as KR
    g = db.q("SELECT season, stype, home, away FROM games WHERE gid = ?", [gid])
    if not g:
        raise HTTPException(404, "unknown game")
    k = KR.kernel_for(g[0]["season"], "regular")
    if k is None:
        return {"unsupported": True, "reason": "no earlier season to train the kernel"}
    if margin is None:
        st = db.q("SELECT arg_max(score_home, elapsed_s) h, arg_max(score_away, elapsed_s) a FROM events WHERE gid = ? AND period = 1 AND score_home IS NOT NULL", [gid])[0]
        margin = KR._margin_b((st["h"] or 0) - (st["a"] or 0))
    return KR.state_distribution(k, {"phase": phase, "origin": origin, "sc": sc, "clock": KR._clock_b(rem), "margin": margin, "bonus": bonus, "rem": rem})


@router.post("/api/readiness/run/latent")
def run_latent(seasons: str = "2022-23,2023-24,2024-25,2025-26"):
    from ..q2 import latent as LT
    return _start("latent", lambda say: {k: v for k, v in LT.run(_seasons(seasons), progress=say).items() if k in ("version", "ran_at")})


@router.get("/api/readiness/latent")
def readiness_latent():
    from ..q2 import latent as LT
    return LT.latest() or {"missing": True}


@router.post("/api/readiness/run/early-season")
def run_early(seasons: str = "2016-17,2017-18,2018-19,2019-20,2020-21,2021-22,2022-23,2023-24,2024-25,2025-26"):
    from ..readiness import early_season as ES
    return _start("early_season", lambda say: {k: v for k, v in ES.run(_seasons(seasons), progress=say).items() if k != "seasons"})


@router.get("/api/readiness/early-season")
def readiness_early():
    from ..readiness import early_season as ES
    return ES.latest() or {"missing": True}


@router.post("/api/readiness/run/inq2")
def run_inq2(seasons: str = "2024-25,2025-26"):
    from ..readiness import inq2 as IQ
    return _start("inq2", lambda say: {k: v for k, v in IQ.run(_seasons(seasons), progress=say).items() if k in ("version", "ran_at")})


@router.get("/api/readiness/inq2")
def readiness_inq2():
    from ..readiness import inq2 as IQ
    return IQ.latest() or {"missing": True}


@router.get("/api/q2/state/{gid}")
def q2_state(gid: str, clock_s: float | None = None, decision_time: str | None = None, latency_s: float = 45.0):
    """Point-in-time in-Q2 state at a game-clock cutoff (Q2 remaining seconds) or a wall-clock decision time."""
    from ..q2 import state as QST
    return QST.state_at(gid, cutoff_clock_s=clock_s, decision_time=parse_as_of(decision_time), latency_s=latency_s)


@router.post("/api/readiness/run/availability-targets")
def run_av_targets(seasons: str = "2016-17,2017-18,2018-19,2019-20,2020-21,2021-22,2022-23,2023-24,2024-25,2025-26,2026-27"):
    from ..availability import targets as AT
    return _start("availability_targets", lambda say: {k: v for k, v in AT.run(_seasons(seasons), progress=say).items() if k != "seasons"})


@router.get("/api/readiness/availability-targets")
def readiness_av_targets():
    from ..availability import targets as AT
    return AT.latest() or {"missing": True}


@router.post("/api/readiness/run/rotation-openers")
def run_openers(seasons: str | None = None, n_games: int = 120):
    from ..readiness import rotation_openers as RO
    return _start("rotation_openers", lambda say: {k: v for k, v in RO.run(_seasons(seasons), n_games=n_games, progress=say).items() if k in ("version", "opener_mix")})


@router.get("/api/readiness/rotation-openers")
def readiness_openers():
    from ..readiness import rotation_openers as RO
    return RO.latest() or {"missing": True}


@router.post("/api/readiness/run/wp")
def run_wp(seasons: str | None = None):
    from ..q2 import wp as WP
    return _start("wp", lambda say: {k: v for k, v in WP.run(_seasons(seasons), progress=say).items() if k != "contract"})


@router.get("/api/readiness/wp")
def readiness_wp():
    from ..q2 import wp as WP
    return WP.latest() or {"missing": True}


@router.post("/api/readiness/run/enrichment-probe")
def run_probe():
    from ..readiness import enrichment_probe as EP
    return _start("enrichment_probe", lambda say: EP.probe())


@router.get("/api/readiness/enrichment-probe")
def readiness_probe():
    from ..readiness import enrichment_probe as EP
    return EP.latest() or {"missing": True}


@router.post("/api/readiness/run/load-enrichment")
def run_load_enrichment(dir: str = str(Path.home() / "MomentoArchive" / "stryke-dev" / "enrich")):
    """Merge rot_* / adv_* rows produced by offline read-only workers (stryke.q2.enrich worker) into q2_features."""
    from ..q2 import enrich as EN
    def fn(say):
        files = sorted(str(p) for p in Path(dir).glob("shard*.jsonl"))
        return {"files": files, **EN.load(files)}
    return _start("load_enrichment", fn)


@router.post("/api/readiness/run/ablation-q2")
def run_ablation_q2(seasons: str | None = None, base: str = "M7_full"):
    def fn(say):
        out = QB.ablation(_seasons(seasons), base, progress=say)
        return {k: v for k, v in out.items() if k not in ("families",)} | {"families": list(out.get("families", {}))}
    return _start("ablation_q2", fn)


@router.post("/api/readiness/run/report")
def run_report():
    from ..readiness import report as RP
    def fn(say):
        MFm = __import__("stryke.readiness.manifest", fromlist=["x"]); MFm.build()
        text = RP.main(str(RP.DOCS / "MACHINE_READINESS_REPORT.md"))
        return {"bytes": len(text), "path": str(RP.DOCS / "MACHINE_READINESS_REPORT.md")}
    return _start("report", fn)
