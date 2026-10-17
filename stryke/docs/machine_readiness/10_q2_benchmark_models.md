# Q2 Statistical Benchmark Models

Source: `state/readiness/q2b-*.json` (`stryke.q2.benchmarks.run`, `GET /api/readiness/benchmarks`), frozen forecasts in `q2_forecasts`, family ablation `state/readiness/ablation-M7_full-*.json`.

## Models

Each model is a ridge regression (λ = 1 on standardised columns, fixed — never tuned on scored games) of a team's Q2 points on cutoff-eligible features (own and `opp_*`), two rows per game, plus a bivariate Gaussian for (home, away) whose covariance is the paired training-residual covariance — so the home/away dependence `ρ` is estimated, not assumed.

| model | families |
|---|---|
| M1 league | league mean as of the date (no fit beyond the residual scale) |
| M2 team | team expanding Q2 for / against |
| M3 last-10 | rolling last-10 Q2 for / against |
| M4 strength | league + team + offence / defence PPP, pace, previous season, home, rest |
| M5 Q1 | M4 + 23 Q1 evidence columns (assimilation) |
| M6 lineup / injury | M5 + injury-report counts + rotation-forecast features (`rot_*`, acceptance games) |
| M7 full | M6 + advanced inputs (`adv_*`: opener xPPP, usage entropy, xSV, TOV rate, OREB rate; acceptance games) |

Missing features are mean-imputed with a per-family missing indicator (injury coverage before 2019-20; `rot_*` / `adv_*` outside the acceptance subset).

## Scoring

MAE (home, away, margin, total); CRPS of margin and total (closed-form Gaussian); bivariate log score; 50 / 80 / 90 % interval coverage; PIT histograms; Brier of P(home outscores away in Q2) and P(|margin change| ≥ 5) with reliability; realised residual correlation vs the model ρ; game-clustered bootstrap intervals of each model's improvement over M1 — pooled and by season, replay tier, Q1-margin state, home team.

## Smoke result (test 2025-26, train 2024-25, 1,227 games)

| model | MAE margin | CRPS margin | CRPS total | log score | cov80 margin | Brier P(home wins Q2) |
|---|---|---|---|---|---|---|
| M1 | 6.99 | 4.93 | 4.77 | −6.453 | 0.77 | 0.250 |
| M4 | 6.82 | 4.82 | 4.72 | −6.421 | 0.78 | 0.243 |
| M5 | 6.77 | 4.79 | 4.74 | −6.418 | 0.76 | 0.241 |

M5 vs M1: CRPS(margin) −0.139 [−0.200, −0.065] (significant); CRPS(total) −0.030 [−0.088, +0.025] (not significant); Brier −0.0085 [−0.0134, −0.0025]. Q1 evidence improves the margin forecast, not the total. Residual ρ ≈ 0.05 in training; realised residual correlation on test ≈ 0.00: home and away Q2 scoring are close to independent after conditioning, which MACHINE may use but must re-check per release.

## Family ablation

`QB.ablation(seasons, "M7_full", gids)` refits M7 without each family on the same games and reports the change in CRPS / MAE / log score with CIs ("positive delta = worse without the family"). Results live in the acceptance run (`ablation_q2.json`).

## Pre-MACHINE update (benchmarks 1.1.0)

- **Families** match the mandate: rotation (`rot_exp_scoring_rate`, bench share, foul trouble, opening entropy), lineup (opener strength, top-five probability), usage (bundle usage entropy), shot (bundle expected shot value), efficiency (bundle xPPP, turnover / free-throw / offensive-rebound rates), temporal (recent-form deviations), injury (report counts), q1 (assimilation evidence). M6 = M5 + injury + rotation + lineup; M7 = M6 + usage + shot + efficiency + temporal.
- **Full population.** The rot_* / adv_* features are computed for every eligible game by `q2/enrich.py` (offline read-only workers; merged into `q2_features`), so M6/M7 train and test on the whole archive, not on acceptance games.
- **Q1 ladder.** M4 (pregame) → M4b (+ Q1 score) → M4c (+ Q1 box) → M5 (full assimilation) → M6 → M7.
- **Independence variant.** `M5_q1_rho0` uses the same fit with ρ = 0.
- **Targets** exclude games failing `eligible_reconstructed`.
- **Season phase.** Every scored game is tagged by the fewer prior games of the two teams (0–9, 10–15, 16–30, 31–50, 51+); results by phase and comparisons against M5 are reported.
- **Selection rule.** M7 (or M6) replaces M5 as the production Q2 scoring benchmark only if its held-out CRPS improvement over M5 is significant; otherwise M5 stays and the advanced families remain research inputs.
