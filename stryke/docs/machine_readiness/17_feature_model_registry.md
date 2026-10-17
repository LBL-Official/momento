# Feature and Model Registry

| artifact | version / key | location | eligibility rule |
|---|---|---|---|
| reconstruction engine | `recon-1.0.3` | `reconstruct/game.py`, `games.engine_version` | — |
| metrics registry | `metrics.registry.VERSION` | `/api/methodology` | — |
| feature engine | `features.registry.FEATURE_VERSION`, schema `SCHEMA_VERSION` | `/api/features/definitions` | scope `as_of` |
| conditional bundles | `models-2.0.0`, bundle ids `<season>_<stype>_at_<date>-…` | `models/bundles/`, registry via `learning.registry` | `bundle_eligible(meta, cutoff)` |
| rotation models | `rotation-1.0.0`, features `rotation-features-1.0.2`, labels `labels-1.0.1` | `models/rotation/registry.json` | `rotation.training.eligible` |
| availability snapshot | `snapshot-1.0.0` | `replay_manifests` | cutoff |
| Q2 features | `q2-features-1.0.0` | `q2_features` | `date < game date` |
| Q2 paths / labels | `q2-paths-1.0.1`, `q2-labels-1.0.0` | `q2_path_*` | labels only |
| assimilation | `q2-assimilation-1.0.0` | `state/readiness/assimilation-*.json`, `assimilation_player_model.json` | train seasons < test |
| transitions | `q2-transitions-1.0.0` | per context | bundle cutoff + prior games |
| benchmarks | `q2-benchmarks-1.0.0` | `q2_forecasts`, `q2_evaluation`, `state/readiness/q2b-*.json` | train seasons < test |
| Q2 context | `q2-context/1.1.0` | per request | — |
| audits | `coverage-1.0.0`, `recon-audit-1.0.0`, `feature-audit-1.0.0`, `ablation-1.0.0`, `rotation-eval-1.0.0`, `dependence-1.0.0`, `live-readiness-1.0.0`, `parity-1.0.0`, `acceptance-1.0.0`, `readiness-manifest-1.0.0` | `state/readiness/` | — |

The manifest (`GET /api/readiness/manifest`) lists every evidence file with its sha256 prefix, size and modification time, the model hashes used by the latest acceptance run and the table counts.
