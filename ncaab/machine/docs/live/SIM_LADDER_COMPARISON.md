# Possession simulator vs the other halftime ladder sources (2026-12-04)

Research only. Script `ldirect/evaluate_sim_ladder.py`; raw output `~/MomentoArchive/ncaab/machine/live/direct/sim_ladder_eval.json` (summary, 300 strike rows, per-game rows).
Same 60 EVAL games, HALFTIME checkpoints and 5 strikes per game (half-integers within +-10 of the M1 total mean, step 5) as `ldirect/evaluate_ladder.py`;
L1 / direct FULL / L3 / M1-pregame probabilities are the saved rows of `ladder_eval.json` (strikes and outcomes asserted equal). Game-balanced (5 rows per game).
4000 paths per game and source; sim started at the 2H opening with the real halftime score (`sim.api.start_from_state`).

## Sources
- **sim-default**: `sim.api.calibrate` to the M1 contract (mu_home/away = (total_mu +- margin_mu)/2, pace = contract.pace), default eff_sigma 0.09 / eff_common 0.05. Calibrated from the tip, not from the halftime state.
- **sim-latent**: that Tilt moved by the live Bayesian posterior (`lcommon.core.prepare(snap).lat`):
  - `pm_mult[i] = T0.pm_mult[i] * (1 + eff_i_mean / 0.8)` (same FG_SHARE convention as L1)
  - `dur_scale = T0.dur_scale / (1 + pace_mean)` (same as L1)
  - `eff_sigma = sqrt((eff_h_sd^2 + eff_a_sd^2)/2) / 0.8` (posterior sd as a log-sd of the make multiplier); `eff_common` unchanged (0.05); `pace_sigma = pace_sd`. Availability shifts not applied (snapshots carry none).
  - Mean posterior over games: eff_h -0.004, eff_a +0.004, pace -0.012; mean sd eff 0.099, pace 0.063.
- Ladder adapter check: `lcommon.ladder.paths_from_sim` + `ladder` vs `sim.api.ladder` on the same paths: max abs difference in p_over = **0.0** (all 600 source-strike pairs).

## Strike scores (60 games, 300 rows)
| source | Brier | log loss | mean p(over) |
|---|---|---|---|
| direct FULL | 0.1787 | 0.5492 | 0.642 |
| sim-default | 0.1815 | 0.5469 | 0.537 |
| sim-latent | 0.1935 | 0.5817 | 0.509 |
| L3 | 0.2049 | 0.6576 | 0.456 |
| L1 | 0.2097 | 0.6630 | 0.446 |
| M1 pregame | 0.2151 | 0.6204 | 0.500 |
Observed over rate at these strikes: 0.620.

Paired differences vs direct FULL (positive = worse than direct; game-clustered bootstrap, 2000 reps, 95 % CI):
| source | d log loss | CI | d Brier | CI |
|---|---|---|---|---|
| sim-default | -0.002 | [-0.065, +0.057] | +0.003 | [-0.019, +0.024] |
| sim-latent | +0.032 | [-0.038, +0.099] | +0.015 | [-0.010, +0.039] |
| L1 | +0.114 | [+0.008, +0.226] | +0.031 | [-0.005, +0.067] |
| L3 | +0.108 | [+0.002, +0.221] | +0.026 | [-0.009, +0.060] |
| M1 pregame | +0.071 | [-0.079, +0.205] | +0.036 | [-0.015, +0.084] |
sim-latent vs sim-default: d log loss +0.035 [+0.003, +0.070], d Brier +0.012 [0.000, +0.024] (latent update worse).

## Remaining total (incl. OT), 60 games
| source | MAE of mean | bias (mean - actual) | CRPS |
|---|---|---|---|
| direct FULL | 10.52 | +0.41 | 7.69 |
| sim-default | 10.81 | -3.80 | 7.93 |
| sim-latent | 11.51 | -4.69 | 8.31 |
| L3 | 12.22 | -7.57 | 8.88 |
| L1 | 12.35 | -7.70 | 9.03 |
| M1 pregame | 12.85 | -5.28 | 9.30 |
CRPS paired vs direct: sim-default +0.24 [-0.55, +1.00]; sim-latent +0.62 [-0.24, +1.44]; L1 +1.34 [+0.01, +2.59]; L3 +1.19 [-0.07, +2.39]; M1 +1.61 [-0.18, +3.42].

## P(OT)
Observed 3 of 60 (5.0 %). Mean P(tied after regulation): sim-default 2.5 %, sim-latent 2.3 %, L1 2.0 %. Sim-default Brier 0.0472 vs 0.0475 for the constant observed rate: no information either way (3 events).

## Reading (no edge claim)
- Strongest individual model on this sample: direct FULL (best Brier, best remaining-total MAE / CRPS, only unbiased source). Sim-default is statistically indistinguishable from it (its log loss is nominally lower, Brier higher; both CIs span 0) and clearly the best of the simulation sources.
- Every simulation / Gaussian source under-forecasts the 2H total at these strikes (bias -3.8 to -7.7 points; mean p(over) 0.45-0.54 vs 0.62 observed); the sim is the least biased of them. Sample is 60 games, 2026-27 early season; the bias may be sample-specific.
- Updating the sim with the live latent posterior made it worse (CI on the difference excludes 0 on log loss, narrowly); the posterior's mean tilts are tiny at halftime, so the change mostly comes from the added eff/pace variance and the pace shift. Not tuned further.
- Differences among sim-default, sim-latent and direct are within the bootstrap noise of 60 games; nothing here supports ranking for deployment, and none of this is tested against prices.
