# Operational Runbooks

The API on `:3001` is the single DuckDB writer; run audits through it. Jobs are idempotent and persist under `~/MomentoArchive/stryke/state/readiness/`.

## Full evidence refresh (order matters)

```bash
B=http://127.0.0.1:3001
curl -s -X POST "$B/api/readiness/run/reconstruction"          # game_quality + coverage (~1 min)
curl -s -X POST "$B/api/readiness/run/q2-dataset"              # paths, labels, features (~6 min)
curl -s -X POST "$B/api/readiness/run/features-audit"
curl -s -X POST "$B/api/readiness/run/transitions"
curl -s -X POST "$B/api/readiness/run/assimilation"
curl -s -X POST "$B/api/readiness/run/benchmarks"              # M1–M5 on every season
curl -s -X POST "$B/api/readiness/run/rotation-eval"
curl -s -X POST "$B/api/readiness/run/ablation-events?seasons=2023-24,2024-25,2025-26"
curl -s -X POST "$B/api/readiness/run/dependence"
curl -s -X POST "$B/api/readiness/run/parity"
curl -s -X POST "$B/api/readiness/run/acceptance?per_season=40"  # M6/M7 + families (long)
curl -s -X POST "$B/api/readiness/run/tests"                   # pytest on a temp store (~12 min)
curl -s -X POST "$B/api/readiness/run/status"
```
Poll `GET /api/readiness/jobs`; one job per name runs at a time.

## After a reconstruction engine change

Re-ingest (`/api/ingest/run` / historical job), then rerun **reconstruction**, **q2-dataset**, and everything after it; bump the dataset versions if semantics changed.

## Live game night (2026-27)

`POST /api/live/archive/start` before tip; `GET /api/live/archive/status`; the Q1 freeze happens automatically (`freeze_q1`) and writes a Tier A snapshot + forecast; `GET /api/readiness/live?refresh=true` for latency / staleness; `GET /api/readiness/parity/{gid}` the next day (recorded stream = the archive).

## Reproducing a published number

Every dashboard number has a file: coverage.json, reconstruction_quality.json, feature_audit.json, ablation_events-<season>.json, rotation_evaluation.json, q2b-*.json, ablation-M7_full-*.json, assimilation-*.json, transitions_evaluation.json, dependence.json, live_readiness.json, parity.json, acceptance/<run>/manifest.json, tests_latest.json, status.json, readiness_manifest.json. Dev runs use `STRYKE_DATA=~/MomentoArchive/stryke-dev` (a copy) so the production API is never blocked.

## Restarting the API

The desktop preview restarts `stryke-api` from `.claude/launch.json` when the process exits; the DuckDB lock is released on exit and a WAL replay happens on the next start. Coordinate with the session that owns the preview before killing it.
