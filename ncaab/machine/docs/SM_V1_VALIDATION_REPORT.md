# SM V1 section 6: validation report (checkpoint level), 2026-12-04

Protocol frozen BEFORE scoring: `docs/models/validation/protocol.json` + `protocol_checkpoint_addendum.json` (sha256 in `MANIFEST.sha256`). Data: supervisor holdout replay batch, **141 games, all dated 2026-11-28..11-30 inside EXPOSED_TEST** (not untouched: the M5-M8 work and the M1 report scored 11-18..11-30 before; the SEALED_TEST >= 12-02 has no games). Predictions: `predictions_holdout/predictions.jsonl` (hash-chained, 4,407 rows, originals). Code `backend/tools/v1/sm_checkpoint_eval.py`, numbers `validation/checkpoint_results.json`. Replay is **event-time**; receipt times are reconstructed, not recorded.

## Findings
1. **Pregame:** independent SM (M1, M5) is not distinguishable from the Kalshi midpoint (+0.025 to +0.028 log loss, CIs include 0) and both beat the Elo baseline; M5 is nominally ahead of M1. The SM-market blend equals Kalshi (weights fit on DEV give the SM almost no weight). No edge is claimed.
2. **Checkpoints:** every live arm is far better than carrying its pregame forecast forward (about -0.12 to -0.14 log loss, CIs below 0): the live updates do what a score-aware forecast must. But against the simple score-state baseline (current margin plus the remaining fraction of the Elo margin) the gain is small and **not significant** (halftime -0.03 [-0.09, +0.02], media timeout -0.015 [-0.07, +0.03]); at halftime the baseline already scores 0.31-0.32 log loss. The live methods are not shown to beat a simple score-aware baseline on these 138 games.
3. **Regressions to note:** M5xL7 (particle regimes) is worse than the other live methods in log loss and margin MAE; total-interval coverage of L3/L4/L5 at media_2h is low (0.75-0.79 at the 90% level); total MAE of every live arm is worse than the ELO-state baseline's at media_2h (10.2 vs 10.7-11.2). M6/M7/M8 pregame are no better than M5.
4. **Not run:** strike ladder metrics (no ladder or strike quotes in the export), Kalshi at checkpoints, foul/FT and endgame ablation steps (L6 and an endgame arm are not in the batch), SM-market blend at checkpoints.

## What this can and cannot say
* 141 games on three consecutive days is a small, schedule-correlated sample (76 / 50 / 15 games); paired CIs are wide and the bootstrap resamples games independently.
* M6 and M7 margin, and M6/M7/M8 total, are DERIVED team-level fields (probit of p_home; M5 ridge total), not the models' own outputs: their identical total columns are M5's total. Only the win-probability columns are their own.
* **No Kalshi quote exists at halftime / first-2H-media-timeout** (candles only at pregame/closing), and **no listed-strike quotes or ladder probabilities are in the export** (ladder null in every game file). So: the market arm and the SM-market blend are pregame-only; strike Brier/log loss, strike coverage and matched-strike comparisons are **NOT RUN**. A stale pregame Kalshi mid is shown at checkpoints as a labelled reference only.
* Baseline residual sds at checkpoints were fitted on TRAIN+DEV games only: halftime margin sd 12.38 / total sd 12.57 (n 954); media_2h margin sd 10.60 / total sd 11.22 (n 951).
* Coverage: checkpoints available {'halftime': 138, 'media_2h': 138} of 141; Kalshi at-forecast quotes 117, closing 117 (age at forecast p50/p90/max {'50': 0.0, '90': 30.0, '100': 180.0} minutes); game classes {'D1_VS_D1': 118, 'D1_VS_NONDI': 23}; games without a PIT Elo (dropped by the box filter): ['401928625', '401929182'].

