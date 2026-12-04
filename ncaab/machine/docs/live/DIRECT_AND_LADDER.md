# Direct remaining-score model (SM V1 4.2), joint-path ladder (4.3 / 5), first-2H-timeout state forecast (2026-12-03)

Code: `ldirect/` (data, model, run, evaluate_ladder), `lcommon/ladder.py`; tests `live_tests/test_ladder.py`. Results: `direct_eval.json`, `ladder_eval.json` (this folder).
EXPERIMENTAL. DEV = 2026-27 games <= 2026-11-17 (train <= 11-10, selection 11-11..17, then refit on all DEV and frozen); EVAL = 2026-11-18..30, never fitted on.

## 4.2 Direct model
Target (explicit): for each team, points scored AFTER the snapshot in REGULATION (two halves); overtime is a separate target (tied after regulation, then OT points; sampled from the
DEV games that were tied after regulation). Full-game = state + regulation remainder + OT. Checkpoints = every official TV timeout and halftime.
Inputs: point-in-time team-form prior (shrunk prior game totals / point differentials / possessions of both teams; no market, no M model), score, clock, possession log, fouls/bonus.
Variants: FULL; PRIOR_SCORE (prior + score + clock: the fallback when possession / lineup inputs are missing); SCORE_ONLY (no prior). Ridge means + joint (home, away) residual
resampling per elapsed bucket (keeps shared-pace dependence). Trained on 588 games / 5352 checkpoints (<= 11-10), selection on 3388 DEV-hold checkpoints, scored on 677 EVAL games / 6207 checkpoints.

| EVAL, remaining total MAE (points) | all (6207) | halftime (677) | TV timeouts (5530) |
|---|---|---|---|
| pace extrapolation (scoring rate so far) | 14.29 | 12.53 | 14.51 |
| prior only (team-form total x time left) | 9.00 | 9.40 | 8.95 |
| SCORE_ONLY | 9.22 | 9.53 | 9.18 |
| PRIOR_SCORE (fallback) | 9.01 | 9.50 | 8.95 |
| FULL | **8.84** | **9.37** | **8.77** |

CRPS of the remaining total: FULL 6.30 / 6.65 / 6.23 (all / halftime / TV); 90 % interval coverage 0.89 / 0.85 / 0.90. Reading: the live information beats naive rate extrapolation by a wide margin
(its pace scaling is the largest error source), but FULL beats the prior-only baseline by only 0.03-0.2 points of MAE (0.03 at halftime): the spec's rule applies -- the extra inputs barely
earn their keep, prefer the simpler PRIOR_SCORE fallback unless a held-out comparison with the real M priors says otherwise. The 90 % interval is slightly narrow at halftime (0.85).
Caveat: the prior is the team-form baseline because no M forecasts exist for DEV games; serving with an M's forecast as the prior is a distribution shift not yet tested.

## 4.3 Joint-path ladder (halftime, 60 EVAL games, M1 prior and kernel, 4000 paths)
One joint set of L1 kernel paths gives winner, spreads, team totals, full-game totals with the overtime contribution from the same paths (OT only from paths tied after regulation).
Checks over the 60 games: scores legal / reproduce the start state / totals reconcile to team scores / under monotone across strikes / OT only from tied regulation: **60/60 pass**;
same-seed paths identical **60/60**; max Monte Carlo standard error at the displayed strikes 0.0079 (4000 paths). OT: 5 % of the 60 games went to OT; mean OT contribution to an over
probability 0.5-0.9 percentage points across strikes. Fixture 31-29 at the half, over 144.5: 85 points needed = 4.25 per remaining regulation minute vs 3.00 observed (+41.7 %) (tested).
Per strike the ladder also returns remaining possessions, points per possession, FT points and remaining-score intervals (`lcommon.ladder.ladder`).

Strike scores (5 strikes per game within +-10 of the M1 total mean, game-balanced, 300 rows, matched games): Brier / log loss of P(total over strike):
| source | Brier | log loss |
|---|---|---|
| L1 joint paths (M1 kernel + live tilts) | 0.2097 | 0.663 |
| L3 Gaussian | 0.2049 | 0.658 |
| M1 pregame only (total mean, sd) | 0.2151 | 0.620 |
| direct model FULL | **0.1787** | **0.549** |
So at halftime the kernel-path ladder is NOT better than the pregame distribution on log loss (0.663 vs 0.620) and is clearly worse than the direct model. Likely causes (not tested here): the
M1 total runs low in this sample, the kernel has no endgame / intentional-fouling regime, and the live tilt over-reacts. Do not present the L1 ladder as the headline total forecast; the direct model is
the stronger individual model on this sample (60 games: wide uncertainty, no CI computed -- treat as a ranking hint, not a result).

## First second-half media timeout state (forecast at halftime, scored at the real timeout), 59 games
Forecast: clock drawn from the DEV empirical first-2H-TV-timeout distribution; score since the half from the halftime L1 paths at that clock; team fouls = DEV empirical mean (the kernel grid
carries no foul state). 90 % interval coverage: elapsed time into the half 0.92, home points 0.86, away points 0.90. MAE: timing 66.6 s, home points 4.2, away points 3.2, team fouls 1.2 (home) / 1.3 (away).
Fresh settlement forecast at the real timeout = the live methods' TV-timeout decision (L1-L8 triggers). Execution (63c buy / 69c sell) is NOT evaluated here.

## Not done
Intentional-fouling / endgame regime and substitutions in the simulator; training the direct model on kernel-derived state features; calibrator or blend (none built, so none to compare); CIs on the strike scores; direct model served with M priors.
