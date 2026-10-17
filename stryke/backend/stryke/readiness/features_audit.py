"""Audit of the 24 advanced feature families (mandate section 4): for each registered feature, verify by inspection
and execution that it has a real implementation, documented equation / numerator / denominator / sources / cutoff,
uncertainty and effective-n fields, a quality flag, API representation, dashboard exposure, documentation and test
coverage, plus the chronological validation task (features.validation / readiness ablation) that scores it. The audit
runs the feature on a sample player under a point-in-time scope and records which fields the output carries."""
from __future__ import annotations

import datetime as dt
import importlib
import json
import re
from pathlib import Path

from .. import config
from ..features import registry as R
from ..metrics.scope import Scope
from ..store import db

OUT = config.STATE / "readiness"
AUDIT_VERSION = "feature-audit-1.0.0"
ROOT = Path(__file__).resolve().parents[1]
FRONT = ROOT.parents[1] / "frontend" / "src"
DOCS = ROOT.parents[1] / "docs"
VALIDATION_TASK = {"css": "horizon_selection / next_shot_player", "ure": "usage_redistribution", "uef": "descriptive (no held-out task)", "oei": "fga_distribution", "rsi": "role_change", "uss": "descriptive (surprise score)",
                   "xsv": "shot_make (bundle make model)", "csmr": "shot_make residual", "sdd": "shot_location", "sdd_drift": "descriptive", "sgp": "descriptive (geometry)", "sss": "descriptive",
                   "scev": "team_possession (OREB continuation)", "orrp": "rebound_recovery", "fgi": "foul_trip", "tsm": "turnover", "poe": "team_possession", "tacr": "descriptive",
                   "lie": "descriptive (ridge on/off; no held-out task)", "tsmi": "usage_redistribution", "sce": "descriptive", "psa": "descriptive", "ore": "descriptive (entropy)", "cps": "descriptive"}
FIELD_CHECKS = {"uncertainty": ("lo", "hi", "sd", "ci", "ci90", "ci95", "interval", "shrink_lo", "se", "lo90", "hi90", "band", "credible", "predictive_interval", "sd_epistemic"), "eff_n": ("eff_n", "n", "exposure", "fga", "poss", "trips", "n_boot"), "quality": ("quality",), "version": ("version", "model_version", "bundle")}


def _grep(root: Path, pattern: str, exts=(".py", ".tsx", ".ts", ".md")) -> int:
    n = 0
    rx = re.compile(pattern)
    for p in root.rglob("*"):
        if p.suffix in exts and p.is_file() and "node_modules" not in p.parts and "dist" not in p.parts:
            try:
                n += len(rx.findall(p.read_text(errors="ignore")))
            except OSError:
                pass
    return n


def _has_any(d: dict, keys) -> bool:
    def walk(o, depth=0):
        if depth > 6:
            return False
        if isinstance(o, dict):
            if any(k in o for k in keys):
                return True
            return any(walk(v, depth + 1) for v in o.values())
        if isinstance(o, list):
            return any(walk(v, depth + 1) for v in o[:3])
        return False
    return walk(d)


def run(season: str = "2025-26", stype: str = "regular", as_of: str = "2026-02-01T00:00:00+00:00", persist: bool = True, progress=None) -> dict:
    from ..features import service as FS
    scope = Scope(season=season, stype=stype, as_of=dt.datetime.fromisoformat(as_of), mode="completed_game")
    gw, gp = scope.game_where("g")
    pid = db.q(f"SELECT pg.pid, sum(pg.min) m FROM player_game pg JOIN games g USING (gid) WHERE {gw} GROUP BY 1 ORDER BY m DESC LIMIT 1", gp)[0]["pid"]
    payload = FS.compute(int(pid), scope, use_cache=False, persist=False)
    api_src = (ROOT / "api" / "features.py").read_text()
    tests_src = "\n".join(p.read_text(errors="ignore") for p in (ROOT.parent / "tests").glob("*.py"))
    rows = []
    for f in sorted(R.FEATURES, key=lambda x: x["n"]):
        fid = f["id"]
        impl_ok = False
        try:
            mod, fn = f["impl"].rsplit(".", 1)
            impl_ok = callable(getattr(importlib.import_module(mod), fn))
        except Exception:  # noqa: BLE001
            impl_ok = False
        block = payload.get(fid) if isinstance(payload.get(fid), dict) else None
        computed = block is not None and not block.get("unsupported") and not block.get("error")
        rows.append({"n": f["n"], "id": fid, "name": f["name"], "family": f["family"], "provenance": f.get("provenance"), "impl": f["impl"], "impl_resolves": impl_ok,
                     "equation_documented": bool(f.get("equation")), "numerator": bool(f.get("numerator")), "denominator": bool(f.get("denominator")), "limitations": bool(f.get("limitations")),
                     "computed_on_sample": computed, "sample_reason": (block or {}).get("reason") if block and not computed else None,
                     "uncertainty_field": _has_any(block or {}, FIELD_CHECKS["uncertainty"]) if computed else None, "eff_n_field": _has_any(block or {}, FIELD_CHECKS["eff_n"]) if computed else None,
                     "quality_flag": _has_any(block or {}, FIELD_CHECKS["quality"]) if computed else None, "model_version_field": _has_any(block or {}, FIELD_CHECKS["version"]) if computed else (f.get("provenance") == "observed"),
                     "cutoff_respected": payload.get("scope", {}).get("as_of") == scope.as_of.isoformat(), "api": f'"{fid}"' in api_src or f"/{fid}" in api_src or fid in api_src,
                     "dashboard_refs": _grep(FRONT, rf"\b{fid}\b", (".tsx", ".ts")), "docs_refs": _grep(DOCS, rf"\b{f['abbr']}\b|\b{fid}\b", (".md",)), "tests_refs": len(re.findall(rf"\b{fid}\b", tests_src)),
                     "validation_task": VALIDATION_TASK.get(fid, "none"), "validated_out_of_sample": not VALIDATION_TASK.get(fid, "descriptive").startswith("descriptive")})
    n_ok = sum(1 for r in rows if r["computed_on_sample"])
    res = {"version": AUDIT_VERSION, "sample": {"pid": int(pid), "season": season, "stype": stype, "as_of": as_of, "bundle": payload.get("bundle")}, "n_features": len(rows), "computed_on_sample": n_ok,
           "with_uncertainty": sum(1 for r in rows if r["uncertainty_field"]), "with_eff_n": sum(1 for r in rows if r["eff_n_field"]), "with_quality_flag": sum(1 for r in rows if r["quality_flag"]),
           "validated_out_of_sample": sum(1 for r in rows if r["validated_out_of_sample"]), "descriptive_only": [r["id"] for r in rows if not r["validated_out_of_sample"]], "rows": rows,
           "ran_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
           "note": "descriptive-only features are kept as research statistics and are not promoted as validated predictors; the held-out tasks live in features.validation (per-feature) and readiness.ablation (baselines A–E)"}
    if persist:
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "feature_audit.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def latest() -> dict | None:
    p = OUT / "feature_audit.json"
    return json.loads(p.read_text()) if p.exists() else None
