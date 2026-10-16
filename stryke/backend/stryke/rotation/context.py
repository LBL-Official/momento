"""Q2PredictionContext — the versioned MACHINE-facing snapshot at Q2 12:00: immutable observed state (Q1), predictive
state (rotation forecasts + conditional player features from the feature engine), provenance. A validator rejects any
context carrying realized-future fields or an oracle tier. Served identically in live and historical replay modes."""
from __future__ import annotations

import datetime as dt
import hashlib
import json

from ..metrics import pit
from ..metrics.scope import Scope
from . import training as RT
from ..availability import snapshot as SN

CONTEXT_VERSION = "q2-context/1.0.0"
FORBIDDEN = SN.FORBIDDEN_SNAPSHOT_FIELDS + ("actual_q2_open_lineup", "y_enter", "y_q2_min", "y_opener", "baselines_eval", "realized")


def build(gid: str, cutoff: dt.datetime | None = None, model_id: str | None = None, with_features: bool = True) -> dict:
    fc = RT.forecast_game(gid, cutoff=cutoff, model_id=model_id, persist=True, include_baselines=False)
    if fc.get("unsupported") and "snapshot" not in fc:
        return {"schema": CONTEXT_VERSION, "gid": gid, "unsupported": True, "reason": fc.get("reason")}
    snap = fc["snapshot"]
    cut = dt.datetime.fromisoformat(snap["cutoff"])
    q1 = snap["q1"] or {}
    observed = {"gid": gid, "season": snap["season"], "stype": snap["stype"], "home": snap["home"], "away": snap["away"], "tip": snap["tip"], "period": 2, "clock": "12:00", "cutoff": snap["cutoff"],
                "q1_score": q1.get("score"), "q1_subs": q1.get("subs"), "q1_minutes": q1.get("minutes"), "q1_fouls": {str(k): v for k, v in (q1.get("fouls") or {}).items()},
                "on_court_at_q1_end": q1.get("on_court_at_horizon"), "q1_complete": q1.get("complete"), "player_groups": snap["players"], "injury_report_rows_before_cutoff": snap["injury_report_rows_before_cutoff"],
                "q2_opening_lineup_known": False, "note": "the Q2-opening five is a prediction unless a confirmed observation arrives before the cutoff (never from the first Q2 event)"}
    predictive = {"rotation": {t: v.get("forecast") for t, v in fc["teams"].items()}, "rotation_model_id": fc.get("model_id"), "unsupported": fc.get("unsupported"), "reason": fc.get("reason")}
    if with_features:
        try:
            from ..features import contract as FC
            sc = Scope(season=snap["season"], stype=snap["stype"], as_of=cut, mode="completed_game")
            feats = {}
            for team in (snap["home"], snap["away"]):
                for grp in ("A_confirmed_q1_participant", "B_confirmed_eligible_unused", "C_plausible_unconfirmed"):
                    for m in snap["players"][team].get(grp, [])[:14]:
                        feats[str(m["pid"])] = FC.player_usage_distribution(m["pid"], sc)
            predictive["player_usage_features"] = feats
            predictive["features_note"] = "per-player terminal-event distributions and shot shares from the feature engine under the same cutoff (bundle trained before it); null when no eligible bundle"
        except Exception as e:  # noqa: BLE001
            predictive["features_error"] = f"{type(e).__name__}: {e}"
    provenance = {"snapshot_id": snap["snapshot_id"], "tier": snap["tier"], "mode": snap["mode"], "limitations": snap["limitations"], "sources": snap["sources"], "excluded": snap["excluded"], "feature_version": fc.get("feature_version"),
                  "rotation_model_id": fc.get("model_id"), "rotation_train_through": (fc["teams"].get(snap["home"], {}).get("forecast") or {}).get("train_through"), "replay_integrity": pit.describe(snap["mode"], cut),
                  "generated_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    ctx = {"schema": CONTEXT_VERSION, "gid": gid, "observed": observed, "predictive": predictive, "provenance": provenance}
    ctx["context_id"] = hashlib.sha1(json.dumps({k: v for k, v in ctx.items() if k != "provenance"}, sort_keys=True, default=str).encode()).hexdigest()[:16]
    ctx["validation"] = validate(ctx)
    return ctx


def validate(ctx: dict) -> dict:
    problems = []
    def walk(o, path=""):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in FORBIDDEN:
                    problems.append(f"forbidden future field {path}/{k}")
                walk(v, f"{path}/{k}")
        elif isinstance(o, list):
            for i, v in enumerate(o[:40]):
                walk(v, f"{path}[{i}]")
    walk(ctx)
    if (ctx.get("provenance") or {}).get("tier") == "oracle":
        problems.append("oracle tier cannot be served to MACHINE")
    for team, f in ((ctx.get("predictive") or {}).get("rotation") or {}).items():
        if not f:
            continue
        for L in f.get("q2_opening_lineups", []):
            if len(L["pids"]) != 5:
                problems.append(f"{team}: opening lineup with {len(L['pids'])} players")
        s = sum(L["p"] for L in f.get("q2_opening_lineups", []))
        if s > 1.0001:
            problems.append(f"{team}: opening lineup probabilities sum to {s:.3f}")
        if abs(f.get("sum_expected_minutes", 60) - 60) > 0.5:
            problems.append(f"{team}: expected Q2 minutes sum {f.get('sum_expected_minutes')} ≠ 60")
        for p in f.get("players", []):
            if not (0 <= p["p_enter_q2"] <= 1 and 0 <= p["p_open_q2"] <= 1 and 0 <= p["expected_q2_minutes"] <= 12):
                problems.append(f"{team}: out-of-range forecast for {p['pid']}")
    return {"valid": not problems, "problems": problems, "schema": CONTEXT_VERSION}
