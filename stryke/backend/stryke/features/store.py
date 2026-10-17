"""Feature store: materialized as-of feature records (one row per feature × subject × context × cutoff with
numerator, denominator, raw / shrunk / adjusted estimates, interval, effective n, quality, model version and
lineage), validation results, discovered features and the player feature bundle cache. DuckDB tables created
additively; the running API is the single writer."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
import time

from .. import config
from ..metrics.scope import Scope
from ..store import db
from . import registry as R

TABLES = {
    "feature_estimates": [("feature_id", "VARCHAR"), ("feature_version", "VARCHAR"), ("subject_type", "VARCHAR"), ("subject_id", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"),
                          ("as_of", "TIMESTAMPTZ"), ("mode", "VARCHAR"), ("context", "VARCHAR"), ("unit", "VARCHAR"), ("numerator", "DOUBLE"), ("denominator", "DOUBLE"),
                          ("estimate", "DOUBLE"), ("raw", "DOUBLE"), ("shrunk", "DOUBLE"), ("adjusted", "DOUBLE"), ("lo", "DOUBLE"), ("hi", "DOUBLE"), ("eff_n", "DOUBLE"),
                          ("quality", "VARCHAR"), ("model_version", "VARCHAR"), ("bundle_id", "VARCHAR"), ("max_eligible_observation", "VARCHAR"), ("computed_at", "TIMESTAMPTZ"), ("fingerprint", "VARCHAR")],
    "feature_validation": [("task", "VARCHAR"), ("feature_id", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("split", "VARCHAR"), ("metric", "VARCHAR"), ("model", "DOUBLE"), ("baseline", "DOUBLE"),
                           ("delta", "DOUBLE"), ("ci_lo", "DOUBLE"), ("ci_hi", "DOUBLE"), ("n", "INTEGER"), ("details", "VARCHAR"), ("ran_at", "TIMESTAMPTZ"), ("version", "VARCHAR")],
    "discovered_features": [("discovery_id", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("subject_id", "VARCHAR"), ("candidate", "VARCHAR"), ("label", "VARCHAR"), ("target", "VARCHAR"),
                            ("p_value", "DOUBLE"), ("bh_pass", "BOOLEAN"), ("heldout_gain", "DOUBLE"), ("n_test", "INTEGER"), ("retained", "BOOLEAN"), ("definition", "VARCHAR"), ("found_at", "TIMESTAMPTZ"), ("version", "VARCHAR")],
    "feature_bundles": [("key", "VARCHAR"), ("pid", "BIGINT"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("as_of", "VARCHAR"), ("mode", "VARCHAR"), ("version", "VARCHAR"), ("payload", "VARCHAR"), ("computed_at", "TIMESTAMPTZ"), ("seconds", "DOUBLE")],
}
_lock = threading.RLock()
_ready = False


def ensure() -> None:
    global _ready
    if _ready:
        return
    c = db.connect()
    with db._lock:
        for t, cols in TABLES.items():
            c.execute(f"CREATE TABLE IF NOT EXISTS {t} ({', '.join(f'\"{n}\" {ty}' for n, ty in cols)})")
            have = {r[1] for r in c.execute(f"PRAGMA table_info('{t}')").fetchall()}
            for n, ty in cols:
                if n not in have:
                    c.execute(f'ALTER TABLE {t} ADD COLUMN "{n}" {ty}')
    _ready = True


def _now():
    return dt.datetime.now(dt.timezone.utc)


def fingerprint(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def record(feature_id: str, subject_type: str, subject_id, scope: Scope, context: dict | None, est: dict, unit: str | None = None, bundle: dict | None = None) -> None:
    """Persist one feature estimate row (est keys: numerator, denominator, estimate, raw, shrunk, adjusted, lo, hi, eff_n, quality)."""
    ensure()
    meta = (bundle or {}).get("meta") or {}
    row = [feature_id, R.FEATURE_VERSION, subject_type, str(subject_id), scope.season, scope.stype, scope.as_of, scope.mode, json.dumps(context or {}, sort_keys=True, default=str),
           unit or R.BY_ID.get(feature_id, {}).get("unit"), est.get("numerator"), est.get("denominator"), est.get("estimate"), est.get("raw"), est.get("shrunk"), est.get("adjusted"), est.get("lo"), est.get("hi"),
           est.get("eff_n"), est.get("quality"), meta.get("model_version"), meta.get("bundle_id"), str((meta.get("lineage") or {}).get("max_eligible_observation")), _now(), fingerprint(est)]
    with db._lock:
        c = db.connect()
        c.execute("DELETE FROM feature_estimates WHERE feature_id = ? AND subject_type = ? AND subject_id = ? AND season = ? AND stype = ? AND coalesce(CAST(as_of AS VARCHAR), '') = coalesce(CAST(? AS VARCHAR), '') AND mode = ? AND context = ?",
                  [feature_id, subject_type, str(subject_id), scope.season, scope.stype, scope.as_of, scope.mode, row[8]])
        c.execute(f"INSERT INTO feature_estimates VALUES ({', '.join('?' * len(row))})", row)


def query(feature_id: str | None = None, subject_id=None, season: str | None = None, stype: str | None = None, limit: int = 500) -> list[dict]:
    ensure()
    w, p = ["TRUE"], []
    if feature_id:
        w.append("feature_id = ?"); p.append(feature_id)
    if subject_id is not None:
        w.append("subject_id = ?"); p.append(str(subject_id))
    if season:
        w.append("season = ?"); p.append(season)
    if stype:
        w.append("stype = ?"); p.append(stype)
    return db.q(f"SELECT * FROM feature_estimates WHERE {' AND '.join(w)} ORDER BY computed_at DESC LIMIT ?", p + [limit])


def record_validation(task: str, feature_id: str | None, scope: Scope, split: str, metric: str, model: float | None, baseline: float | None, n: int, details: dict | None = None, ci: tuple | None = None) -> None:
    ensure()
    row = [task, feature_id, scope.season, scope.stype, split, metric, model, baseline, (model - baseline) if (model is not None and baseline is not None) else None,
           ci[0] if ci else None, ci[1] if ci else None, n, json.dumps(details or {}, default=str), _now(), R.FEATURE_VERSION]
    with db._lock:
        db.connect().execute(f"INSERT INTO feature_validation VALUES ({', '.join('?' * len(row))})", row)


def validations(season: str | None = None, task: str | None = None) -> list[dict]:
    ensure()
    w, p = ["TRUE"], []
    if season:
        w.append("season = ?"); p.append(season)
    if task:
        w.append("task = ?"); p.append(task)
    return db.q(f"SELECT * FROM feature_validation WHERE {' AND '.join(w)} ORDER BY ran_at DESC, task", p)


def record_discoveries(scope: Scope, subject_id, screen: dict) -> int:
    ensure()
    n = 0
    with db._lock:
        c = db.connect()
        c.execute("DELETE FROM discovered_features WHERE season = ? AND stype = ? AND subject_id = ?", [scope.season, scope.stype, str(subject_id)])
        for cnd in screen.get("candidates", []):
            did = f"{cnd['candidate']}:{subject_id}:{cnd.get('teammate') or ''}"
            row = [did, scope.season, scope.stype, str(subject_id), cnd["candidate"], cnd["label"], cnd["target"], cnd["p"], cnd["bh_pass"], cnd["heldout_gain_nats_per_trial"], cnd["n_test"], cnd["retained"],
                   json.dumps({"strata": cnd["strata"], "train_cutoff_date": cnd["train_cutoff_date"], "method": screen.get("method")}, default=str), _now(), R.FEATURE_VERSION]
            c.execute(f"INSERT INTO discovered_features VALUES ({', '.join('?' * len(row))})", row); n += 1
    return n


def discoveries(season: str | None = None, retained_only: bool = False, limit: int = 200) -> list[dict]:
    ensure()
    w, p = ["TRUE"], []
    if season:
        w.append("season = ?"); p.append(season)
    if retained_only:
        w.append("retained")
    return db.q(f"SELECT * FROM discovered_features WHERE {' AND '.join(w)} ORDER BY retained DESC, p_value LIMIT ?", p + [limit])


# ------------------------------------------------------------------ player bundle cache (full Advanced Stats payload)
def bundle_key(pid: int, scope: Scope, extra: str = "") -> str:
    return f"{pid}|{scope.season}|{scope.stype}|{scope.as_of.isoformat() if scope.as_of else ''}|{scope.mode}|{scope.last_n or ''}|{extra}|{R.FEATURE_VERSION}|q={scope.quality or ''}"


def cached_bundle(key: str, max_age_s: float = 6 * 3600) -> dict | None:
    ensure()
    rows = db.q("SELECT payload, computed_at FROM feature_bundles WHERE key = ?", [key])
    if not rows:
        return None
    age = (_now() - rows[0]["computed_at"]).total_seconds() if rows[0]["computed_at"] else 1e9
    if age > max_age_s:
        return None
    return json.loads(rows[0]["payload"])


def put_bundle(key: str, pid: int, scope: Scope, payload: dict, seconds: float) -> None:
    ensure()
    with db._lock:
        c = db.connect()
        c.execute("DELETE FROM feature_bundles WHERE key = ?", [key])
        c.execute("INSERT INTO feature_bundles VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [key, pid, scope.season, scope.stype, scope.as_of.isoformat() if scope.as_of else None, scope.mode, R.FEATURE_VERSION, json.dumps(payload, default=str), _now(), seconds])


def invalidate_bundles(season: str | None = None) -> int:
    ensure()
    with db._lock:
        c = db.connect()
        n = c.execute("SELECT count(*) FROM feature_bundles" + (" WHERE season = ?" if season else ""), [season] if season else []).fetchone()[0]
        c.execute("DELETE FROM feature_bundles" + (" WHERE season = ?" if season else ""), [season] if season else [])
    return int(n)


def metrics() -> dict:
    ensure()
    out = {}
    for t in TABLES:
        out[t] = db.q(f"SELECT count(*) n FROM {t}")[0]["n"]
    out["bundle_seconds_mean"] = (db.q("SELECT avg(seconds) s FROM feature_bundles")[0]["s"])
    return out
