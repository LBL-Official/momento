# 15. Quality Assurance and Validation

## Tests (`stryke/backend/tests/test_features.py`)
Registry integrity (24 mandatory features, implementations exist, required fields); entropy bounds (uniform → 1, single player → 0); zero exposure never infinite; closed-form decay exposure and stoppage gaps; Dirichlet normalization and JSD bounds; small samples shrink and widen; BOCPD detects a synthetic break and stays quiet on a stable series; binary segmentation finds a share shift and reports none on a flat series; P-spline slope sign; Benjamini–Hochberg; real-game frames (origins, stint-age coverage, CSS interval, OEI distribution sums to one, OREB continuations are not possessions, rebound identities, entropy bounds, trips ≤ team trips); **future-game mutation** (altering a later game's shots and possessions leaves as-of features unchanged); MACHINE contract normalization and fallback behaviour; feature-store round trip. Plus the existing suites: reconstruction, store/scope, models, Phase II, learning lifecycle, leakage (8 tests).

## Reconciliation
Per game and per season as described in chapter 3; surfaced on History → Data Coverage and in the Provenance tab.

## Validation tasks (`features/validation.py`, persisted to `feature_validation`)
| Task | Model | Baseline | Metric |
|---|---|---|---|
| shot_location | Dirichlet-shrunk player zone mix (train) | league zone mix | multiclass log loss |
| fga_distribution | shrunk player ending-class mix | league mix | multiclass log loss |
| turnover / foul_trip | beta-binomial player rate | league rate | log loss, Brier |
| usage_redistribution | train off-split (shrunk) | pooled share | binomial log loss, MAE |
| horizon_selection | season-to-date / last-3 / last-10 / decayed h3,5,10 / shrunk | season-to-date | next-20-opportunity log loss |
| role_change | post-change share | full history | next-5-game log-loss gain; false-positive rate on shuffled orders |
| rebound_recovery | shrunk team live-OREB rate | league | log loss |
| team_possession | team×origin shrunk PPP | team mean / league | RMSE, MAE |
| next_shot_player, shot_make | bundle usage / make models | season share / league surface | log loss, Brier, ECE (`docs/ACCEPTANCE_REPORT.md`, walk-forward) |

All splits are chronological; intervals are game-clustered bootstraps; the scored games never enter the estimates.

## Failure handling
Each feature in the orchestrated payload is computed independently; a failure yields `unsupported` with the reason instead of failing the page. Ingestion failures are per game and recorded; a failed game never blocks the store. Operational metrics: `GET /api/features/store` (row counts, mean payload compute time), `GET /api/historical/status` (ingestion), `GET /api/learning/status` (training).
