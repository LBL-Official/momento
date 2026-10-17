"""Q2 research tables (DuckDB, additive, single writer = the running API or an offline CLI job).

  q2_path_events   one row per Q2 event of a final game: full event order, score before/after, on-court fives,
                   possession, time since the previous event, feed wallclock, reconstruction quality  (FUTURE LABELS)
  q2_path_summary  one row per game: Q1-ending state and Q2 outcome summary                              (FUTURE LABELS)
  q2_path_labels   one row per game: descriptive path labels (section 11)                                (FUTURE LABELS)
  q2_features      one row per game x team: the cutoff-eligible Q2 12:00 feature frame                   (PREDICTIVE)
  q2_forecasts     frozen benchmark forecasts per game x model x run                                      (PREDICTIVE)
  q2_evaluation    scored metrics per run / model / slice                                                 (EVIDENCE)

Access rule: the three FUTURE LABEL tables are read only through `labels_access()`, which returns an
EvaluationAccess token that every reader must present. Predictive code (features, assimilation, transitions,
context, rotation, availability) never imports this module's label readers; tests/test_machine_readiness.py greps
for it. A join between q2_features and a label table is therefore an explicit evaluation step, never an accident."""
from __future__ import annotations

import datetime as dt
import json
import threading

from ..store import db

TABLES = {
    "q2_path_events": [("gid", "VARCHAR"), ("seq", "INTEGER"), ("action_number", "INTEGER"), ("order_number", "INTEGER"), ("clock_s", "DOUBLE"), ("elapsed_q2_s", "DOUBLE"),
                       ("dt_prev_s", "DOUBLE"), ("team", "VARCHAR"), ("pid", "BIGINT"), ("action_type", "VARCHAR"), ("sub_type", "VARCHAR"), ("descriptor", "VARCHAR"), ("shot_result", "VARCHAR"),
                       ("score_home_before", "INTEGER"), ("score_away_before", "INTEGER"), ("score_home_after", "INTEGER"), ("score_away_after", "INTEGER"), ("margin_after", "INTEGER"),
                       ("possession", "VARCHAR"), ("home_lineup", "VARCHAR"), ("away_lineup", "VARCHAR"), ("home_n", "INTEGER"), ("away_n", "INTEGER"), ("seg_idx", "INTEGER"), ("poss_idx", "INTEGER"),
                       ("is_sub", "BOOLEAN"), ("lineup_changed", "BOOLEAN"), ("time_actual", "VARCHAR"), ("quality", "VARCHAR"), ("dataset_version", "VARCHAR")],
    "q2_path_summary": [("gid", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("date", "DATE"), ("home", "VARCHAR"), ("away", "VARCHAR"), ("q1_home", "INTEGER"), ("q1_away", "INTEGER"),
                        ("q2_home", "INTEGER"), ("q2_away", "INTEGER"), ("half_home", "INTEGER"), ("half_away", "INTEGER"), ("n_events", "INTEGER"), ("n_subs", "INTEGER"), ("n_poss_home", "INTEGER"), ("n_poss_away", "INTEGER"),
                        ("n_segments", "INTEGER"), ("non5_segments", "INTEGER"), ("clock_monotonic", "BOOLEAN"), ("score_steps_valid", "BOOLEAN"), ("q2_pts_vs_box", "INTEGER"), ("quality", "VARCHAR"),
                        ("source_pbp", "VARCHAR"), ("engine_version", "VARCHAR"), ("dataset_version", "VARCHAR"), ("built_at", "TIMESTAMPTZ")],
    "q2_path_labels": [("gid", "VARCHAR"), ("label_version", "VARCHAR"), ("payload", "VARCHAR"), ("built_at", "TIMESTAMPTZ")],
    "q2_features": [("gid", "VARCHAR"), ("team", "VARCHAR"), ("is_home", "BOOLEAN"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("date", "DATE"), ("feature_version", "VARCHAR"), ("payload", "VARCHAR"), ("built_at", "TIMESTAMPTZ")],
    "q2_forecasts": [("run_id", "VARCHAR"), ("gid", "VARCHAR"), ("model", "VARCHAR"), ("mu_home", "DOUBLE"), ("mu_away", "DOUBLE"), ("sd_home", "DOUBLE"), ("sd_away", "DOUBLE"), ("rho", "DOUBLE"),
                     ("train_through", "VARCHAR"), ("tier", "VARCHAR"), ("payload", "VARCHAR"), ("created_at", "TIMESTAMPTZ")],
    "q2_evaluation": [("run_id", "VARCHAR"), ("kind", "VARCHAR"), ("model", "VARCHAR"), ("slice_key", "VARCHAR"), ("slice_value", "VARCHAR"), ("metric", "VARCHAR"), ("value", "DOUBLE"), ("ci_lo", "DOUBLE"), ("ci_hi", "DOUBLE"),
                      ("n", "INTEGER"), ("details", "VARCHAR"), ("ran_at", "TIMESTAMPTZ"), ("version", "VARCHAR")],
}
LABEL_TABLES = ("q2_path_events", "q2_path_summary", "q2_path_labels")
_ready = False
_lock = threading.RLock()


class EvaluationAccess:
    """Token proving the caller is an evaluation / label step. Created only by labels_access()."""
    __slots__ = ("reason", "at")

    def __init__(self, reason: str):
        self.reason = reason
        self.at = dt.datetime.now(dt.timezone.utc)


def labels_access(reason: str) -> EvaluationAccess:
    if not reason or len(reason) < 8:
        raise PermissionError("future-label access needs an explicit reason (>= 8 chars)")
    return EvaluationAccess(reason)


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


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def insert_rows(table: str, rows: list[dict]) -> int:
    if not rows:
        return 0
    ensure()
    cols = [n for n, _ in TABLES[table]]
    with db._lock:
        db.connect().executemany(f"INSERT INTO {table} ({', '.join(f'\"{n}\"' for n in cols)}) VALUES ({', '.join('?' * len(cols))})", [[r.get(n) for n in cols] for r in rows])
    return len(rows)


def delete_where(table: str, where: str, params: list) -> None:
    ensure()
    with db._lock:
        db.connect().execute(f"DELETE FROM {table} WHERE {where}", params)


def q(sql: str, params=None) -> list[dict]:
    ensure()
    return db.q(sql, params)


def q_labels(access: EvaluationAccess, sql: str, params=None) -> list[dict]:
    """The only sanctioned read path for the label tables."""
    if not isinstance(access, EvaluationAccess):
        raise PermissionError("future-label tables require an EvaluationAccess token (q2.store.labels_access)")
    return q(sql, params)


def counts() -> dict:
    ensure()
    return {t: db.q(f"SELECT count(*) n FROM {t}")[0]["n"] for t in TABLES}


def dumps(o) -> str:
    return json.dumps(o, sort_keys=True, default=str, separators=(",", ":"))