## 1. Pregame checkpoint (matched on M1, M5, Elo and a Kalshi at-forecast mid: n = 115)
| arm | n | log_loss | brier | margin_MAE | margin_CRPS | margin_cov90 | total_MAE | total_CRPS | total_cov90 |
|---|---|---|---|---|---|---|---|---|---|
| ELO baseline | 115 | 0.570 | 0.190 | 14.553 |  |  |  |  |  |
| M1 | 115 | 0.486 | 0.162 | 9.447 | 6.754 | 0.974 | 15.437 | 11.004 | 0.861 |
| M2 | 115 | 0.538 | 0.179 | 10.017 | 7.244 | 0.930 | 15.876 | 11.224 | 0.904 |
| M3 | 115 | 0.556 | 0.187 | 10.421 | 7.535 | 0.904 | 16.852 | 11.934 | 0.852 |
| M4 | 115 | 0.501 | 0.166 | 10.121 | 7.242 | 0.939 | 16.965 | 12.365 | 0.757 |
| M5 | 115 | 0.483 | 0.160 | 9.235 | 6.622 | 0.957 | 15.691 | 11.210 | 0.870 |
| M6 | 115 | 0.529 | 0.180 | 9.774 | 7.118 | 0.896 | 15.691 | 11.210 | 0.870 |
| M7 | 115 | 0.624 | 0.219 | 11.498 | 8.256 | 0.826 | 15.691 | 11.210 | 0.870 |
| M8 | 115 | 0.614 | 0.213 | 11.163 | 8.021 | 0.939 | 15.691 | 11.210 | 0.870 |
| KALSHI at forecast | 115 | 0.458 | 0.152 |  |  |  |  |  |  |
| KALSHI at close (ref) | 115 | 0.450 | 0.149 |  |  |  |  |  |  |
| SM-KALSHI blend (M5xKalshi) | 115 | 0.460 | 0.153 |  |  |  |  |  |  |

Paired log-loss differences (arm minus reference, negative = arm better, game bootstrap):
| pair | mean diff | 95% CI | n |
|---|---|---|---|
| pregame M1 - Kalshi | +0.0275 | [-0.023, +0.075] | 115 |
| pregame M5 - Kalshi | +0.0249 | [-0.015, +0.063] | 115 |
| pregame ELO baseline - Kalshi | +0.1114 | [+0.049, +0.182] | 115 |
| pregame M5 - ELO | -0.0865 | [-0.160, -0.018] | 115 |
| pregame blend - Kalshi | +0.0018 | [-0.003, +0.007] | 115 |
| pregame M5 - M1 | -0.0026 | [-0.039, +0.035] | 115 |

Independent SM on its **full** pregame sample (all 141 where it forecast):
| arm | n | log loss | Brier | margin MAE | total MAE |
|---|---|---|---|---|---|
| ELO baseline | 139 | 0.511 | 0.166 | 15.528 |  |
| M1 | 141 | 0.414 | 0.137 | 9.727 | 14.996 |
| M2 | 141 | 0.488 | 0.159 | 10.602 | 15.848 |
| M3 | 141 | 0.519 | 0.171 | 12.040 | 16.260 |
| M4 | 141 | 0.439 | 0.144 | 11.198 | 16.352 |
| M5 | 141 | 0.412 | 0.136 | 9.604 | 14.950 |
| M6 | 130 | 0.497 | 0.167 | 10.827 | 15.080 |
| M7 | 130 | 0.598 | 0.207 | 13.107 | 15.080 |
| M8 | 130 | 0.586 | 0.201 | 12.316 | 15.080 |

