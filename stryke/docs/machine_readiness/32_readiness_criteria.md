# MACHINE Readiness Criteria

`readiness/criteria.py` defines every gate with its check, threshold and justification; `readiness/status.py` evaluates them from evidence files. Statuses: READY, READY WITH DOCUMENTED LIMITATIONS, NOT READY, BLOCKED (a failing leakage or point-in-time check).

## Categories

| category | requires |
|---|---|
| **A Offline basketball simulation research** | reconstruction, quarantine, leakage, cutoff enforcement, reproducible snapshots, coherent distributions, contracts, versioning, uncertainty, contamination repair, point-in-time in-Q2 state; rotation, usage, shot, event, duration, scoring benchmarks, ablations, intervals; joint kernel, semi-Markov timing, dependence study, M6/M7 population evaluation, early season, availability targets, multiscale bands, coverage, path labels, win-probability preparation |
| **B Live 2026-27 inference** | A plus live adapters with archived receipt times, snapshot monitoring, parity on real recorded streams, degraded states, API contracts |
| **C Market / trading modelling** | outside STRYKE: calibrated dynamic win-probability model, Kalshi price-response model and quote history, fees / slippage / fills, latency, first-passage trade optimisation, risk constraints, out-of-sample net profitability |

A can be ready while B and C are not. Production model selection: when M7 does not significantly beat M5 on held-out CRPS, M5 remains the production Q2 scoring benchmark and the advanced families remain research inputs.

New gate thresholds: kernel beats league-by-phase and independent timing with CI excluding 0 in every season and anomalies < 3%; timing PIT deciles within ±25% of uniform; M6/M7 on ≥ 5,000 games; early-season 80% coverage in [0.75, 0.85]; fitted availability beats fixed multipliers in ≥ 80% of seasons; simultaneous band coverage in [0.75, 0.85]; zero in-Q2 states admitting post-cutoff events.
