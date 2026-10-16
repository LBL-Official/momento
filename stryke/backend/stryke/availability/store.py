"""Bitemporal availability tables (additive, DuckDB, single writer = the running API):

  injury_source_observations   one row per (report slot, player, game): the official NBA injury report as published
  injury_report_files          one row per fetched PDF (url, hash, slot publication time ET, first observed, parse stats)
  player_availability_history  event-sourced status changes derived from successive reports (knowledge-time ordered)
  live_box_snapshots           archived liveData box-score player rows with receipt time (live operation only)
  live_pbp_archive             archived liveData play-by-play responses with receipt time (live operation only)
  rotation_forecasts_asof      frozen rotation forecasts (Q2 context) per game × cutoff × model version × replay tier
  rotation_labels              realized post-cutoff rotation facts (training labels / evaluation only; never joined
                               into feature tables — enforced by tests)
  rotation_validation          walk-forward metrics per model / baseline
  replay_manifests             per snapshot: sources, observation ids, cutoff, tier, limitations
"""
from __future__ import annotations

import datetime as dt
import json
import threading

from ..store import db

TABLES = {
    "injury_report_files": [("url", "VARCHAR"), ("file_hash", "VARCHAR"), ("slot_et", "TIMESTAMPTZ"), ("report_date", "DATE"), ("first_observed", "TIMESTAMPTZ"), ("ingested_at", "TIMESTAMPTZ"),
                            ("n_rows", "INTEGER"), ("n_games", "INTEGER"), ("parse_ok", "BOOLEAN"), ("parse_note", "VARCHAR"), ("raw_path", "VARCHAR"), ("bytes", "INTEGER")],
    "injury_source_observations": [("obs_id", "VARCHAR"), ("url", "VARCHAR"), ("slot_et", "TIMESTAMPTZ"), ("report_date", "DATE"), ("game_date", "DATE"), ("game_time_et", "VARCHAR"), ("matchup", "VARCHAR"),
                                   ("team_label", "VARCHAR"), ("team", "VARCHAR"), ("gid", "VARCHAR"), ("player_name", "VARCHAR"), ("pid", "BIGINT"), ("status_raw", "VARCHAR"), ("status", "VARCHAR"),
                                   ("reason_raw", "VARCHAR"), ("reason_category", "VARCHAR"), ("body_part", "VARCHAR"), ("official", "BOOLEAN"), ("first_observed", "TIMESTAMPTZ"), ("ingested_at", "TIMESTAMPTZ"),
                                   ("publication_time_source", "VARCHAR"), ("match_confidence", "DOUBLE")],
    "player_availability_history": [("gid", "VARCHAR"), ("pid", "BIGINT"), ("team", "VARCHAR"), ("known_at", "TIMESTAMPTZ"), ("status", "VARCHAR"), ("status_raw", "VARCHAR"), ("reason_raw", "VARCHAR"),
                                    ("prev_status", "VARCHAR"), ("source", "VARCHAR"), ("obs_id", "VARCHAR"), ("tier", "VARCHAR")],
    "live_box_snapshots": [("gid", "VARCHAR"), ("received_at", "TIMESTAMPTZ"), ("game_status", "INTEGER"), ("period", "INTEGER"), ("game_clock", "VARCHAR"), ("pid", "BIGINT"), ("team", "VARCHAR"), ("status", "VARCHAR"),
                           ("not_playing_reason", "VARCHAR"), ("not_playing_description", "VARCHAR"), ("starter", "BOOLEAN"), ("oncourt", "BOOLEAN"), ("played", "BOOLEAN"), ("minutes", "VARCHAR"), ("snapshot_hash", "VARCHAR")],
    "live_pbp_archive": [("gid", "VARCHAR"), ("received_at", "TIMESTAMPTZ"), ("n_actions", "INTEGER"), ("last_action_number", "INTEGER"), ("last_time_actual", "VARCHAR"), ("period", "INTEGER"), ("clock", "VARCHAR"), ("raw_path", "VARCHAR"), ("content_hash", "VARCHAR")],
    "rotation_forecasts_asof": [("forecast_id", "VARCHAR"), ("gid", "VARCHAR"), ("team", "VARCHAR"), ("cutoff", "TIMESTAMPTZ"), ("cutoff_kind", "VARCHAR"), ("tier", "VARCHAR"), ("mode", "VARCHAR"), ("model_version", "VARCHAR"),
                                ("feature_version", "VARCHAR"), ("train_through", "VARCHAR"), ("payload", "VARCHAR"), ("snapshot_id", "VARCHAR"), ("created_at", "TIMESTAMPTZ"), ("fingerprint", "VARCHAR")],
    "rotation_labels": [("gid", "VARCHAR"), ("team", "VARCHAR"), ("pid", "BIGINT"), ("q2_opener", "BOOLEAN"), ("q2_minutes", "DOUBLE"), ("q2_entered", "BOOLEAN"), ("q2_first_entry_s", "DOUBLE"), ("q2_exits", "INTEGER"),
                        ("game_minutes", "DOUBLE"), ("q2_open_lineup", "VARCHAR"), ("label_version", "VARCHAR"), ("created_at", "TIMESTAMPTZ")],
    "rotation_validation": [("run_id", "VARCHAR"), ("season", "VARCHAR"), ("stype", "VARCHAR"), ("tier", "VARCHAR"), ("model", "VARCHAR"), ("metric", "VARCHAR"), ("value", "DOUBLE"), ("ci_lo", "DOUBLE"), ("ci_hi", "DOUBLE"),
                            ("n", "INTEGER"), ("details", "VARCHAR"), ("train_before", "VARCHAR"), ("ran_at", "TIMESTAMPTZ"), ("version", "VARCHAR")],
    "replay_manifests": [("snapshot_id", "VARCHAR"), ("gid", "VARCHAR"), ("cutoff", "TIMESTAMPTZ"), ("cutoff_kind", "VARCHAR"), ("tier", "VARCHAR"), ("mode", "VARCHAR"), ("sources", "VARCHAR"), ("observation_ids", "VARCHAR"),
                         ("limitations", "VARCHAR"), ("feature_version", "VARCHAR"), ("model_version", "VARCHAR"), ("created_at", "TIMESTAMPTZ"), ("fingerprint", "VARCHAR")],
}
_ready = False
_lock = threading.RLock()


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
        c = db.connect()
        c.executemany(f"INSERT INTO {table} ({', '.join(f'\"{n}\"' for n in cols)}) VALUES ({', '.join('?' * len(cols))})", [[r.get(n) for n in cols] for r in rows])
    return len(rows)


def delete_where(table: str, where: str, params: list) -> None:
    ensure()
    with db._lock:
        db.connect().execute(f"DELETE FROM {table} WHERE {where}", params)


def q(sql: str, params=None) -> list[dict]:
    ensure()
    return db.q(sql, params)


def metrics() -> dict:
    ensure()
    out = {t: db.q(f"SELECT count(*) n FROM {t}")[0]["n"] for t in TABLES}
    f = db.q("SELECT min(report_date) d0, max(report_date) d1, count(*) n FROM injury_report_files WHERE parse_ok")
    out["injury_reports"] = {"first": str(f[0]["d0"]) if f and f[0]["d0"] else None, "last": str(f[0]["d1"]) if f and f[0]["d1"] else None, "files": f[0]["n"] if f else 0}
    return out
