# HALF_PERSIST: persistence-shrunk first-half residual in the direct remaining-score model (2026-12-03)

Code: `ldirect/model.py` (`PriorOnly`, `HalfPersist`; existing variants unchanged), `ldirect/run_persist.py`, test `live_tests/test_half_persist.py`. Results: `~/MomentoArchive/ncaab/machine/live/direct/persist_eval.json`.
EXPERIMENTAL, research only. Same rows and split as `DIRECT_AND_LADDER.md` (fit on all DEV <= 2026-11-17, scored once on EVAL >= 2026-11-18: 6207 checkpoints, 677 games).

## Model
Remaining-regulation total and margin means = team-form prior x time left + persistence x (score so far minus the prior's expectation so far) + a prior-scaled offset.
resid_so_far = score_so_far - prior x elapsed/2400, carried over the time left as x = resid_so_far x rem / max(elapsed, 1200) (equals resid_so_far at halftime, so the coefficient is the
2H-on-1H persistence; earlier checkpoints are shrunk by the 1200 s floor). Total and margin each get one coefficient and one offset (least squares, DEV only, all checkpoints pooled).
Residual resampling, buckets, OT handling as in the other variants. PRIOR_ONLY is reproduced with the same residual machinery so all metrics are on the same rows.

## Fitted on DEV (study value for the total: 0.22 [0.16, 0.28])
| | total | margin |
|---|---|---|
| persistence, all checkpoints pooled (used) | 0.323 | 0.365 |
| persistence, halftime rows only (956 games, through origin) | 0.186 | 0.497 |
| offset (points per full game of time left) | +6.5 | +13.1 |
The halftime total persistence (0.19) agrees with the study's 0.22; pooling TV-timeout rows pushes it to 0.32 (early-game residuals are weakly informative and partly the floor/scale choice; not tuned). The margin offset +13
is large because the prior margin is shrunk toward 0 and home advantage is not in the prior, so the offset mostly absorbs home court, not persistence.

## EVAL (remaining regulation points)
| halftime (677) | total MAE | home MAE | away MAE | margin MAE | total CRPS | cover50 | cover90 |
|---|---|---|---|---|---|---|---|
| PRIOR_ONLY | 9.40 | 7.13 | 6.42 | 9.34 | 6.64 | 0.47 | 0.87 |
| PRIOR_SCORE | 9.50 | 7.03 | 6.29 | 9.32 | 6.69 | 0.44 | 0.87 |
| FULL | 9.37 | 6.70 | 6.24 | 9.01 | 6.65 | 0.44 | 0.85 |
| HALF_PERSIST | 9.24 | 6.83 | 6.59 | 9.62 | 6.64 | 0.45 | 0.86 |

| all checkpoints (6207) | total MAE | home | away | margin | CRPS | cover50 | cover90 |
|---|---|---|---|---|---|---|---|
| PRIOR_ONLY | 9.00 | 6.67 | 6.24 | 8.83 | 6.35 | 0.52 | 0.90 |
| PRIOR_SCORE | 9.01 | 6.55 | 6.10 | 8.92 | 6.39 | 0.51 | 0.89 |
| FULL | 8.84 | 6.34 | 6.08 | 8.75 | 6.30 | 0.50 | 0.89 |
| HALF_PERSIST | 8.96 | 6.40 | 6.20 | 8.88 | 6.32 | 0.52 | 0.90 |
TV timeouts (5530): PRIOR_ONLY 8.95, PRIOR_SCORE 8.95, FULL 8.78, HALF_PERSIST 8.93 (total MAE).

MAE difference vs PRIOR_ONLY (negative = better), game-clustered bootstrap 95% CI:
| | total, halftime | margin, halftime | total, all | margin, all |
|---|---|---|---|---|
| HALF_PERSIST | -0.16 [-0.47, +0.12] | +0.28 [-0.36, +0.86] | -0.04 [-0.22, +0.13] | +0.05 [-0.47, +0.49] |
| FULL | see json | see json | see json | see json |
(HALF_PERSIST vs FULL and PRIOR_SCORE / FULL vs PRIOR_ONLY intervals are in the json.)

## Reading
No MAE difference vs the prior-only baseline has a confidence interval excluding zero. HALF_PERSIST total MAE is 0.16 points lower at halftime (point estimate), but the interval spans zero, CRPS is unchanged
(6.64 vs 6.64) and margin MAE is worse (9.62 vs 9.34, also not significant): the margin persistence of 0.5 at halftime fits DEV but did not carry to EVAL. At TV timeouts it is a hair better than PRIOR_ONLY and
worse than FULL. Conclusion: the persistence term is real in the study but adds nothing detectable to this model on 677 EVAL games; keep the simpler PRIOR_SCORE / prior-only baseline (and FULL's small gain is also
within noise at halftime). No edge claimed, nothing about prices evaluated. Caveat: the team-form prior stands in for the M1 pregame expectation the study used; with M priors the persistence could differ.
