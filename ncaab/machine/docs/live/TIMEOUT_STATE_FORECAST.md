# First second-half TV-timeout state forecast, v2 (2026-12-04)

EXPERIMENTAL, research only. Forecast made at HALFTIME of (a) the game clock at the first second-half official TV timeout, (b) points each team scores between the half and that timeout, (c) each team's
second-half team fouls at that timeout; scored at the real timeout (receipt times reconstructed from the event wall clocks, not recorded); then a fresh settlement forecast issued at the timeout.
No execution, fill or P&L claim. Code: `ldirect/timeout_state.py`, `ldirect/evaluate_timeout_state.py` (v1 `ldirect/evaluate_ladder.py` untouched), test `live_tests/test_timeout_state.py`,
site block `lcommon/site_export.py::timeout_state_block` (addendum in `docs/SITE_EXPORT_SCHEMA.md`). Results: `~/MomentoArchive/ncaab/machine/live/direct/timeout_state_eval.json` (+ `timeout_state_fresh_rows.json`).

## Method
Fit on DEV only (games <= 2026-11-17: 953 games with a halftime and a first-2H timeout checkpoint). Options were chosen on the DEV hold-out (fit <= 11-10 on 586 games, hold-out 11-11..17, 367 games), then
refit on all DEV and frozen before EVAL (>= 2026-11-18, 673 games). The prior is the DEV point-in-time team-form prior (not M1: no M1 forecasts exist for DEV games).
- Points: points per 1200 s = possession rate x ppp. Possession rate = prior + `beta_pace` x (1H possessions - what prior + DEV half offset expected); ppp = prior + `beta_ppp` x (1H ppp residual). The betas are the halftime-study persistence priors (`priors_for_live`): pace {0, 0.17 (possessions), 0.48 (possession duration)} x ppp {0, 0.08 (shooting)}; scored on the hold-out, **chosen 0.48 / 0** (ppp persistence ~0 as the study says). A freely fitted version is informational only.
- Clock: linear in the 1H pace residual and 1H fouls, DEV empirical residual pool (joint with the points residuals). Chosen on hold-out pinball: conditional (but see EVAL: it regressed).
- Fouls (conditional, fitted on DEV): per-1200 s rate = f0 + f1 x own 1H fouls + f2 x opponent 1H fouls (= fouls drawn), counts Poisson/NB (dispersion ~0), counts restart at 0 at the half; coefficients home (5.54, 0.09, 0.26), away (6.07, 0.31, 0.16).
- Points dispersion: DEV joint residuals scaled by sqrt(t/250) (`V2_ROWS`), or the halftime L1 kernel paths' increments re-centred on the model mean (`V2_L1_RECENTERED`). The possession simulator (`sim/`) was NOT used: its API returns end-of-game paths only, no state at an intermediate clock; adding one belongs to the other session.

## Results, EVAL (673 games, rows only; pinball = mean over q05/25/50/75/95)
| component | model | cover 50 | cover 90 | pinball | MAE (median) |
|---|---|---|---|---|---|
| clock (s) | V2 chosen | 0.49 | 0.91 | 17.47 | 48.7 |
| | prior-only / empirical (no clock conditioning) | 0.51 | 0.91 | 17.33 | 47.6 |
| home pts | V2 chosen | 0.56 | 0.91 | 1.050 | 3.28 |
| | prior, no persistence | 0.56 | 0.91 | 1.066 | 3.33 |
| | empirical unconditional | 0.55 | 0.92 | 1.086 | 3.43 |
| away pts | V2 chosen | 0.55 | 0.92 | 0.981 | 3.14 |
| | prior, no persistence | 0.57 | 0.92 | 0.968 | 3.08 |
| | empirical unconditional | 0.58 | 0.93 | 0.965 | 3.07 |
| home fouls | V2 conditional | 0.70 | 0.98 | 0.313 | 1.04 |
| | unconditional DEV mean | 0.73 | 0.97 | 0.316 | 1.03 |
| away fouls | V2 conditional | 0.68 | 0.97 | 0.357 | 1.16 |
| | unconditional DEV mean | 0.68 | 0.97 | 0.358 | 1.15 |
Count coverage at 50 is above 0.5 because the quantile interval of a discrete count is wide. PIT deciles (randomised, V2, home pts): 58 60 71 70 62 51 67 81 84 69, i.e. mild under-forecast of the upper tail (a slight low bias); clock PIT is flat.

