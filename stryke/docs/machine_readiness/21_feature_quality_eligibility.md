# Feature-Specific Quality Eligibility

Before `features-1.1.0` the feature engine filtered games by `Scope` (season, competition, cutoff) only, so games that fail mandatory reconstruction invariants could enter player statistics. The repair is applied at the single point every query passes through.

## Mechanism

`Scope.quality` holds a requirement level; `Scope.game_where` adds `NOT EXISTS (SELECT 1 FROM game_quality …)` for the level's failure conditions (`metrics/scope.py`, `QUALITY_FAIL`). `Scope.require(level)` returns the scope with at least that level; an explicit `quality="none"` is a research override that reproduces the pre-repair behaviour.

| level | a game fails when | used by |
|---|---|---|
| shots | play-by-play scoring does not reconcile with the box (missing scoring events bias make rates and counts) | shot frame, xSV / CSMR / SDD / SGP / SSS, bundle shot data |
| lineups | shots + a non-five segment, a duplicate player, or an inactive player on court | on-court shares |
| possessions | lineups + non-monotonic clock or a possession opened by its own offensive rebound | possession / stint / team / league frames, possession, lineup, temporal and discovery features, bundle possession data |

Games never audited (no `game_quality` row, e.g. a live game before the audit runs) pass and are reported as `not_audited` in the coverage report.

## Granularity

A game is not discarded wholesale: a game with valid shots but broken lineups still contributes to shot-diet and make features and is excluded from on-court-share, possession and lineup features. Each registry entry records its `quality` level and rule (`/api/features/definitions`).

## Propagation

- Feature version `features-1.1.0`; the bundle cache key includes the version and the quality level, so cached payloads are recomputed.
- `POST /api/readiness/run/contamination` measures the numerical impact: for the players with the most minutes in quarantined games per season it computes the features with the override and with the repair and reports mean / max absolute and relative changes, plus, for every cutoff bundle fitted before the repair, the share of its training games now quarantined.
- Future bundle fits read `models/data.shots` / `possessions` through the same requirement; existing bundles keep their training data and carry the measured share (documented, not re-labelled).
