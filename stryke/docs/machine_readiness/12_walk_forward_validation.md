# Chronological Walk-Forward Validation

## Protocol (section 13 of the mandate)

For each test season S: training = every supported season < S (benchmarks, assimilation, player share); the rotation model is the in-season model trained before its split date; the bundle is the newest cutoff bundle eligible at the game's Q2 12:00 (`models.service.eligible_bundle`); injury reports are admitted by slot publication time. For every game: build the Q1-ending snapshot → features → rotation forecast → transition set → benchmark forecasts → **freeze** (persist with hash) → reveal Q2 → score → record provenance and tier.

Seasons with no earlier season are scored in the `cold_start` tier (within-season expanding fits after a 30 % warm-up, refit weekly) and reported separately. Seasons before 2019-20 have no verified injury publication timestamps and are Tier C.

## Training-window bookkeeping

Every benchmark run records per season: train seasons, `train_through`, feature version, λ, the fitted column list and the largest coefficients; every acceptance record carries `rotation_model_id`, `rotation_train_through`, the bundle id and its `max_eligible_observation`, the cutoff, tier and limitations. A game is counted as a cutoff violation when any artifact's training horizon reaches the game (`summary.cutoff_violations`) and is excluded from the out-of-sample aggregates.

## Not misrepresented

Retrospective event-time records are labelled `reconstructed_intragame` (feed wallclock + 45 s), never "live feed state". No later-season model is used for an earlier season's forecast (`eligible()` ignores models whose training date is after the cutoff; a full-season model is never eligible for a dated cutoff).

## Where the results are

`GET /api/readiness/benchmarks` (seasons × models), `GET /api/readiness/rotation`, `GET /api/readiness/acceptance` (manifest with model hashes and per-season summaries), dashboard **Models** and **Historical testing**.