## 2. Halftime checkpoint (matched on baseline + M5xL2 + M1xL2: n = 138)
| arm | n | log_loss | brier | margin_MAE | margin_CRPS | margin_cov90 | margin_w90 | total_MAE | total_CRPS | total_cov90 |
|---|---|---|---|---|---|---|---|---|---|---|
| ELO-state baseline | 138 | 0.316 | 0.102 | 9.754 | 6.667 | 0.906 | 40.736 | 11.417 | 8.239 | 0.877 |
| M1xL2 | 138 | 0.281 | 0.093 | 7.799 | 5.417 | 0.949 | 35.683 | 11.645 | 8.377 | 0.870 |
| M1xL3 | 138 | 0.281 | 0.093 | 7.882 | 5.465 | 0.949 | 36.316 | 11.766 | 8.523 | 0.841 |
| M1xL4 | 138 | 0.281 | 0.093 | 7.822 | 5.430 | 0.949 | 35.704 | 11.843 | 8.619 | 0.833 |
| M1xL5 | 138 | 0.281 | 0.093 | 7.882 | 5.465 | 0.949 | 36.316 | 11.766 | 8.523 | 0.841 |
| M1xL7 | 138 | 0.291 | 0.093 | 8.487 | 5.911 | 0.978 | 43.553 | 12.154 | 8.692 | 0.891 |
| M1xL8 | 138 | 0.283 | 0.090 | 9.478 |  |  |  |  |  |  |
| M5xL2 | 138 | 0.285 | 0.096 | 7.765 | 5.412 | 0.949 | 36.179 | 11.188 | 8.070 | 0.884 |
| M5xL3 | 138 | 0.284 | 0.095 | 7.830 | 5.452 | 0.949 | 36.844 | 11.286 | 8.171 | 0.833 |
| M5xL4 | 138 | 0.285 | 0.096 | 7.777 | 5.416 | 0.942 | 36.213 | 11.361 | 8.243 | 0.826 |
| M5xL5 | 138 | 0.284 | 0.095 | 7.830 | 5.452 | 0.949 | 36.844 | 11.286 | 8.171 | 0.833 |
| M5xL7 | 138 | 0.297 | 0.096 | 8.466 | 5.912 | 0.986 | 44.327 | 11.738 | 8.464 | 0.884 |
| M5xL8 | 138 | 0.283 | 0.090 | 9.478 |  |  |  |  |  |  |
| M5 pregame carried forward | 138 | 0.407 | 0.134 |  |  |  |  |  |  |  |
| M1 pregame carried forward | 138 | 0.411 | 0.136 |  |  |  |  |  |  |  |
| KALSHI pregame mid (STALE reference, hours old) | 114 | 0.456 | 0.151 |  |  |  |  |  |  |  |

Paired log-loss differences (negative = arm better):
| pair | mean diff | 95% CI |
|---|---|---|
| halftime M1xL2 - ELO-state baseline | -0.0353 | [-0.091, +0.017] |
| halftime M5xL2 - ELO-state baseline | -0.0314 | [-0.088, +0.024] |
| halftime M5xL3 - ELO-state baseline | -0.0318 | [-0.088, +0.024] |
| halftime M5xL4 - ELO-state baseline | -0.0307 | [-0.087, +0.025] |
| halftime M5xL5 - ELO-state baseline | -0.0318 | [-0.088, +0.024] |
| halftime M5xL7 - ELO-state baseline | -0.0188 | [-0.078, +0.039] |
| halftime M5xL8 - ELO-state baseline | -0.0330 | [-0.079, +0.010] |
| halftime M5xL2 - M5 pregame carried forward | -0.1227 | [-0.188, -0.058] |
| halftime M5xL3 - M5 pregame carried forward | -0.1231 | [-0.189, -0.058] |
| halftime M5xL4 - M5 pregame carried forward | -0.1220 | [-0.188, -0.057] |
| halftime M5xL5 - M5 pregame carried forward | -0.1231 | [-0.189, -0.058] |
| halftime M5xL7 - M5 pregame carried forward | -0.1101 | [-0.177, -0.045] |
| halftime M5xL8 - M5 pregame carried forward | -0.1243 | [-0.195, -0.057] |
| halftime M1xL2 - M1 pregame carried forward | -0.1301 | [-0.196, -0.064] |

