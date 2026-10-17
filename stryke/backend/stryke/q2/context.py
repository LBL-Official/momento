"""Q2PredictionContext v1.1 (mandate section 15): the versioned MACHINE-facing snapshot at the Q1-ending cutoff.

Layers: observed (Q1 facts and availability groups from availability.snapshot), predictive (rotation forecast,
Q1->Q2 assimilation, event-transition set, benchmark Q2 outcome forecast, per-player usage features), metadata
(requested vs actual cutoff, provenance, feature / model versions, training cutoffs, replay tier, quality status,
snapshot hash). The same builder serves historical replay and live operation (the live archive only changes which
events are admitted). validate() enforces the typed schema, the forbidden-field list, probability normalisation,
exactly-five lineups, minutes reconciliation and cutoff consistency; an oracle tier is rejected."""
from __future__ import annotations

import datetime as dt
import hashlib
import json

from ..metrics import pit
from ..rotation import context as RC
from . import assimilation as QA
from . import benchmarks as QB
from . import features as QF
from . import store as QS
from . import transitions as QT

CONTEXT_VERSION = "q2-context/1.1.0"
FORBIDDEN = tuple(set(RC.FORBIDDEN) | {"q2_home", "q2_away", "half_home", "half_away", "q2_points", "q2_total", "q2_margin_change", "actual", "payload_labels", "q2_path", "first_passage_ordering", "halftime"})
SCHEMA = {
    "schema": str, "gid": str, "context_id": str,
    "observed": {"gid": str, "season": str, "stype": str, "home": str, "away": str, "period": int, "clock": str, "cutoff": str, "q1_score": dict, "q1_subs": list, "q1_minutes": dict, "q1_fouls": dict, "on_court_at_q1_end": dict, "q1_complete": bool, "player_groups": dict,
                 "possession_entitlement": dict, "team_fouls_q1": dict},
    "predictive": {"rotation": dict, "assimilation": dict, "transitions": dict, "q2_outcome_forecast": dict, "player_usage_features": dict},
    "metadata": {"requested_cutoff": (str, type(None)), "actual_latest_observation": (str, type(None)), "source_provenance": list, "feature_versions": dict, "model_versions": dict, "training_cutoffs": dict, "replay_tier": str, "replay_integrity": dict, "data_quality": dict, "snapshot_hash": str, "generated_at": str},
}


def _possession_entitlement(gid: str, snap: dict) -> dict:
    """Who has the ball at Q2 12:00: the NBA alternates the jump-ball possession arrow; the feed's `possession` field on
    the first Q2 event is the observation. Before that event exists (live, exactly at the buzzer) it is unresolved."""
    from ..store import db
    r = db.q("SELECT possession FROM events WHERE gid = ? AND period = 2 AND possession IS NOT NULL ORDER BY elapsed_s, order_number LIMIT 1", [gid])
    # the first Q2 event is after the cutoff (it IS Q2): we may not read it. Use the Q1 jump-ball rule instead: the team that
    # lost the opening tip gets the Q2 ball (arrow). Opening jump ball winner from Q1 events (cutoff-eligible).
    jb = db.q("SELECT team, pid, description FROM events WHERE gid = ? AND period = 1 AND action_type = 'jumpball' ORDER BY elapsed_s, order_number LIMIT 1", [gid])
    if jb and jb[0]["team"]:
        other = snap["away"] if jb[0]["team"] == snap["home"] else snap["home"]
        return {"team": other, "p": 0.9, "basis": "possession arrow: the team that lost the opening jump ball (Q1 event) starts Q2", "resolved": True, "uncertainty_note": "0.1 reserved for feed attribution ambiguity of the jump-ball team"}
    return {"team": None, "p": None, "basis": "no opening jump-ball event with a team in the Q1 feed", "resolved": False}


def _team_fouls_q1(snap: dict) -> dict:
    q1 = snap.get("q1") or {}
    out = {snap["home"]: 0, snap["away"]: 0}
    teams = {}
    for team, groups in (snap.get("players") or {}).items():
        for g, members in groups.items():
            for m in members:
                teams[m["pid"]] = team
    for pid, n in (q1.get("fouls") or {}).items():
        t = teams.get(int(pid))
        if t in out:
            out[t] += n
    return {"fouls_by_team": out, "note": "Q1 team fouls carry no bonus into Q2 (team fouls reset per period); shown for foul-trouble context"}


