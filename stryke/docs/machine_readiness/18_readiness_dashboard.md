# MACHINE Readiness Dashboard

Navigation: **Readiness** (`#/readiness`). Tabs:

- **Readiness** — overall status, per-subsystem status, the three gate groups (hard correctness, statistical quality, coverage / live); click a gate for its check, threshold and evidence; job buttons run every audit inside the API (progress shown).
- **Data** — historical coverage (expected vs stored), reconstruction quality per season / source, the Q2 trajectory dataset counts and label distribution.
- **Models** — rotation evaluation (per season, reliability, slices), Q2 benchmarks (models × metrics, Δ vs M1 with CIs, PIT), family ablation, Q1→Q2 assimilation (carry-over table, player k), baselines A–E tables with reliability, transition estimators, dependence checks, the 24-feature audit.
- **Live** — required live inputs with their adapter and archived evidence, latency / staleness, 2026-27 status, degraded states, parity results.
- **Historical testing** — pick season → game; the Q2PredictionContext is built live (input snapshot, predicted rotation, assimilation, transition summary, frozen benchmark forecasts, reconstruction quality, versions, hash); "reveal realised Q2" enters evaluation mode (rotation labels, path labels, the margin trajectory, benchmark check).
- **Docs** — these pages, rendered from `docs/machine_readiness/`.

Statuses are computed by `readiness.status.compute()` from the evidence files via `readiness.criteria.GATES`; `POST /api/readiness/run/status` recomputes. A NOT READY gate always names the missing or failing evidence.
