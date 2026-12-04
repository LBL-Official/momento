# SM V1 spec 3A (opponent-adjusted strength + tempo) and 4.1 (pregame joint baseline): numbers 2026-12-03

Code `ncaab_machine/strength.py` (`ncaab-strength-1.0.0`), tests `tests/test_strength.py` (5), run `tools/v1/strength_eval.py`, outputs `~/MomentoArchive/ncaab/machine/v1/strength/` (`strength_summary.json`, `snapshots/<as_of>.json`, `prev_2025-26_full_season.json`, `joint_baseline_{carry,nocarry,dev_heldout}.parquet`). Store: the 2026-12-01 copy of ncaab_stryke.duckdb (games through 2026-11-30).

## Verified store counts (re-checked from the store, not from earlier reports)
| season | games | completed | usable (team_game, fga>0) | distinct D-I teams (conference id) | distinct team ids in games | distinct non-D-I opponents | completed D-I vs D-I | completed with a non-D-I side |
|---|---|---|---|---|---|---|---|---|
| 2024-25 | 6,299 | 6,292 | 6,292 | 364 | 702 | 338 | 5,764 | 528 |
| 2025-26 | 6,318 | 6,300 | 6,299 | 365 | 728 | 363 | 5,752 | 548 |
| 2026-27 (to 11-30) | 1,715 | 1,645 | 1,635 | 365 | 633 | 268 | 1,303 | 342 |
Plays exist for 6,135 / 6,275 / 1,633 games. Non-D-I opponents enter as conference group `NONE` (own group effect, separate coverage line above). Rosters exist for 2026-27 only (5,510 players, 361 teams). 2026-27 rows used by the model: 3,268 team-games; previous season 12,598.

## Model
Efficiency = points per 100 possessions (BOX possessions fga - oreb + tov + 0.44 fta, one definition for all seasons); tempo = log team possessions per regulation-equivalent game. Gaussian partial pooling (ridge with noise variance estimated), `eff = mu + H*venue + off[t] + def[o] + conference-group effects`, venue +1 home / -1 away / 0 neutral, `log poss = mu_p + p[t] + p[o]`. Schedule connectivity: the opponent graph of 2025-26 is one component (727 teams, 12.9 distinct opponents per team); every snapshot stores its own connectivity diagnostic. Carry-over: prior mean of a team's off/def/pace = gamma * its previous-season component, gamma = clip(g0 + g1 * returning-minutes share) with the share = minutes of last season's same-team players on the 2026-27 roster / team minutes (mean 0.13, sd 0.18: low, real transfer-portal turnover; 3,127 of 5,510 rostered players played in 2025-26, only 1,514 for the same team). Previous-season ratings come from the COMPLETE 2025-26 season, asserted to end (2026-04-06) before the first 2026-27 game (2026-11-01); they are never used for 2025-26 forecasts. The existing `featurestore/sets/ncaab_team_strength` is as-of daily (pit_known_at_ns <= 09:00 UTC cutoff, no carry-over, season starts at the league mean); its end-of-season snapshot is a full-season rating and must never be joined to a game of that season.
Every snapshot (one per as-of date) is saved with its sha256; each prediction row carries `snapshot_sha256`.

## Learned on DEV (games <= 2026-11-17, rolling origin, held-out efficiency MSE per team-game, n = 653 DEV games)
- team prior sd 4.0 pts/100, conference prior 6.0, home prior 4.0, tempo prior sd 0.03; carry-over **per team** g1 = 1.0 (gamma = returning share), g0 = 0; tempo carry gp0 = 0.6, gp1 = 1.0.
- **Conference-level carry-over hurts** (MSE 305.6 vs 295.0 with none): last year's group effects are not predictive (realignment, non-D-I mix), so conf_carry = 0.
- Per-team carry-over helps only marginally: efficiency MSE 293.1 vs 295.0 without carry (-0.6%); tempo MSE 0.00615 vs 0.00661 (-7%).
- Efficiency residual (held-out DEV): sd 17.0 pts/100 per team-game, within-game correlation of the two teams -0.21; log-possession residual sd 0.077.

## Pregame joint baseline (4.1)
Shared pace `P = poss * exp(sigma_P z0 - sigma_P^2/2)`, correlated efficiency noise (sd 17.0, rho -0.21), `home = P*e_h/100`, `away = P*e_a/100`; one row per game (`joint_baseline_carry.parquet`: means, quantiles, win prob, snapshot hash). Sampled dependence between the team scores averages +0.02 (actual in EVAL -0.05): at this sample shared pace is cancelled by the negative efficiency correlation (the residual structure was measured, not imposed).
EVAL (2026-11-18..30, 678 games), paired bootstrap, lower is better:
| metric | baseline (carry) | baseline (no carry) | carry - no carry | baseline - M1 1.1.0 | baseline - flat | baseline - market (280 lined) |
|---|---|---|---|---|---|---|
| total CRPS | 10.31 | 10.28 | +0.02 [-0.09, +0.13] | +0.18 [-0.14, +0.49] | -0.61 [-1.11, -0.10] | +0.79 [+0.40, +1.15] |
| margin CRPS | 9.33 | 9.36 | -0.03 [-0.07, +0.02] | **+1.61 [+1.11, +2.10]** | -1.54 [-2.13, -0.96] | +0.35 [+0.01, +0.66] |
| win Brier | 0.1764 | 0.1774 | -0.001 [-0.003, +0.001] | **+0.017 [+0.010, +0.024]** | -0.056 [-0.075, -0.037] | +0.007 [-0.005, +0.018] |
| win log loss | 0.517 | 0.520 | -0.003 [-0.006, +0.001] | +0.053 [+0.035, +0.070] | | |
MAE of the mean: total 14.35, margin 12.67. Mean error: total -0.64, margin -2.71 (the baseline under-predicts home margins). 90% interval coverage: total 0.90, margin 0.92.
Early season (a team with <= 4 prior games): carry-over is not better (total CRPS +0.17 [-0.03, +0.36]).

## Reading
- The simple opponent-adjusted baseline is **not worse than M1 on totals** (statistically tied) but **clearly worse on margin and win probability**; M1's possession structure (conference/home/rate effects) buys that. The baseline beats the no-information benchmark and is a legitimate floor: M1 must stay ahead of it on margin / win, which it does.
- Previous-season carry-over is not supported by this sample: tiny DEV gains, nothing on EVAL, nothing early in the season.
- Not done: tempo/efficiency by half; chained multi-season priors (2024-25 into 2025-26); incoming-transfer role carry-over and coaching changes (roster session); discrete score distribution (samples are continuous); an overtime-aware score model.