## v1 vs v2 on the matched L1 sample (99 EVAL games, same games, v1 recipe re-run here)
| | v1 (empirical clock, L1 paths, mean fouls) | v2 rows | v2 L1 re-centred |
|---|---|---|---|
| clock cover 90 / MAE | 0.92 / 53.7 s | 0.92 / 55.3 s | 0.93 / 55.2 s |
| home pts cover 50 / 90 / MAE | 0.57 / 0.90 / 3.58 | 0.55 / 0.89 / 3.48 | 0.66 / 0.96 / 3.44 |
| away pts cover 50 / 90 / MAE | 0.62 / 0.92 / 3.12 | 0.64 / 0.89 / 3.17 | 0.64 / 0.96 / 3.18 |
| fouls MAE (home / away) | 1.20 / 1.28 (point mass, no interval) | 1.29 / 1.26 (95% in-interval 0.94 / 0.95) | 1.20 / 1.24 |
| home / away pts pinball | 1.166 / 1.021 | 1.138 / 1.049 | 1.134 / 1.066 |
The recomputed v1 numbers differ from `DIRECT_AND_LADDER.md` (59 games: timing MAE 66.6 s, home 4.2, away 3.2, fouls 1.2/1.3; cover 0.92/0.86/0.90) because the sample is 99 games and the kernel / paths were regenerated; compare only inside this table.

## Fresh settlement forecast at the real timeout (99 games, 495 strike rows, 5 strikes per game within +-10 of the M1 total mean; game-balanced; mean timeout 244 s into the 2H)
| source | Brier halftime -> timeout | log loss halftime -> timeout |
|---|---|---|
| L1 joint-path ladder | 0.171 -> 0.168 | 0.537 -> 0.535 |
| L3 Gaussian | 0.169 -> 0.167 | 0.536 -> 0.554 |
| direct FULL | 0.157 -> **0.146** | 0.481 -> **0.449** |
| M1 prior (pregame) | 0.216 | 0.622 |
Paired log-loss change timeout minus halftime (game bootstrap 95% CI): L1 -0.002 [-0.049, 0.050], L3 +0.019 [-0.044, 0.089], direct -0.032 [-0.076, 0.009]. None excludes zero. This run's L1 halftime log loss (0.537) is better than the prior (0.622); `DIRECT_AND_LADDER.md` found it worse (0.663 vs 0.620) on 60 games: the difference between the two is not explained here.

## What improved, what regressed (honest)
- Improved: points mean error and pinball for the home team vs the empirical baseline (EVAL 3.28 vs 3.43 MAE; pinball 1.050 vs 1.086); the persistence term adds only a sliver over the prior alone (home 1.050 vs 1.066, away slightly worse 0.981 vs 0.968; summed pinball 2.031 vs 2.034). Persistence of the possession duration is the only coefficient with any signal, as the study predicted; the gain is within noise of a 673-game sample.
- Regressed: the clock conditioning (chosen on a small hold-out) is slightly worse on EVAL than the unconditional DEV distribution (pinball 17.47 vs 17.33). Foul conditioning is a wash (-0.003 pinball home, -0.001 away). On the 99-game matched sample v2 rows are not better than v1 on timing or away points (home pts marginally better).
- Interval calibration: 90% coverage 0.91 / 0.91 / 0.92 for clock / home / away (v1 matched: 0.92 / 0.90 / 0.92); L1-recentred is too wide (0.96) on points.
- Not done: possession-simulator paths at the intermediate clock; M1 prior in place of the team-form prior for the mean; the timeout state as an input to a re-fit of the settlement forecast.
