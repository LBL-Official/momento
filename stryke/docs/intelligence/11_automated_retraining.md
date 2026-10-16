# 11. Automated Retraining and Optimization

The feature engine reuses the Phase II autonomous learning engine (`stryke/learning/`, `docs/ENGINEERING_REPORT.md` → Phase II.b) for model artefacts and adds feature-level materialization and validation jobs.

## Lifecycle (existing, unchanged)
Data arrival → verification → feature update → drift → decision → challenger training → chronological backtest → calibration → promotion or rejection → deployment (published pointer) → monitoring → rollback. Immutable bundles under `MODELS/bundles/<id>`, `registry.json` champion/challenger per key, `published.json` atomic pointer, events JSONL. Promotion rule: ≥ 20 forward games, non-inferior log loss with a bootstrap upper bound, ECE ≤ 0.03. A newer model is never deployed because it is newer.

## Feature-engine jobs
| Job | Trigger | What it does |
|---|---|---|
| `POST /api/features/materialize?season=` | after new games finalize (supervisor hook) or manually | recomputes and caches the full payload for the season's rotation players, persists as-of estimates and discoveries |
| `POST /api/features/validation/run?season=` | after a bundle promotion or manually | runs the mandatory chronological tasks, persists `feature_validation` rows |
| `POST /api/features/invalidate?season=` | after re-ingestion or a normalizer change | drops cached payloads so they are recomputed from the corrected store |
| shot-quality layer | lazily per bundle | ridge-IRLS fit on the bundle's training shots, cached as `quality.json` next to the bundle |

Cached payloads expire after six hours; the cache key includes the feature version, the scope (season, competition, cutoff, mode, last-n) and the context filter, so a code change or a new cutoff always recomputes.

## Acceptance for feature changes
A change to an estimator must (1) keep `tests/test_features.py` green (synthetic identities, leakage mutation, contract normalization), (2) re-run `validation.run_all` for the current season and not worsen the model-vs-baseline deltas beyond the bootstrap interval, (3) bump `FEATURE_VERSION`, which invalidates caches and labels persisted rows.

## Rollback
Bundles: the registry's `previous` pointer (`POST /api/learning/rollback`). Features: `FEATURE_VERSION` on every persisted row; a rollback of code recomputes under the older version while the newer rows stay queryable for comparison.