## 3. First observed second-half media timeout checkpoint (matched on baseline + M5xL2 + M1xL2: n = 138)
| arm | n | log_loss | brier | margin_MAE | margin_CRPS | margin_cov90 | margin_w90 | total_MAE | total_CRPS | total_cov90 |
|---|---|---|---|---|---|---|---|---|---|---|
| ELO-state baseline | 138 | 0.291 | 0.094 | 8.641 | 5.900 | 0.928 | 34.888 | 10.221 | 7.350 | 0.841 |
| M1xL2 | 138 | 0.276 | 0.089 | 7.383 | 5.179 | 0.899 | 30.520 | 11.011 | 8.056 | 0.826 |
| M1xL3 | 138 | 0.276 | 0.089 | 7.445 | 5.218 | 0.899 | 31.084 | 11.156 | 8.277 | 0.775 |
| M1xL4 | 138 | 0.276 | 0.089 | 7.394 | 5.184 | 0.899 | 30.564 | 11.226 | 8.362 | 0.754 |
| M1xL5 | 138 | 0.276 | 0.089 | 7.445 | 5.218 | 0.899 | 31.084 | 11.156 | 8.277 | 0.775 |
| M1xL7 | 138 | 0.288 | 0.094 | 7.962 | 5.607 | 0.935 | 36.829 | 11.674 | 8.429 | 0.855 |
| M1xL8 | 138 | 0.273 | 0.087 | 8.775 |  |  |  |  |  |  |
| M5xL2 | 138 | 0.275 | 0.091 | 7.277 | 5.162 | 0.891 | 30.876 | 10.673 | 7.742 | 0.848 |
| M5xL3 | 138 | 0.276 | 0.091 | 7.346 | 5.206 | 0.913 | 31.480 | 10.847 | 7.951 | 0.790 |
| M5xL4 | 138 | 0.277 | 0.091 | 7.287 | 5.171 | 0.891 | 30.944 | 10.879 | 8.016 | 0.783 |
| M5xL5 | 138 | 0.276 | 0.091 | 7.346 | 5.206 | 0.913 | 31.480 | 10.847 | 7.951 | 0.790 |
| M5xL7 | 138 | 0.295 | 0.097 | 7.964 | 5.670 | 0.949 | 37.685 | 11.329 | 8.172 | 0.884 |
| M5xL8 | 138 | 0.273 | 0.087 | 8.775 |  |  |  |  |  |  |
| M5 pregame carried forward | 138 | 0.407 | 0.134 |  |  |  |  |  |  |  |
| M1 pregame carried forward | 138 | 0.411 | 0.136 |  |  |  |  |  |  |  |
| KALSHI pregame mid (STALE reference, hours old) | 114 | 0.456 | 0.151 |  |  |  |  |  |  |  |

Paired log-loss differences (negative = arm better):
| pair | mean diff | 95% CI |
|---|---|---|
| media_2h M1xL2 - ELO-state baseline | -0.0151 | [-0.064, +0.034] |
| media_2h M5xL2 - ELO-state baseline | -0.0167 | [-0.068, +0.033] |
| media_2h M5xL3 - ELO-state baseline | -0.0150 | [-0.066, +0.034] |
| media_2h M5xL4 - ELO-state baseline | -0.0143 | [-0.065, +0.034] |
| media_2h M5xL5 - ELO-state baseline | -0.0150 | [-0.066, +0.034] |
| media_2h M5xL7 - ELO-state baseline | +0.0040 | [-0.051, +0.056] |
| media_2h M5xL8 - ELO-state baseline | -0.0184 | [-0.059, +0.022] |
| media_2h M5xL2 - M5 pregame carried forward | -0.1329 | [-0.215, -0.049] |
| media_2h M5xL3 - M5 pregame carried forward | -0.1312 | [-0.214, -0.047] |
| media_2h M5xL4 - M5 pregame carried forward | -0.1306 | [-0.214, -0.046] |
| media_2h M5xL5 - M5 pregame carried forward | -0.1312 | [-0.214, -0.047] |
| media_2h M5xL7 - M5 pregame carried forward | -0.1122 | [-0.196, -0.028] |
| media_2h M5xL8 - M5 pregame carried forward | -0.1347 | [-0.221, -0.048] |
| media_2h M1xL2 - M1 pregame carried forward | -0.1348 | [-0.219, -0.046] |

## 4. Breakdowns (primary live arm M5xL2; paired log loss vs ELO-state baseline and vs M5 pregame carried forward; negative = M5xL2 better; n shown; margin MAE of M5xL2)

