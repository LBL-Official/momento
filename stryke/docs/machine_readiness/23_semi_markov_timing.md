# Semi-Markov Timing Models

Game clock and wall clock are different quantities: free throws, timeouts, reviews and substitutions consume wall-clock time but no game clock. The kernel models game-clock elapsed time only; wall-clock gaps are summarised separately per class (`wall_clock_summary`) and never consumed as game clock.

## Timing in the kernel

`P(class, Δ | S) = Π_{u<b} (1 − Σ_c h_c(u|S)) · h_c(b|S)` over bins of 0, 0.5–2.5, 2.5–4.5, …, 24.5–35.5, 35.5+ seconds; the bin containing the remaining clock is truncated and the surviving mass is `PERIOD_END` (censoring near the quarter end). Timing is conditional on the class, phase, origin, shot-clock proxy, Q2 clock and margin — not independent of what happens.

## Derived durations

Possession duration and the time between a team's scores are scored as their own life tables (censored at the quarter end), conditional on origin × Q2 clock × margin (possessions) or Q2 clock (scoring), against the pooled table: log loss, MAE of the median, 80% bin coverage.

## Evaluation

Timing CRPS and MAE of the median given the realised class; randomised PIT histogram (a flat histogram means calibrated timing); comparison with the independent-timing baseline. A model that matches average Q2 points with wrong event timing is not sufficient for first-passage research; these numbers are the timing evidence.
