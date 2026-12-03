"""Run orchestration for MACHINE-NCAAB v0: build inputs -> calibrate clock -> simulate -> league-tagged summary.

Adapted from machine/backend/machine/runner.py @ 5d8f2586 (claude/stoic-chaplygin-203b16), transfer-matrix rows 22,
23, 24 (docs/research_lab/MACHINE_TRANSFER_MATRIX.md): game-keyed pilot seed (MCS-010, adopted day one), run
classification (live-time college runs are `experimental` because no college live readiness exists; after-the-fact
runs are `retrospective_research`), and full per-run provenance including `effective_config` + `config_fingerprint`
(ADR-0010 pattern adopted from day one — the NBA production gap is not inherited).

Epistemic sampling (matrix row 26): with `epistemic=True`, each RNG block gets ONE coefficient draw from the
posterior sds (its own stream, rng.epistemic_generator), so blocks are coefficient clusters and the block-clustered
SE reported by summary.build includes coefficient uncertainty. Path draws are untouched (additivity contract):
epistemic on/off changes the parameter TABLE per block, never the uniforms.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json

import numpy as np

from . import estimation as EST
from . import pace as PACE
from . import summary as SM
from .engine import SimResult, StartState, simulate
from .model import ParamTable
from .rng import epistemic_generator, new_seed
from .rules import RulesEngine

DEFAULTS = {"n_sims": 10_000, "block_size": 250, "max_actions": 6}
LIVE_SLACK_MIN = 10.0


def fingerprint(obj) -> str:
    """Canonical-JSON sha256 (the MACHINE releases `fingerprint()` pattern, matrix row 32)."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:16]


def classify(cutoff: dt.datetime, now: dt.datetime) -> tuple[str, str]:
    """College live inference does not exist: live-time runs are `experimental`, after-the-fact runs are
    `retrospective_research` (matrix row 23). `original_forecast` is unreachable until a college readiness gate exists."""
    if now - cutoff > dt.timedelta(minutes=LIVE_SLACK_MIN):
        return "retrospective_research", "produced after the cutoff it carries"
    return "experimental", "live-time run; NCAAB live readiness does not exist yet"


def _merge(parts: list[SimResult]) -> SimResult:
    cat = lambda k: np.concatenate([getattr(p, k) for p in parts])  # noqa: E731
    acc = {"stats": {}, "period_poss": np.concatenate([p.acc["period_poss"] for p in parts])}
    for k in parts[0].acc["stats"]:
        acc["stats"][k] = (np.sum([np.asarray(p.acc["stats"][k]) for p in parts], axis=0)).tolist()
    diag = {}
    for p in parts:
        for k, v in p.diag.items():
            diag[k] = max(diag.get(k, 0), v) if k == "max_ot" else diag.get(k, 0) + v
    return SimResult(sim_id=cat("sim_id"), block=cat("block"), home_final=cat("home_final"), away_final=cat("away_final"),
                     periods=np.concatenate([p.periods for p in parts]), n_ot=cat("n_ot"), n_poss=cat("n_poss"),
                     lead_changes=cat("lead_changes"), max_home_lead=cat("max_home_lead"), max_away_lead=cat("max_away_lead"),
                     final_elapsed=cat("final_elapsed"), grid=np.concatenate([p.grid for p in parts]), acc=acc, diag=diag)


def _home_court_terms(cs, home, neutral, context):
    """effective_config.home_court: the fitted terms this run used (league home shift per rate, the host's team-specific deviation,
    schedule covariate coefficients), or the string 'none' on a neutral court / with no fitted term."""
    if cs is None or neutral or not cs.home:
        return "none (neutral court / no term fitted)"
    out = {"league_h": {k: round(v[0], 6) for k, v in cs.home.items()}}
    if cs.home_team:
        out["host_team_deviation"] = {k: round(v[0], 6) for k, v in (cs.home_team.get(home) or {}).items()}
    if cs.cov and context is not None:
        out["schedule_covariates"] = {r: {f: round(c[0], 6) for f, c in d.items()} for r, d in cs.cov.items()}
    return out