### halftime
| dimension | level | n | M5xL2 LL | baseline LL | pregame-carried LL | M5xL2 - baseline | M5xL2 - pregame | margin MAE |
|---|---|---|---|---|---|---|---|---|
| game_class | D1_VS_D1 | 115 | 0.334 | 0.368 | 0.486 | -0.033 | -0.152 | 7.74 |
| game_class | D1_VS_NONDI | 23 | 0.037 | 0.058 | 0.013 | -0.021 | +0.024 | 7.89 |
| conference_game | non-conference | 138 | 0.285 | 0.316 | 0.407 | -0.031 | -0.123 | 7.76 |
| venue | home/away | 118 | 0.244 | 0.273 | 0.371 | -0.029 | -0.127 | 7.76 |
| venue | neutral | 20 | 0.527 | 0.571 | 0.624 | -0.044 | -0.097 | 7.81 |
| day | 2026-11-28 | 75 | 0.301 | 0.369 | 0.453 | -0.069 | -0.153 | 7.14 |
| day | 2026-11-29 | 49 | 0.290 | 0.285 | 0.408 | +0.005 | -0.118 | 8.93 |
| day | 2026-11-30 | 14 | 0.179 | 0.138 | 0.159 | +0.042 | +0.021 | 7.06 |
| mismatch |M5 pregame margin| | 10-20 | 32 | 0.202 | 0.204 | 0.327 | -0.002 | -0.125 | 8.07 |
| mismatch |M5 pregame margin| | <10 | 70 | 0.451 | 0.505 | 0.641 | -0.054 | -0.190 | 7.25 |
| mismatch |M5 pregame margin| | >=20 | 36 | 0.035 | 0.048 | 0.024 | -0.013 | +0.011 | 8.50 |
| scoring pace vs pregame expectation (tercile) | fast (high) | 46 | 0.248 | 0.247 | 0.374 | +0.002 | -0.126 | 7.59 |
| scoring pace vs pregame expectation (tercile) | middle | 46 | 0.234 | 0.271 | 0.388 | -0.037 | -0.153 | 7.72 |
| scoring pace vs pregame expectation (tercile) | slow (low) | 46 | 0.372 | 0.430 | 0.460 | -0.059 | -0.089 | 7.99 |
| margin_now | blowout (>=15) | 34 | 0.006 | 0.049 | 0.186 | -0.042 | -0.180 | 7.13 |
| margin_now | close (<=5) | 40 | 0.670 | 0.662 | 0.701 | +0.008 | -0.031 | 8.12 |
| margin_now | middle | 64 | 0.192 | 0.242 | 0.341 | -0.050 | -0.150 | 7.88 |
| bonus_state | a team in bonus (>=7 fouls) | 102 | 0.346 | 0.371 | 0.455 | -0.026 | -0.109 | 7.88 |
| bonus_state | no bonus | 36 | 0.111 | 0.159 | 0.273 | -0.048 | -0.161 | 7.45 |
| input_flags | availability unreported | 138 | 0.285 | 0.316 | 0.407 | -0.031 | -0.123 | 7.76 |

