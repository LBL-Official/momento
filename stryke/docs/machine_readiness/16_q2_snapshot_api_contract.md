# Q2 Snapshot API Contract

`GET /api/q2/context/{gid}?cutoff=&features=&transitions=` → `Q2PredictionContext` **q2-context/1.1.0**; schema `GET /api/q2/context/schema`; validator `POST /api/q2/context/validate`. The rotation-only v1.0 context remains at `/api/machine/v2/q2context/{gid}`.

## Observed state

`gid, season, stype, home, away, tip, period (2), clock ("12:00"), cutoff, q1_score, q1_subs, q1_minutes, q1_fouls, on_court_at_q1_end, q1_complete, player_groups (A–E per team), injury_report_rows_before_cutoff, possession_entitlement {team, p, basis, resolved}, team_fouls_q1, source_quality {tier, limitations, q1_events}`. Possession entitlement comes from the Q1 jump-ball event (possession arrow) — the first Q2 event is never read.

## Predictive state

`rotation` (per team: players with P(enter), P(open), expected minutes + 80 % interval, P(on court at half), expected exits; joint `q2_opening_lineups`; occupancy; transition summary), `rotation_model_id`, `assimilation` (team prior / posterior / evidence contributions when an in-process model is supplied; per-player prior / Q1 / posterior share; Q1 evidence features), `transitions` (page 8), `q2_outcome_forecast` (in-process models or the frozen `q2_forecasts` rows), `player_usage_features` (feature-engine distributions under the same cutoff).

## Metadata

`requested_cutoff, actual_latest_observation, cutoff_used, source_provenance, excluded, feature_versions {rotation_features, q2_features, assimilation, transitions, snapshot}, model_versions {rotation_model_id, bundle_id, benchmarks}, training_cutoffs, replay_tier, replay_integrity, data_quality, snapshot_hash, generated_at`. `context_id` = sha256 of observed + predictive (without transitions) + versions.

## Invariants enforced by `validate()`

Typed schema (every field above with its type); forbidden fields (`q2_minutes, final_minutes, box_status, not_playing_reason, q2_open_lineup_actual, actual_q2, game_minutes, q2_opener, labels, actual_q2_open_lineup, y_enter, y_q2_min, y_opener, baselines_eval, realized, q2_home, q2_away, half_home, half_away, q2_points, q2_total, q2_margin_change, actual, payload_labels, q2_path, first_passage_ordering, halftime`); exactly five players per opening lineup and Σp ≤ 1; expected Q2 minutes sum to 60 per team; every forecast in range; transition distributions normalised; oracle tier rejected; latest Q1 observation ≤ cutoff.

Compatibility: additive fields bump the minor version; removals / renames bump the major version. Live operation (`live.archive.freeze_q1`) and historical replay use the same builder.
