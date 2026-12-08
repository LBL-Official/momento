"""MACHINE-NCAAB API (FastAPI, 127.0.0.1:3111).

Research/shadow only: GET status + synchronous POST /api/simulate (the team-level v0 kernel is fast enough to run
inline). Runs are stored as JSON under the data dir. No order code, no live-service access, no NBA MACHINE access.
Start: `ncaab/machine/bin/ncaab-machine` (uvicorn ncaab_machine.api:app --host 127.0.0.1 --port 3111).
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from . import KERNEL_VERSION, __version__, config, estimation as EST, runner, summary as SM
from .model import provisional_table
from .rules import active_rules

app = FastAPI(title="MACHINE-NCAAB", version=__version__)
RULES = active_rules()          # canonical ncaab/rules adapter when importable, else the PROVISIONAL config
_coeffs: EST.CoefficientSet | None = None


def _runs_dir() -> Path:
    d = config.data_dir() / "runs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_coefficients() -> EST.CoefficientSet | None:
    """The newest fitted coefficient set under <data>/coefficients/*.json (written by the estimation pipeline)."""
    global _coeffs
    cdir = config.data_dir() / "coefficients"
    files = sorted(cdir.glob("*.json")) if cdir.exists() else []
    if not files:
        return None
    d = json.loads(files[-1].read_text())
    _coeffs = EST.CoefficientSet(**d)
    return _coeffs


@app.get("/api/health")
def health() -> dict:
    """Always answers (it reads one small file; never the supervisor / a replay). `last_cycle_ts` / `cycle_age_s` / `stale` (> 180 s) / `rss_mb` describe the RUNTIME loop
    (heartbeat file written by multi.LiveRunner), `api_rss_mb` this process. stale=None: the runtime has not written a heartbeat (yet)."""
    out = {"ok": True, "league": "ncaab", "version": __version__}
    try:
        from . import livehealth
        out.update(livehealth.read(config.data_dir()))
        out["api_rss_mb"] = livehealth.rss_mb()
    except Exception as e:  # noqa: BLE001
        out["health_error"] = f"{type(e).__name__}: {str(e)[:120]}"
    return out


@app.get("/api/status")
def status() -> dict:
    cs = _coeffs or load_coefficients()
    return {"league": "ncaab", "version": __version__, "kernel": KERNEL_VERSION, "contract": SM.CONTRACT,
            "rules": RULES.describe(),
            "coefficients": ({"version": cs.version, "season": cs.season, "train_through": cs.train_through,
                              "status": cs.status, "fingerprint": cs.fingerprint, "teams": len(cs.teams)} if cs else
                             {"status": "AWAITING_DATA", "note": "no 2026-27 college coefficient set fitted yet; "
                              "simulation is available only against explicit/provisional tables and is tagged PROVISIONAL"}),
            "mode": "research_shadow", "arms": "nothing"}


class SimulateRequest(BaseModel):
    home: str
    away: str
    gid: str | None = None
    n_sims: int = Field(10_000, ge=100, le=200_000)
    seed: int | None = None
    cutoff: str | None = None
    game_date_et: str | None = None
    epistemic: bool = False
    spread_lines: list[float] | None = None
    total_lines: list[float] | None = None
    provisional_demo: bool = False      # explicit opt-in to the PROVISIONAL placeholder table when no coefficients exist


@app.post("/api/simulate")
def simulate(req: SimulateRequest) -> dict:
    cs = _coeffs or load_coefficients()
    table = None
    if cs is None:
        if not req.provisional_demo:
            raise HTTPException(422, "no fitted 2026-27 coefficient set; pass provisional_demo=true to run on PROVISIONAL "
                                     "league placeholders (synthetic demo only, not a forecast)")
        table = provisional_table(RULES.max_possession_s())
    try:
        out = runner.simulate_game(cs, RULES, req.home, req.away, gid=req.gid, n_sims=req.n_sims, seed=req.seed,
                                   cutoff=req.cutoff, game_date_et=req.game_date_et, epistemic=req.epistemic and cs is not None,
                                   table=table, spread_lines=req.spread_lines, total_lines=req.total_lines,
                                   calibrate_clock=cs is not None)
    except EST.EstimationError as e:
        raise HTTPException(422, str(e)) from None
    rid = out["provenance"]["run_identity"]
    p = _runs_dir() / f"{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{rid}.json.gz"
    p.write_bytes(gzip.compress(json.dumps(out, default=float).encode()))
    out["stored"] = str(p)
    return out


@app.get("/api/runs")
def runs(limit: int = 50) -> dict:
    """Run index for the publisher (contract: ncaab_machine_README.md): supervisor run rows, newest first. Before V1 this listed
    file names; the rows below are the superset the public publisher needs (`file` keeps the stored file name)."""
    sup, _ = _runtime()
    rows = []
    for r in sup.runs(limit=limit):
        rows.append({**{k: r[k] for k in ("run_id", "gid", "season", "classification", "p_home", "home_mean", "away_mean",
                                          "margin_q10", "margin_q90", "total_q10", "total_q90")},
                     "kind": "pregame", "trigger_kind": r["kind"], "status": "done", "invalid": False, "created_at": r["received_at"], "prediction_cutoff": r["cutoff"],
                     "margin_mean": r["mean_margin"], "total_mean": r["mean_total"], "coefficients_status": r["coef_status"],
                     "superseded_by": r["superseded_by"], "file": Path(r["path"]).name})
    return {"runs": rows}


@app.get("/api/runs/{run_id}")
def run_doc(run_id: str) -> dict:
    """The stored ncaab-machine-results/0.1 document of one supervisor run (with trajectory and the `supervisor` block)."""
    try:
        return _runtime()[0].load_run(run_id)
    except KeyError:
        raise HTTPException(404, f"no run {run_id}") from None


@app.get("/api/games")
def games(season: str = "2026-27") -> dict:
    """Stored games of the season from STRYKE-NCAAB (read-only) with `neutral` and, where one exists, the published pre-tip M1 forecast
    (`forecast`: run id, p_home, margin/total means, cutoff, receipt time, classification, release) plus the other models' count."""
    sup, _ = _runtime()
    out = []
    for g in sup.provider.games(season):
        pub = sup.published(g["gid"])
        if pub is not None:
            g = {**g, "forecast": {"run_id": pub["run_id"], "p_home": pub["p_home"], "margin_mean": pub["mean_margin"], "total_mean": pub["mean_total"],
                                   "cutoff": pub["cutoff"], "received_at": pub["received_at"], "classification": pub["classification"],
                                   "release_id": pub["release_id"], "n_runs": sup.db.execute("SELECT count(*) FROM runs WHERE gid=?", [g["gid"]]).fetchone()[0],
                                   "models": [r[0] for r in sup.db.execute("SELECT DISTINCT model_id FROM forecasts WHERE gid=? ORDER BY 1", [g["gid"]]).fetchall()]}}
        out.append(g)
    return {"games": out}


# ---------------------------------------------------------------------------------------------- V1 runtime routes
# Additive (runtime half, docs/V1_RUNTIME.md). The supervisor / shadow loop runs as its own process
# (`python -m ncaab_machine.supervisor run`); these routes only READ its state, except POST /api/supervisor/cycle which
# runs one cycle on demand (same code path as the loop).
_rt: dict = {}


def _runtime():
    if "sup" not in _rt:
        from . import supervisor as SUP
        _rt["sup"], _rt["shadow"] = SUP.build()
    return _rt["sup"], _rt["shadow"]


@app.get("/api/supervisor/status")
def supervisor_status() -> dict:
    sup, shadow = _runtime()
    return {"supervisor": sup.status(), "shadow": shadow.status()}


@app.get("/api/supervisor/triggers")
def supervisor_triggers(limit: int = 200) -> dict:
    return {"triggers": _runtime()[0].triggers(limit)}


@app.post("/api/supervisor/cycle")
def supervisor_cycle() -> dict:
    import os
    if os.environ.get("NCAAB_API_READONLY") == "1":          # hz-1: the runtime unit is the only writer of the data dir
        raise HTTPException(403, "API is read-only on this host (NCAAB_API_READONLY=1); the runtime unit runs the cycles")
    sup, shadow = _runtime()
    return {"supervisor": sup.cycle(), "shadow": shadow.cycle()}


@app.get("/api/forecast/{gid}")
def forecast(gid: str, run: str | None = None) -> dict:
    """The published (newest pre-tip) run of a game, or a specific run id. `runs` lists every run of the game."""
    sup, _ = _runtime()
    runs_ = sup.runs(gid)
    if not runs_:
        raise HTTPException(404, f"no run for game {gid}")
    rid = run or next((r["run_id"] for r in reversed(runs_) if r["superseded_by"] is None), runs_[-1]["run_id"])
    try:
        return {"gid": gid, "published_run_id": rid, "runs": runs_, "forecast": sup.load_run(rid)}
    except KeyError:
        raise HTTPException(404, f"no run {rid}") from None


@app.get("/api/registry")
def registry_description() -> dict:
    """Models M1..M8, live adapters L1..L8, active pairings, load errors (registry.py)."""
    from . import registry as REG
    return REG.get().describe()


@app.get("/api/forecasts/{gid}")
def forecasts_by_model(gid: str) -> dict:
    """Every stored pregame forecast of a game for every model (receipt-time stamped), plus live forecasts per pairing."""
    from . import multi
    sup, _ = _runtime()
    rows = [dict(r) for r in sup.db.execute("SELECT * FROM forecasts WHERE gid=? ORDER BY model_id, seq", [gid]).fetchall()]
    if not rows:
        raise HTTPException(404, f"no forecast for game {gid}")
    return {"gid": gid, "forecasts": rows, "live": multi.LiveRunner(sup).records(gid)}


@app.get("/api/evaluation/market")
def evaluation_market(include_private: bool = False) -> dict:
    """ncaab-market-eval/1.0 over the frozen prospective forecasts. include_private adds Kalshi-derived benchmarks (never public)."""
    from . import evaluation as EV
    from .multi import LiveRunner
    sup, shadow = _runtime()
    return EV.evaluate(shadow, include_private, live=LiveRunner(sup))


@app.get("/api/kalshi/{gid}")
def kalshi_game(gid: str, max_points: int = 600) -> dict:
    """Kalshi winner-market quotes for one game (ESPN game id): mapping, opening / at-forecast / closing snapshots relative to the published
    M1 forecast, and the receipt-stamped series (downsampled to max_points). Source: shadow market log fed by kalshi_archive (read-only)."""
    from . import kalshi_archive as KA, shadow as SH
    sup, shadow = _runtime()
    rows = [r for r in shadow._rows(gid, "kalshi")]
    pub = sup.published(gid)
    mp = None
    root = KA.archive_root()
    if root is not None:
        mp = KA.load_mapping(root).get(gid)
    out = {"gid": gid, "source": "kalshi", "mapping": mp, "n_captures": len(rows)}
    if pub is not None:
        import datetime as _dt
        out["snapshots"] = shadow.snapshots(gid, "kalshi", _dt.datetime.fromisoformat(pub["cutoff"]), _dt.datetime.fromisoformat(pub["tip"]))
        out["forecast"] = {"p_home": pub["p_home"], "cutoff": pub["cutoff"], "tip": pub["tip"]}
    step = max(1, len(rows) // max(1, max_points))
    out["series"] = [{k: r.get(k) for k in ("captured_at_ns", "p_home", "home_bid", "home_ask", "p_home_mid_raw")} for r in rows[::step]]
    if not rows and mp is None:
        raise HTTPException(404, f"no Kalshi data or mapping for game {gid}")
    return out


@app.get("/api/matrix")
def matrix(run_id: str | None = None) -> dict:
    """The 8x8 M x L matrix from the latest (or given) matrix run: per-cell status (RUNS / PARTIAL / SILENT / ERROR / NO_PREGAME / NO_OBS /
    NOT_REGISTERED / NOT_RUN), served/total games, errors, deadline stats (105 s). Produced by tools/matrix_run.py; this route only reads."""
    from . import matrix_run as MR
    sup, _ = _runtime()
    return MR.aggregate(sup.dir, run_id=run_id)

@app.get("/api/live")
def live_status() -> dict:
    """Live observation feed health: per game the stamps of the newest play / poll (live_poller store, NCAAB_LIVE_OBS) and the number of stored live forecasts per pairing."""
    import os, time as _t
    from live_poller import poller as PL
    root = Path(os.environ.get("NCAAB_LIVE_OBS", "")) if os.environ.get("NCAAB_LIVE_OBS") else None
    games = {}
    if root and root.is_dir():
        for pf in sorted(root.glob("*.polls.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:60]:
            last = None
            with pf.open("rb") as fh:                         # the tail only (a polls file is one row per request: thousands of rows on a long game)
                fh.seek(0, 2)
                fh.seek(max(0, fh.tell() - 4096))
                lines = fh.read().decode("utf-8", "replace").splitlines()[-3:]
            for line in lines:
                try:
                    if line.strip():
                        last = json.loads(line)
                except ValueError:
                    continue
            if last:
                games[pf.name.split(".")[0]] = {"last_poll_receipt_ns": last.get("receipt_ns"), "http_status": last.get("http_status"), "game_state": last.get("game_state"),
                                                 "period": last.get("period"), "display_clock": last.get("display_clock"), "age_s": round(_t.time() - pf.stat().st_mtime, 1)}
    return {"live_obs_dir": str(root) if root else None, "games": games}


@app.get("/api/live/{gid}")
def live_game(gid: str) -> dict:
    """Everything the site needs for a live game: receipt-stamped live forecasts per M x L pairing (append-only, `received_ns` = receipt of the observation they were computed from),
    the observation feed state (latest play, poll stamps, provider lag bound) and the pregame forecasts they started from."""
    import os
    from . import multi
    sup, _ = _runtime()
    recs = multi.LiveRunner(sup).records(gid)
    pairings: dict = {}
    for r in recs:
        pairings.setdefault(r["pairing"], []).append(r)
    feed = {"source": "none"}
    d = os.environ.get("NCAAB_LIVE_OBS")
    if d:                                                       # a finished game the poller archived (live_obs_finished) is still served: ONE game per request, never a scan
        from live_poller import poller as PL
        d = next((str(x) for x in (Path(d), PL.finished_root(d)) if (x / f"{gid}.jsonl").exists()), None)
    if d and (Path(d) / f"{gid}.jsonl").exists():
        from live_poller import poller as PL
        obs = PL.observations(Path(d) / f"{gid}.jsonl")
        polls = [json.loads(x) for x in (Path(d) / f"{gid}.polls.jsonl").read_text().splitlines() if x.strip()] if (Path(d) / f"{gid}.polls.jsonl").exists() else []
        ok = [p for p in polls if p.get("http_status") == 200]
        feed = {"source": "live_poller", "n_observations": len(obs), "n_polls": len(polls), "n_poll_errors": len(polls) - len(ok),
                "last_poll_receipt_ns": ok[-1]["receipt_ns"] if ok else None, "last_game_state": ok[-1].get("game_state") if ok else None,
                "last_observation": ({"received_ns": obs[-1].received_ns, "period": obs[-1].period, "clock_s": obs[-1].clock_s, "home": obs[-1].home_score, "away": obs[-1].away_score,
                                      "type": obs[-1].payload.get("type"), "source_event_ns": obs[-1].source_event_ns, "prev_poll_ns": obs[-1].payload.get("prev_poll_ns")} if obs else None)}
    if not recs and feed["source"] == "none":
        raise HTTPException(404, f"no live data for game {gid}")
    out = {"gid": gid, "feed": feed, "pairings": {k: {"n": len(v), "latest": v[-1], "series": v} for k, v in sorted(pairings.items())}}
    try:    # additive (docs/SITE_EXPORT_SCHEMA.md "checkpoints"): halftime + first-2H-media-timeout rows of the hash-chained store, lcommon/live_checkpoints.py
        from lcommon import live_checkpoints as LC
        out["checkpoints"] = LC.api_block(sup.dir, gid, final=(feed.get("last_game_state") == "post"))
    except Exception as e:  # noqa: BLE001
        out["checkpoints"] = {"schema": "ncaab-live-checkpoints/1.0", "game_id": gid, "status": "ERROR", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    return out