def simulate_game(cs: EST.CoefficientSet | None, rules: RulesEngine, home: str, away: str, *, gid: str | None = None,
                  n_sims: int = DEFAULTS["n_sims"], seed: int | None = None, block_size: int = DEFAULTS["block_size"],
                  cutoff: str | None = None, game_date_et: str | None = None, epistemic: bool = False,
                  table: ParamTable | None = None, spread_lines: list[float] | None = None,
                  total_lines: list[float] | None = None, calibrate_clock: bool = True, start: StartState | None = None,
                  now: dt.datetime | None = None, neutral: bool = True, return_samples: bool = False, context: dict | None = None) -> dict:
    """One pregame (or from-state) run. Either a fitted CoefficientSet (normal path, PIT-checked) or an explicit
    ParamTable (synthetic tests/benchmarks). Returns the ncaab-machine-results/0.1 summary with full provenance."""
    seed = int(seed) if seed is not None else new_seed()
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff_dt = dt.datetime.fromisoformat(cutoff) if cutoff else now
    if cutoff_dt.tzinfo is None:
        cutoff_dt = cutoff_dt.replace(tzinfo=dt.timezone.utc)
    gid = gid or f"{home}-{away}-{cutoff_dt.date().isoformat()}"
    classification, cls_reason = classify(cutoff_dt, now)
    pit = None
    if cs is not None:
        gdate = game_date_et or cutoff_dt.date().isoformat()
        ok, why = EST.check_eligible(cs, gdate, cutoff_dt.date().isoformat())
        pit = {"eligible": ok, "rule": why}
        if not ok and cs.status == "FITTED":
            raise EST.EstimationError(f"coefficient set not eligible for this run: {why}")
        base_table = EST.game_table(cs, home, away, rules.max_possession_s(), neutral=neutral, ctx=context)
        pace_est = EST.expected_pace(cs, home, away)
    else:
        if table is None:
            raise ValueError("either a CoefficientSet or an explicit ParamTable is required")
        base_table = table
        pace_est = None
    # ---- clock calibration (pinned; pilot seed game-keyed, MCS-010)
    if calibrate_clock and pace_est is not None:
        pseed = PACE.pilot_seed(gid, cutoff_dt.isoformat())
        cal = PACE.calibrate(base_table, rules, pace_est["target_team_possessions_per_regulation"], pseed, block_size)
    else:
        cal = {"model": "none", "dur_scale": 1.0, "pace_sigma": 0.0, "note": "uncalibrated (no pace target)"}
    dsc, psg = float(cal["dur_scale"]), float(cal["pace_sigma"])
    start = start or StartState()
    n_blocks = (n_sims + block_size - 1) // block_size
    if epistemic and cs is not None:
        parts = []
        for b in range(n_blocks):
            tb = EST.game_table(cs, home, away, rules.max_possession_s(), rng=epistemic_generator(seed, b), neutral=neutral, ctx=context)
            parts.append(simulate(tb, rules, start, seed, [b], n_sims, block_size, dur_scale=dsc, pace_sigma=psg))
        res = _merge(parts)
    else:
        res = simulate(base_table, rules, start, seed, list(range(n_blocks)), n_sims, block_size, dur_scale=dsc, pace_sigma=psg)
    effective_config = {"contract": SM.CONTRACT, "kernel": "ncaab-machine-kernel-0.1.0", "league": rules.league,
                        "rules_version": rules.rules_version, "rules_status": rules.status, "n_sims": n_sims,
                        "block_size": block_size, "seed": seed, "pace": {k: cal[k] for k in ("model", "dur_scale", "pace_sigma")},
                        "epistemic": epistemic, "coefficients": (cs.fingerprint if cs else "explicit-table"),
                        "home_court": _home_court_terms(cs, home, neutral, context)}
    provenance = {"created_at": now.isoformat(), "classification": classification, "classification_reason": cls_reason,
                  "prediction_cutoff": cutoff_dt.isoformat(), "pit_check": pit,
                  "coefficients": ({"version": cs.version, "season": cs.season, "train_through": cs.train_through,
                                    "status": cs.status, "fingerprint": cs.fingerprint} if cs else base_table.provenance),
                  "pace_estimate": pace_est, "clock_calibration": cal,
                  "effective_config": effective_config, "config_fingerprint": fingerprint(effective_config),
                  "run_identity": fingerprint({**effective_config, "gid": gid, "home": home, "away": away,
                                               "cutoff": cutoff_dt.isoformat(), **({"context": context} if context is not None else {})})}
    game = {"gid": gid, "home": home, "away": away, "date_et": game_date_et, "neutral_court_assumed": bool(neutral)}
    if context is not None:
        game["context"] = {**context, "home_team_effect": ({k: round(v[0], 6) for k, v in (cs.home_team.get(home) or {}).items()} if (cs and cs.home_team) else None)}
    out = SM.build(res, rules, game, provenance, spread_lines, total_lines, epistemic={"enabled": epistemic})
    out["trajectory"] = SM.trajectory(res)
    if return_samples:                                     # evaluation hook (tools/v1/evaluate.py): raw final scores per path
        out["_samples"] = {"home": res.home_final.copy(), "away": res.away_final.copy(), "n_ot": res.n_ot.copy()}
    return out