def build(gid: str, cutoff: dt.datetime | None = None, model_id: str | None = None, with_features: bool = True, with_transitions: bool = True, bench_models: dict | None = None, assim_model: dict | None = None) -> dict:
    base = RC.build(gid, cutoff=cutoff, model_id=model_id, with_features=with_features)
    if base.get("unsupported"):
        return {"schema": CONTEXT_VERSION, "gid": gid, "unsupported": True, "reason": base.get("reason")}
    obs = dict(base["observed"]); pred = dict(base["predictive"]); prov = base["provenance"]
    snap_cut = dt.datetime.fromisoformat(obs["cutoff"])
    # observed additions
    from ..availability import snapshot as SN
    snap = SN.build(gid, "q1_end", cutoff=snap_cut, persist=False)
    obs["possession_entitlement"] = _possession_entitlement(gid, snap)
    obs["team_fouls_q1"] = _team_fouls_q1(snap)
    obs["source_quality"] = {"tier": snap["tier"], "limitations": snap["limitations"], "q1_events": (snap.get("q1") or {}).get("n_events")}
    # predictive: assimilation (team + player), transitions, outcome forecast
    rows = QF.game_rows(gids=[gid])
    g = rows[0] if rows else None
    predictive = {"rotation": pred.get("rotation"), "rotation_model_id": pred.get("rotation_model_id"), "player_usage_features": pred.get("player_usage_features") or {}}
    pm = QA.player_model()
    assim = {"team": None, "player": {}, "version": QA.ASSIM_VERSION, "player_model_k": pm.get("k")}
    if g is not None and assim_model is not None:
        try:
            assim["team"] = QA.apply_team(assim_model, g)
        except Exception as e:  # noqa: BLE001
            assim["team_error"] = f"{type(e).__name__}: {e}"
    elif g is not None:
        assim["team_note"] = "team-level assimilation needs an in-process fitted model (acceptance run); features present"
    if g is not None:
        for team in (snap["home"], snap["away"]):
            for grp in ("A_confirmed_q1_participant", "B_confirmed_eligible_unused"):
                for m in snap["players"][team].get(grp, [])[:12]:
                    try:
                        assim["player"][str(m["pid"])] = QA.player_view(pm, gid, m["pid"])
                    except Exception as e:  # noqa: BLE001
                        assim["player"][str(m["pid"])] = {"error": f"{type(e).__name__}: {e}"}
        assim["q1_evidence_features"] = {snap["home"]: {k: g["home"].get(k) for k in QA.EVIDENCE if not k.startswith("opp_")}, snap["away"]: {k: g["away"].get(k) for k in QA.EVIDENCE if not k.startswith("opp_")}}
    predictive["assimilation"] = assim
    if with_transitions:
        rot = pred.get("rotation") or {}
        def top_five(team):
            f = rot.get(team) or {}
            L = (f.get("q2_opening_lineups") or [{}])[0]
            return L.get("pids")
        sd = ((obs.get("q1_score") or {}).get("home") or 0) - ((obs.get("q1_score") or {}).get("away") or 0)
        predictive["transitions"] = QT.build(gid, top_five(snap["home"]), top_five(snap["away"]), cutoff=snap_cut, score_diff_home=sd)
    else:
        predictive["transitions"] = {"skipped": True}
    if g is not None and bench_models:
        fc = {name: jm.predict_game(g) for name, jm in bench_models.items()}
        predictive["q2_outcome_forecast"] = {"models": fc, "note": "joint Gaussian (home, away) Q2 points; sd and rho from training residuals of earlier seasons", "version": QB.BENCH_VERSION}
    else:
        predictive["q2_outcome_forecast"] = {"models": {}, "note": "no in-process benchmark models supplied (served from the acceptance run's frozen q2_forecasts when present)", "version": QB.BENCH_VERSION, "frozen": _frozen_forecasts(gid)}
    actual_latest = None
    try:
        from ..store import db
        r = db.q("SELECT max(try_cast(time_actual AS TIMESTAMPTZ)) t FROM events WHERE gid = ? AND period = 1", [gid])
        actual_latest = r[0]["t"].isoformat() if r and r[0]["t"] else None
    except Exception:  # noqa: BLE001
        pass
    metadata = {"requested_cutoff": cutoff.isoformat() if cutoff else None, "actual_latest_observation": actual_latest, "cutoff_used": obs["cutoff"],
                "source_provenance": list(prov.get("sources") or []), "excluded": prov.get("excluded"),
                "feature_versions": {"rotation_features": prov.get("feature_version"), "q2_features": QF.FEATURE_VERSION, "assimilation": QA.ASSIM_VERSION, "transitions": QT.TRANSITIONS_VERSION, "snapshot": SN.SNAPSHOT_VERSION},
                "model_versions": {"rotation_model_id": prov.get("rotation_model_id"), "bundle_id": ((predictive.get("transitions") or {}).get("bundle") or {}).get("bundle_id"), "benchmarks": QB.BENCH_VERSION},
                "training_cutoffs": {"rotation_train_through": prov.get("rotation_train_through"), "bundle_train_through": ((predictive.get("transitions") or {}).get("bundle") or {}).get("train_through")},
                "replay_tier": prov.get("tier"), "replay_integrity": prov.get("replay_integrity") or pit.describe("reconstructed_intragame", snap_cut),
                "data_quality": {"limitations": prov.get("limitations"), "q1_complete": obs.get("q1_complete"), "knowledge": (g or {}).get("home_knowledge")},
                "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    ctx = {"schema": CONTEXT_VERSION, "gid": gid, "observed": obs, "predictive": predictive, "metadata": metadata}
    h = hashlib.sha256(json.dumps({"observed": obs, "predictive": {k: v for k, v in predictive.items() if k != "transitions"}, "versions": metadata["feature_versions"], "models": metadata["model_versions"]}, sort_keys=True, default=str).encode()).hexdigest()[:24]
    metadata["snapshot_hash"] = h; ctx["context_id"] = h
    ctx["validation"] = validate(ctx)
    return ctx


def _frozen_forecasts(gid: str) -> list[dict]:
    try:
        return QS.q("SELECT run_id, model, mu_home, mu_away, sd_home, sd_away, rho, train_through, tier FROM q2_forecasts WHERE gid = ? ORDER BY created_at DESC LIMIT 14", [gid])
    except Exception:  # noqa: BLE001
        return []


def _check_type(path, val, spec, problems):
    if isinstance(spec, dict):
        if not isinstance(val, dict):
            problems.append(f"{path}: expected object"); return
        for k, sub in spec.items():
            if k not in val:
                problems.append(f"{path}/{k}: missing")
            else:
                _check_type(f"{path}/{k}", val[k], sub, problems)
    else:
        types = spec if isinstance(spec, tuple) else (spec,)
        if not isinstance(val, types):
            problems.append(f"{path}: expected {'/'.join(t.__name__ for t in types)}, got {type(val).__name__}")


def validate(ctx: dict) -> dict:
    problems = []
    if ctx.get("unsupported"):
        return {"valid": False, "problems": ["unsupported context"], "schema": CONTEXT_VERSION}
    _check_type("", ctx, {k: v for k, v in SCHEMA.items()}, problems)
    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in FORBIDDEN:
                    problems.append(f"forbidden future field {path}/{k}")
                walk(v, f"{path}/{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o[:40]):
                walk(v, f"{path}[{i}]")
    walk({k: v for k, v in ctx.items() if k != "validation"})
    md = ctx.get("metadata") or {}
    if md.get("replay_tier") == "oracle":
        problems.append("oracle tier cannot be served to MACHINE")
    base = RC.validate({"provenance": {"tier": md.get("replay_tier")}, "predictive": {"rotation": (ctx.get("predictive") or {}).get("rotation")}})
    problems += [p for p in base["problems"] if "oracle" not in p]
    tv = ((ctx.get("predictive") or {}).get("transitions") or {}).get("validation")
    if tv and not tv.get("valid"):
        problems += [f"transitions: {p}" for p in tv["problems"][:5]]
    obs = ctx.get("observed") or {}
    if obs.get("cutoff") and md.get("cutoff_used") and obs["cutoff"] != md["cutoff_used"]:
        problems.append("observed cutoff differs from metadata cutoff")
    if md.get("actual_latest_observation") and obs.get("cutoff"):
        try:
            if dt.datetime.fromisoformat(md["actual_latest_observation"]) > dt.datetime.fromisoformat(obs["cutoff"]):
                problems.append("latest Q1 observation is after the cutoff (events admitted past the cutoff)")
        except ValueError:
            pass
    return {"valid": not problems, "problems": problems[:30], "schema": CONTEXT_VERSION}


def schema_doc() -> dict:
    def render(spec):
        if isinstance(spec, dict):
            return {k: render(v) for k, v in spec.items()}
        return "/".join(t.__name__ for t in (spec if isinstance(spec, tuple) else (spec,)))
    return {"schema": CONTEXT_VERSION, "typed_fields": render(SCHEMA), "forbidden_fields": sorted(FORBIDDEN), "invariants": ["opening lineups have exactly five players and probabilities sum to <= 1", "expected Q2 minutes sum to 60 per team", "every transition distribution sums to 1", "no field from Q2 onward of the game", "oracle tier rejected", "hash covers observed + predictive + versions"],
            "same_builder_live_and_replay": True, "compatibility": "additive fields bump the minor version; removals / renames bump the major version"}
