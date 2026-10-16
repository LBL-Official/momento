# 16. Feature Research Registry

Searchable index of every registered feature (id, family, provenance, unit, implementation). Validation results live in the `feature_validation` store table (`GET /api/features/validation`), discovered interactions in `discovered_features` (`GET /api/features/discoveries`), and model histories in the learning registry (`GET /api/learning/registry`).

| # | id | name | abbr | family | provenance | unit | impl |
|---|---|---|---|---|---|---|---|
| 1 | `css` | Conditional Shot Share | CSS | A | reconstructed | probability | `stryke.features.usage.css` |
| 2 | `ure` | Usage Redistribution Elasticity | URE | A | reconstructed | ratio / percentage points | `stryke.features.usage.ure` |
| 3 | `uef` | Usage–Efficiency Frontier | UEF | A | inferred | xPTS per FGA; slope per +0.10 share | `stryke.features.usage.uef` |
| 4 | `oei` | Offensive Event Intensity | OEI | A | reconstructed | events per offensive minute; events per 100 possessions; probability | `stryke.features.usage.oei` |
| 5 | `rsi` | Role Stability Index | RSI | A | reconstructed | 0–1 (1 = identical) | `stryke.features.usage.rsi` |
| 6 | `uss` | Usage Surprise Score | USS | A | inferred | z-score; tail probability | `stryke.features.usage.uss` |
| 7 | `xsv` | Expected Shot Value | xSV | B | inferred | points per attempt | `stryke.features.shots.xsv` |
| 8 | `csmr` | Contextual Shot-Making Residual | CSMR | B | inferred | points per attempt; total points | `stryke.features.shots.csmr` |
| 9 | `sdd` | Shot-Diet Distribution | SDD | B | observed | probability | `stryke.features.shots.sdd` |
| 10 | `sdd_drift` | Shot-Diet Drift | SDD-Δ | B | reconstructed | 0–1 | `stryke.features.shots.sdd_drift` |
| 11 | `sgp` | Shot Geometry Preference | SGP | B | observed | density / share | `stryke.features.shots.sgp` |
| 12 | `sss` | Shot Selection Surplus | SSS | B | inferred | points per attempt | `stryke.features.shots.sss` |
| 13 | `scev` | Second-Chance Expected Value | SCEV | C | reconstructed | points | `stryke.features.possession.scev` |
| 14 | `orrp` | Offensive Rebound Recovery Probability | ORRP | C | reconstructed | probability | `stryke.features.possession.orrp` |
| 15 | `fgi` | Foul-Generation Intensity | FGI | C | reconstructed | trips per minute; per 100; points | `stryke.features.possession.fgi` |
| 16 | `tsm` | Turnover Severity Mix | TSM | C | reconstructed | probability; expected points | `stryke.features.possession.tsm` |
| 17 | `poe` | Possession-Origin Efficiency | POE | C | reconstructed | points per possession; rates; duration | `stryke.features.possession.poe` |
| 18 | `tacr` | Tempo-Adjusted Creation Rate | TACR | C | inferred | points per 100 / per minute | `stryke.features.possession.tacr` |
| 19 | `lie` | Lineup Interaction Effect | LIE | D | inferred | points per 100 possessions | `stryke.features.lineups.lie` |
| 20 | `tsmi` | Teammate Shot-Mix Influence | TSMI | D | reconstructed | percentage points; points per attempt | `stryke.features.lineups.tsmi` |
| 21 | `sce` | Stint-Conditioned Efficiency | SCE | D | reconstructed | per minute; points per attempt; probability | `stryke.features.lineups.sce` |
| 22 | `psa` | Post-Substitution Adaptation | PSA | D | reconstructed | events per minute; Δ | `stryke.features.lineups.psa` |
| 23 | `ore` | Offensive Role Entropy | ORE | D | reconstructed | 0–1 | `stryke.features.lineups.ore` |
| 24 | `cps` | Conditional Performance Surprise | CPS | D | inferred | z; tail probability | `stryke.features.lineups.cps` |
| 25 | `decayed_rate` | Recency-weighted event intensity | λ̂(t) | T | reconstructed | events per offensive minute | `stryke.features.temporal.decayed_rates` |
| 26 | `changepoint` | Role change-point detection | CPD | T | inferred | probability | `stryke.features.temporal.changepoints` |

## How a feature is added
1. Register it in `features/registry.py` (equation, numerator, denominator, provenance, limitations, impl).
2. Implement `impl` on the point-in-time frames (`features/frames.py`), with shrinkage and uncertainty from `features/stats.py`.
3. Add it to `features/service.compute` and, if it is a persisted estimate, to `_persist_estimates`.
4. Add a chronological validation task in `features/validation.py` with a simple baseline.
5. Surface it in the Advanced Stats interface with an `<Info id=…>` icon; the tooltip reads the registry.
6. `tests/test_features.py::test_registry_has_24_mandatory_features_and_impls_exist` enforces that the implementation exists.
