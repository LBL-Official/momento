# Live/Historical Parity

Source: `state/readiness/parity.json` (`stryke.readiness.parity.run`, `GET /api/readiness/parity`, per game `GET /api/readiness/parity/{gid}`), building on `rotation.parity.shadow_compare`.

Principle: identical admitted observations + identical model artifacts + identical cutoff ⇒ identical snapshot, feature rows and forecast (seeded samplers).

| test | expectation | smoke (0022500500) |
|---|---|---|
| duplicates | admitted set identical | pass |
| out_of_order | identical (ordering by elapsed/order, not arrival) | pass |
| late_delivery | fewer admitted, symmetric difference reported | pass (10 dropped) |
| period_boundary | identical Q1 state at cutoff and cutoff + 1 s; first Q2 play after the cutoff; intermission substitutions (period-2 rows) never read | pass |
| correction | covered by the temp-store test suite (a correction before the cutoff changes the admitted set and the fingerprint) | n/a here |
| missing_box_snapshot | snapshot valid from PBP + priors (Tier C path) | pass |
| restart_determinism | in-process rebuild with caches cleared equals the reference; cross-process equality against fingerprints persisted by an earlier API run | pass (cross-process pending until the next API process) |
| reingestion | rebuild from raw → identical Q1 events | pass |
| recorded_vs_historical | recorded stream through the same builders → identical feature fingerprint and forecast | pass |

A defect found by this harness during the build: `prior_q2_history` sums from DuckDB's parallel aggregation differed in the last bit between runs, breaking fingerprint equality on identical inputs; the rates are now rounded to 6 decimals (`rotation-features-1.0.2`).

Until 2026-27 live archives exist, recorded streams are synthesised from stored wallclocks + 45 s and labelled as such; the harness switches to `live_pbp_archive` automatically when a game has one.
