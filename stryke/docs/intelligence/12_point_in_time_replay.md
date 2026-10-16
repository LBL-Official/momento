# 12. Historical Point-in-Time Replay

All feature frames are built under a `Scope` whose `as_of` cutoff and knowledge `mode` select the eligible games (`metrics/pit.py`):

| Mode | Eligible game | Use |
|---|---|---|
| `completed_game` (default) | last event wallclock (tip when unknown) < T and final in the store | pregame research |
| `strict` | finalization wallclock + 30 min ≤ T; games without a wallclock excluded | conservative |
| `reconstructed_intragame` | strict + in-progress events with wallclock + 45 s ≤ T | replay (History page) |
| `retrospective` | no cutoff; labelled diagnostic | debugging |

**No mode is certified zero-leakage.** Archived feeds carry event wallclocks, not publication logs; the MACHINE envelope repeats this on every answer (`replay_integrity.certified_zero_leakage = false`). Strict observed-as-of replay would need recorded arrival history, which does not exist for these sources.

## Guarantees the feature engine enforces
- Frames (`features/frames.py`) read only games passing `Scope.game_where`; `tests/test_features.py::test_as_of_features_ignore_future_games` mutates a later game's shots and possessions and asserts the as-of features are unchanged.
- Model expectations (xSV, CSMR, SSS, TACR, adjusted URE, USS, CPS) use `service.eligible_bundle(scope, cutoff)` — timestamp-precise: a bundle is eligible when its knowledge cutoff ≤ T **and** its last eligible observation < T. With no eligible bundle the inferred features are `unsupported`, never filled from a later model.
- League references (shot-quality strata, origin PPP, turnover severity, second-chance mean) are computed inside the same Scope, so they cannot see post-cutoff games.
- Expectations for surprise and change-point features are formed from games strictly before the evaluated window.
- Persisted rows carry `as_of`, `mode`, `max_eligible_observation`, `bundle_id` and a fingerprint; identical inputs reproduce identical fingerprints.

## Timestamps persisted
Event time (period/clock, `time_actual`), first observed (`fetched_at`), ingestion (`ingested_at`), finalization (`final_at`), bundle training cutoff (`train_through`, `lineage.cutoff`), prediction time (`computed_at` / `generated_at`). Correction time is unavailable (single archived snapshots) and is documented as such.
