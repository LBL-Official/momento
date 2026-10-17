# Integrated Architecture

## The boundary

```
raw feeds ──► reconstruct (recon-1.0.3) ──► store (DuckDB) ──► game_quality (invariants, quarantine)
                                                │
         ┌──────────────────────────────────────┼───────────────────────────────────────────┐
         │ PREDICTIVE (cutoff-eligible only)    │ FUTURE LABELS (EvaluationAccess only)     │
         │ availability.snapshot (groups A–E)   │ q2_path_events / q2_path_summary          │
         │ rotation.training.forecast_game      │ q2_path_labels (section 11 labels)        │
         │ q2.features (team/league/Q1/injury)  │ rotation.labels.q2_facts                  │
         │ q2.assimilation (team + player)      │                                           │
         │ q2.transitions (bundle + empirical)  │ read only by: benchmarks fit/score,       │
         │ q2.benchmarks (frozen forecasts)     │ assimilation fit/evaluate, acceptance     │
         │ q2.context (Q2PredictionContext 1.1) │ stage 2/3, rotation_eval, API reveal=true │
         └──────────────────────────────────────┴───────────────────────────────────────────┘
                                                │
                              readiness.* audits ──► state/readiness/*.json ──► status / manifest / dashboard
```

The same builders serve historical replay and live operation (`live.archive.freeze_q1` calls `availability.snapshot.build` and `rotation.training.forecast_game` exactly as `q2.context.build` does); the only difference is which observations are admitted (receipt time ≤ cutoff for a live archive, feed wallclock + 45 s ≤ cutoff for historical feeds).

## Packages added in this phase

| package | purpose |
|---|---|
| `stryke/q2/store.py` | research tables; `EvaluationAccess` token guards every label read |
| `stryke/q2/paths.py`, `labels.py` | Q2 trajectory dataset and descriptive path labels |
| `stryke/q2/features.py` | one SQL pass: cutoff-eligible Q2 12:00 frame (28,306 team-game rows, 11 seasons) |
| `stryke/q2/assimilation.py` | calibrated Q1→Q2 update (team ridge on standardised evidence; player empirical-Bayes share) |
| `stryke/q2/transitions.py` | typed event-transition set (bundle inference + Q2 empirical mixes), normalisation validator, held-out evaluation |
| `stryke/q2/benchmarks.py` | seven joint-Gaussian ridge benchmarks, walk-forward, CRPS/log score/coverage/PIT, family ablation |
| `stryke/q2/context.py` | Q2PredictionContext v1.1 with typed schema, forbidden fields, hash |
| `stryke/readiness/*` | coverage, reconstruction, features_audit, ablation (A–E), rotation_eval, dependence, live, parity, acceptance, criteria, status, manifest, report |
| `stryke/api/readiness.py` | `/api/readiness/*` evidence + jobs, `/api/q2/*` research routes |
| `frontend/src/components/Readiness.tsx` | the MACHINE READINESS page and the player **Q2 12:00** tab |

## Information flow at Q2 12:00

1. `availability.snapshot.build(gid, "q1_end")` — Q1 facts from period-1 events with wallclock + 45 s ≤ cutoff; players grouped A–E from prior rosters, injury-report slots ≤ cutoff, Q1 appearance. Never reads final box fields.
2. `rotation.training.forecast_game` — newest rotation model whose training date precedes the cutoff; joint Q2-opening fives, minutes reconciled to 60, hazards.
3. `q2.features` row — team/league priors from games with `date < game date`, Q1 evidence, pre-tip injury counts.
4. `q2.assimilation` — prior → posterior Q2 expectation with named evidence contributions; player prior/Q1/posterior share.
5. `q2.transitions.build` — `models.machine.infer` for the predicted opening fives under the cutoff-eligible bundle + empirical Q2 mixes from prior games.
6. `q2.benchmarks` — frozen (persisted) joint forecasts from models trained on earlier seasons.
7. `q2.context.build` — assembles, hashes and validates; `validate()` rejects forbidden future fields and oracle tiers.

## Architecture rule kept

Strategy proposes, Risk approves, Execution executes — none of that lives here. STRYKE submits nothing and holds no order code; the test `test_no_machine_or_order_code` greps `stryke/q2` and `stryke/readiness` for simulation-loop or order symbols.