### media_2h
| dimension | level | n | M5xL2 LL | baseline LL | pregame-carried LL | M5xL2 - baseline | M5xL2 - pregame | margin MAE |
|---|---|---|---|---|---|---|---|---|
| game_class | D1_VS_D1 | 115 | 0.322 | 0.342 | 0.486 | -0.019 | -0.164 | 7.56 |
| game_class | D1_VS_NONDI | 23 | 0.035 | 0.039 | 0.013 | -0.005 | +0.022 | 5.88 |
| conference_game | non-conference | 138 | 0.275 | 0.291 | 0.407 | -0.017 | -0.133 | 7.28 |
| venue | home/away | 118 | 0.235 | 0.248 | 0.371 | -0.013 | -0.135 | 7.24 |
| venue | neutral | 20 | 0.505 | 0.543 | 0.624 | -0.038 | -0.119 | 7.48 |
| day | 2026-11-28 | 75 | 0.276 | 0.328 | 0.453 | -0.051 | -0.177 | 6.80 |
| day | 2026-11-29 | 49 | 0.297 | 0.275 | 0.408 | +0.023 | -0.111 | 8.39 |
| day | 2026-11-30 | 14 | 0.187 | 0.154 | 0.159 | +0.033 | +0.028 | 5.94 |
| mismatch |M5 pregame margin| | 10-20 | 32 | 0.191 | 0.167 | 0.327 | +0.024 | -0.136 | 8.98 |
| mismatch |M5 pregame margin| | <10 | 70 | 0.428 | 0.475 | 0.641 | -0.047 | -0.213 | 6.98 |
| mismatch |M5 pregame margin| | >=20 | 36 | 0.050 | 0.043 | 0.024 | +0.006 | +0.026 | 6.35 |
| scoring pace vs pregame expectation (tercile) | fast (high) | 46 | 0.195 | 0.191 | 0.330 | +0.003 | -0.136 | 7.17 |
| scoring pace vs pregame expectation (tercile) | middle | 46 | 0.290 | 0.295 | 0.423 | -0.005 | -0.133 | 6.07 |
| scoring pace vs pregame expectation (tercile) | slow (low) | 46 | 0.339 | 0.387 | 0.469 | -0.048 | -0.130 | 8.59 |
| margin_now | blowout (>=15) | 49 | 0.004 | 0.022 | 0.217 | -0.018 | -0.213 | 7.30 |
| margin_now | close (<=5) | 32 | 0.617 | 0.641 | 0.626 | -0.024 | -0.009 | 6.87 |
| margin_now | middle | 57 | 0.315 | 0.327 | 0.448 | -0.012 | -0.133 | 7.49 |
| bonus_state | a team in bonus (>=7 fouls) | 1 | 0.222 | 0.161 | 0.472 | +0.061 | -0.250 | 0.19 |
| bonus_state | no bonus | 137 | 0.275 | 0.292 | 0.407 | -0.017 | -0.132 | 7.33 |
| input_flags | availability unreported | 138 | 0.275 | 0.291 | 0.407 | -0.017 | -0.133 | 7.28 |

Pregame breakdowns on the 114-game Kalshi-matched set (conference vs cross, venue, mismatch, roster continuity, input coverage, market freshness, season part): see `VALIDATION.md` (earlier, pregame-only); in this batch the Kalshi-matched games are D-I vs D-I and recent, so conference / non-D-I / stale-quote cells have n too small to report (rolled into the tables above where they exist).

## 5. Ablation on the same games (halftime matched set)
| step | n | log loss | Brier | paired vs reference |
|---|---|---|---|---|
| 1 strength + pace: M5 pregame, availability off | 138 | 0.4058 | 0.1338 |  |
| 2 + roster/minutes proxy: M5 pregame, recency availability | 138 | 0.4074 | 0.1344 | +0.0017 [-0.001, +0.005] |
| 3 (closest) matchup features: M2 pregame | 138 | 0.4746 | 0.1525 |  |
| 3 (closest) matchup features: M3 pregame | 138 | 0.5028 | 0.1636 |  |
| 3 (closest) matchup features: M4 pregame | 138 | 0.4248 | 0.1386 |  |
| 4 + live pace/efficiency: M5xL3 at halftime | 138 | 0.2843 | 0.0954 | -0.1231 [-0.189, -0.058] |
| 4b M5xL2 at halftime | 138 | 0.2847 | 0.0958 | -0.1227 [-0.188, -0.058] |
| 4c M5xL7 at halftime | 138 | 0.2973 | 0.0963 | -0.1101 [-0.177, -0.045] |
| 4d M5xL8 at halftime | 138 | 0.2831 | 0.0897 | -0.1243 [-0.195, -0.057] |
| 5 foul/FT and 6 endgame | | | | NOT RUN: L6 (lineup/foul-aware) is not in the exported batch and no endgame variant exists as a separate arm |
