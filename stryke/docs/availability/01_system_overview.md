# 1. System Overview

Four components, one processing path:

| Component | Package | What it does |
|---|---|---|
| A — Availability intelligence | `stryke/availability/` | official injury-report PDFs → bitemporal observations and event-sourced status histories; roster eligibility from prior games; the **KnowledgeSnapshot** (groups A–E) at a pregame or Q2 12:00 cutoff |
| B — Predictive rotation | `stryke/rotation/` | participation, Q2-opening five (joint), reconciled minutes, substitution hazards, Monte-Carlo trajectories; baselines; walk-forward backtest |
| C — Historical reconstruction | `availability/snapshot.py`, `metrics/pit.py` | cutoff rules (feed wallclock + 45 s for events; publication slot for reports; final_at < cutoff for prior games), replay tiers A/B/C/oracle, manifests |
| D — Live/historical parity | `live/archive.py`, `rotation/parity.py` | archived live responses with receipt times, Q1-end freeze through the same builders, shadow comparison |

`Source observations → canonical events (reconstruct.game) → time-aware state (KnowledgeSnapshot) → features (rotation.features, features engine) → inference (rotation.model) → versioned forecast (rotation_forecasts_asof, Q2PredictionContext)`.

## The central invariant
Everything MACHINE receives at Q2 12:00 was either observed by then (Q1 events, published reports, prior completed games) or is a probabilistic prediction. Realized Q2 rotations, final minutes and final box-score availability fields are **labels** (`rotation.labels`, Tier D) and are never joined into feature or snapshot tables (`tests/test_rotation_leakage.py::test_K`).

## Why the Q1-ending cutoff matters
At Q2 12:00 twelve minutes of basketball are observed: Q1 starters, every substitution, every five-man lineup, individual minutes, fouls, stint ages, bench rest, the score, and who has appeared. These facts (group A) dominate the forecast; bench eligibility (groups B/C), substitutions and minutes are forecast, never retrieved.

## What is not built here
Monte-Carlo game simulation, win probabilities and trading execution (MACHINE). STRYKE exports the validated `Q2PredictionContext` and the typed availability / rotation APIs MACHINE will consume.
