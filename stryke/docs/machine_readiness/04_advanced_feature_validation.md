# Advanced Feature Validation

Sources: `state/readiness/feature_audit.json` (section 4 audit, `GET /api/readiness/features`), `state/readiness/ablation_events-<season>.json` (baselines A–E, `GET /api/readiness/ablation`), `feature_validation` table (per-feature held-out tasks from `features.validation`).

## The 24-family audit

For every registered feature the audit verifies by execution on a sample player under a point-in-time scope: the implementation resolves and computes; equation / numerator / denominator / limitations are documented in the registry; the output carries uncertainty, effective-n and quality fields (walk to depth 6); the cutoff is respected (`scope.as_of` echoed); an API route, dashboard references, docs references and test references exist; and which held-out validation task scores it. Features with no held-out task are **descriptive** research statistics (UEF, USS, SDD drift, SGP, SSS, TACR, LIE, SCE, PSA, ORE, CPS) and are never promoted as validated predictors.

## Baselines A–E (section 5)

| baseline | definition |
|---|---|
| A | league prior conditioned on period × score-margin band (training games before the split) |
| B | team prior (team rates before the split; uniform over the five for the shooter task) |
| C | rolling last-10 game-dates player (make, shooter) / team rates shrunk toward B |
| D | simple player + lineup model: shrunk player rates (make by zone, usage share, tov / ft per ending) combined over the five, no conditional features |
| E | STRYKE conditional bundle trained before the split (usage / selection / make / possession models with teammate, defence, game-state features) |

Tasks: next-shot shooter (multiclass log loss over the five), shot zone, make (log loss, Brier, reliability), turnover, foul trip, offensive-rebound recovery, possession duration (MAE of the median forecast). Held-out games = games after a chronological 70 % split; game-clustered bootstrap intervals on the difference vs A.

### Smoke result (2025-26, 40 held-out games, bundle trained through 2026-02-17)

| task | A | D | E | Δ E vs A |
|---|---|---|---|---|
| make (log loss) | 0.690 | 0.681 | 0.642 | −0.048, CI excludes 0 |
| zone (log loss) | 1.594 | 1.471 | 1.468 | −0.126, CI excludes 0 |
| shooter (log loss) | 1.609 | 1.570 | 1.566 | −0.044, CI excludes 0 |
| turnover (log loss) | 0.410 | 0.410 | 0.409 | −0.001, not significant |
| foul trip (log loss) | 0.308 | 0.307 | 0.305 | −0.003, CI excludes 0 |
| OREB (log loss) | 0.610 | 0.609 | 0.602 | −0.007, CI excludes 0 |

The conditional models add value on shot make, zone, shooter and rebounding; turnover likelihood is not improved beyond the league rate by any model (reported, not hidden). The production numbers are in the evidence file for every audited season.

## Feature interactions

Contextual estimates (player × teammate, player × opposing lineup, usage × shot quality, possession origin × scoring, stint age × shot behaviour, score margin × selection, recent vs historical role, injury-adjusted lineups) are exposed through the feature engine's context filters (`/api/features/player/{pid}` with `teammate_off`, `opp`, `period`, `margin_band`, `origin`, `stint_age_*`, `last_n_games`, `lineup`, `def_lineup`) with Dirichlet / beta-binomial shrinkage toward the pooled estimate; the audit records the shrinkage fields. Family-level ablation for the Q2 outcome (rotation, injury, Q1 evidence, advanced) is in the benchmark ablation (page 10).
