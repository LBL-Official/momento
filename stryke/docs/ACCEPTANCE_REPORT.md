# STRYKE Phase II — quantitative verification and acceptance audit

All numbers are chronological holdouts (train = first 80% of game dates, score = the rest); differences in log loss carry 95% game-clustered bootstrap intervals (600 resamples). Negative Δ = the first model is better. Store engine recon-1.0.2 (and-one possessions labelled made-FG).

## 1. Predictive performance per model

| model | season | holdout (games / obs) | baseline | full | Δ (full − baseline) | 95% CI | ECE | classification |
|---|---|---|---|---|---|---|---|---|
| shot make P(make) | 2024-25_regular | 262 / 46661 | player-only 0.6409 (league 0.6425) | 0.6402 | -0.00062 | [-0.00095, -0.00029] | 0.0111 | VALIDATED |
| shot make, player ability vs league | 2024-25_regular | — | league 0.6425 | player 0.6409 | -0.00166 | [-0.00223, -0.00109] | 0.0075 | VALIDATED |
| shot selection P(zone) | 2024-25_regular | 262 / 46661 | player-only 1.4659 (league 1.5853) | 1.4603 | -0.00557 | [-0.00682, -0.00436] | rim-share ECE 0.0089 | VALIDATED |
| usage P(player ends possession) | 2024-25_regular | 262 / 51245 | player shares 1.5756 (uniform 1.6094) | 1.5723 | -0.00334 | [-0.00434, -0.00246] | 0.0050 | VALIDATED |
| usage on never-seen fives | 2024-25_regular | 27532 poss | player 1.5785 | 1.5741 | -0.00437 | [-0.00587, -0.00305] | — | VALIDATED |
| possession outcome P(FGA/FT/TOV) | 2024-25_regular | 262 / 51245 | league rates 0.6839 | 0.6800 | -0.00394 | [-0.00505, -0.00287] | TOV 0.0031 / FT 0.0019 | VALIDATED |
| OREB continuation | 2024-25_regular | 21630 misses | league 0.5999 | 0.5935 | -0.00644 | (not bootstrapped) | — | EXPERIMENTAL |
| shot make P(make) | 2025-26_regular | 267 / 47508 | player-only 0.6383 (league 0.6402) | 0.6381 | -0.00019 | [-0.00061, +0.00018] | 0.0099 | EXPERIMENTAL |
| shot make, player ability vs league | 2025-26_regular | — | league 0.6402 | player 0.6383 | -0.00196 | [-0.00247, -0.00146] | 0.0046 | VALIDATED |
| shot selection P(zone) | 2025-26_regular | 267 / 47508 | player-only 1.4650 (league 1.5868) | 1.4585 | -0.00655 | [-0.00754, -0.00548] | rim-share ECE 0.0142 | VALIDATED |
| usage P(player ends possession) | 2025-26_regular | 267 / 52631 | player shares 1.5755 (uniform 1.6094) | 1.5713 | -0.00416 | [-0.00501, -0.00324] | 0.0032 | VALIDATED |
| usage on never-seen fives | 2025-26_regular | 28652 poss | player 1.5800 | 1.5746 | -0.00537 | [-0.00665, -0.00398] | — | VALIDATED |
| possession outcome P(FGA/FT/TOV) | 2025-26_regular | 267 / 52631 | league rates 0.7075 | 0.7029 | -0.00456 | [-0.00551, -0.00348] | TOV 0.0049 / FT 0.0049 | VALIDATED |
| OREB continuation | 2025-26_regular | 21671 misses | league 0.6051 | 0.5972 | -0.00796 | (not bootstrapped) | — | EXPERIMENTAL |

### Defensive personnel features
The defensive model is not a predictor on its own; its value is measured by ablation (section 3): removing the defensive-personnel features from each model and re-scoring the same holdout.

### xPPP (expected points per possession)

- 2024-25_regular: 400 lineup-state groups (≥ 12 poss): weighted RMSE model 0.3056 vs league mean 0.3106; mean xPPP 1.133 vs observed 1.132; corr 0.157 (served bundle, in-sample groups — the pregame test is the out-of-sample check).
- 2025-26_regular: 400 lineup-state groups (≥ 12 poss): weighted RMSE model 0.2946 vs league mean 0.2931; mean xPPP 1.168 vs observed 1.157; corr 0.051 (served bundle, in-sample groups — the pregame test is the out-of-sample check).

## 2. Possession model verification

- 2024-25_regular: 246924 possessions, 279793 points = FG 238436 (85.2%) + offence FT 41573; identity `pts = FG points + offence free throws` holds in **246924 of 246924** possessions (the 211 mismatches when counting all trips are defensive technical free throws, which are kept in `pts_tech_def`, not in the offence's points: no double count, no omission). And-one shots: 5546; points in possessions continued by an OREB: 39762 over 35837 possessions. Observed PPP 1.1331; by terminal outcome: made_fg 2.373 (n=102351), missed_fg 0.007 (n=83890), turnover 0.006 (n=35171), ft_trip 1.625 (n=22241), no_usage_event 0.009 (n=2017), end_period 0.003 (n=1254).
- 2025-26_regular: 248460 possessions, 283949 points = FG 239002 (84.2%) + offence FT 45195; identity `pts = FG points + offence free throws` holds in **248458 of 248460** possessions (the 240 mismatches when counting all trips are defensive technical free throws, which are kept in `pts_tech_def`, not in the offence's points: no double count, no omission). And-one shots: 5843; points in possessions continued by an OREB: 42328 over 37531 possessions. Observed PPP 1.1428; by terminal outcome: made_fg 2.368 (n=102909), missed_fg 0.007 (n=81687), turnover 0.007 (n=35657), ft_trip 1.637 (n=24069), end_period 0.001 (n=2164), no_usage_event 0.005 (n=1974).
- Served composition (2025-26 bundle, training possessions): E[pts | made 2] = 2.069 (and-one free throws included), E[pts | made 3] = 3.014, E[pts | FT trip] = 1.640 (3-shot trips and continuations included), E[pts | missed] = 0.008, E[pts | turnover] = 0.007. xPPP = Σ P(terminal class) × E[pts | class]; inside the FGA class the terminal attempt is made with p / (1 − (1 − p)·P(OREB | miss)) (renewal).

## 3. Ablations (feature group removed, same holdout; Δ = ablated − full, positive = the group helps)

| model | season | group removed | log loss | Δ vs full | 95% CI | verdict |
|---|---|---|---|---|---|---|
| make | 2024-25_regular | defensive_personnel | 0.6405 (full 0.6402) | +0.00021 | [+0.00010, +0.00035] | contributes |
| make | 2024-25_regular | teammate_lineup | 0.6402 (full 0.6402) | -0.00001 | [-0.00015, +0.00012] | no measurable information |
| make | 2024-25_regular | fatigue | 0.6404 (full 0.6402) | +0.00017 | [+0.00006, +0.00028] | contributes |
| make | 2024-25_regular | game_state | 0.6406 (full 0.6402) | +0.00037 | [+0.00014, +0.00060] | contributes |
| make | 2024-25_regular | shot_location | 0.6474 (full 0.6402) | +0.00715 | [+0.00565, +0.00860] | contributes |
| usage | 2024-25_regular | teammate_composition | 1.5736 (full 1.5723) | +0.00134 | [+0.00095, +0.00176] | contributes |
| usage | 2024-25_regular | defensive_personnel | 1.5723 (full 1.5723) | +0.00000 | [-0.00000, +0.00000] | no measurable information |
| usage | 2024-25_regular | game_state | 1.5723 (full 1.5723) | +0.00000 | [+0.00000, +0.00000] | contributes |
| usage | 2024-25_regular | role_interactions | 1.5729 (full 1.5723) | +0.00057 | [+0.00031, +0.00083] | contributes |
| zone | 2024-25_regular | defensive_personnel | 1.4611 (full 1.4603) | +0.00078 | [+0.00025, +0.00135] | contributes |
| zone | 2024-25_regular | teammate_lineup | 1.4635 (full 1.4603) | +0.00317 | [+0.00239, +0.00399] | contributes |
| zone | 2024-25_regular | game_state | 1.4612 (full 1.4603) | +0.00087 | [+0.00036, +0.00135] | contributes |
| zone | 2024-25_regular | interaction | 1.4604 (full 1.4603) | +0.00003 | [-0.00024, +0.00032] | no measurable information |
| possession | 2024-25_regular | offense_composition | 0.6810 (full 0.6799) | +0.00114 | [+0.00059, +0.00165] | contributes |
| possession | 2024-25_regular | defensive_personnel | 0.6811 (full 0.6799) | +0.00124 | [+0.00081, +0.00178] | contributes |
| possession | 2024-25_regular | game_state | 0.6818 (full 0.6799) | +0.00198 | [+0.00127, +0.00271] | contributes |
| make | 2025-26_regular | defensive_personnel | 0.6383 (full 0.6381) | +0.00024 | [-0.00001, +0.00050] | no measurable information |
| make | 2025-26_regular | teammate_lineup | 0.6380 (full 0.6381) | -0.00005 | [-0.00021, +0.00011] | no measurable information |
| make | 2025-26_regular | fatigue | 0.6381 (full 0.6381) | -0.00003 | [-0.00011, +0.00005] | no measurable information |
| make | 2025-26_regular | game_state | 0.6382 (full 0.6381) | +0.00009 | [-0.00014, +0.00033] | no measurable information |
| make | 2025-26_regular | shot_location | 0.6451 (full 0.6381) | +0.00702 | [+0.00543, +0.00851] | contributes |
| make | 2025-26_regular | prior_recency | 0.6383 (full 0.6381) | +0.00017 | [-0.00000, +0.00036] | no measurable information |
| usage | 2025-26_regular | teammate_composition | 1.5718 (full 1.5713) | +0.00045 | [+0.00023, +0.00068] | contributes |
| usage | 2025-26_regular | defensive_personnel | 1.5713 (full 1.5713) | -0.00000 | [-0.00000, +0.00000] | no measurable information |
| usage | 2025-26_regular | game_state | 1.5713 (full 1.5713) | -0.00000 | [-0.00000, +0.00000] | no measurable information |
| usage | 2025-26_regular | role_interactions | 1.5714 (full 1.5713) | +0.00005 | [-0.00004, +0.00014] | no measurable information |
| usage | 2025-26_regular | prior_recency | 1.5715 (full 1.5713) | +0.00021 | [+0.00004, +0.00043] | contributes |
| zone | 2025-26_regular | defensive_personnel | 1.4594 (full 1.4585) | +0.00089 | [+0.00035, +0.00139] | contributes |
| zone | 2025-26_regular | teammate_lineup | 1.4639 (full 1.4585) | +0.00542 | [+0.00443, +0.00637] | contributes |
| zone | 2025-26_regular | game_state | 1.4589 (full 1.4585) | +0.00040 | [+0.00010, +0.00070] | contributes |
| zone | 2025-26_regular | interaction | 1.4584 (full 1.4585) | -0.00005 | [-0.00025, +0.00017] | no measurable information |
| possession | 2025-26_regular | offense_composition | 0.7041 (full 0.7029) | +0.00120 | [+0.00065, +0.00173] | contributes |
| possession | 2025-26_regular | defensive_personnel | 0.7038 (full 0.7029) | +0.00090 | [+0.00028, +0.00150] | contributes |
| possession | 2025-26_regular | game_state | 0.7053 (full 0.7029) | +0.00238 | [+0.00154, +0.00314] | contributes |

## 4. Uncertainty

- 2024-25_regular: 90% posterior-predictive coverage of player-family holdout make counts (≥ 30 attempts): 0.895 over 569 player-families; 95% usage-share coverage per player (≥ 150 holdout possessions): 0.788 over 392 players; rare locations (≥ 28 ft, n=1738): observed 0.297 vs predicted 0.288, log loss 0.5907 vs league 0.5937.
  - by zone (log loss full / player / league, ECE): ra 0.5845/0.5850/0.5874 ECE 0.018; paint 0.6796/0.6800/0.6836 ECE 0.013; mid_short 0.6645/0.6656/0.6647 ECE 0.018; mid_long 0.6705/0.6727/0.6723 ECE 0.013; corner3 0.6708/0.6711/0.6723 ECE 0.018; atb3 0.6463/0.6470/0.6478 ECE 0.008
- 2025-26_regular: 90% posterior-predictive coverage of player-family holdout make counts (≥ 30 attempts): 0.877 over 593 player-families; 95% usage-share coverage per player (≥ 150 holdout possessions): 0.781 over 402 players; rare locations (≥ 28 ft, n=1606): observed 0.322 vs predicted 0.320, log loss 0.6263 vs league 0.6276.
  - by zone (log loss full / player / league, ECE): ra 0.5832/0.5836/0.5863 ECE 0.013; paint 0.6772/0.6778/0.6811 ECE 0.015; mid_short 0.6654/0.6633/0.6639 ECE 0.017; mid_long 0.6670/0.6680/0.6691 ECE 0.021; corner3 0.6711/0.6708/0.6720 ECE 0.021; atb3 0.6479/0.6482/0.6493 ECE 0.009
- 2026-27 preseason shrinkage toward the 2025-26 prior (make offsets, by preseason attempts): 0-10: corr 0.74, |offset| 0.044 vs |prior| 0.084 (n=1128); 10-25: corr 0.71, |offset| 0.042 vs |prior| 0.085 (n=245). Prior strengths chosen on the preseason holdout: {'usage': 2.0, 'selection': 0.0, 'make': 0.5}; serve levels {'usage': 'player', 'selection': 'player', 'make': 'player', 'possession': 'context'}.

## 5. Machine v1 interface on real historical states

- 2024-25_regular: 6 real lineup states (both fives from stored segments): all checks pass = **True** — valid ids on the correct teams, no overlap, usage / zone / outcome distributions sum to 1, probabilities in (0,1), uncertainty fields present, deterministic repeat call, model provenance (bundle id, train_through, calibration cutoff, lineage). Cutoff before game date: 0/6 (states were taken from the latest stored games, which the served bundle was trained on; the pregame test covers the true-cutoff case).
- 2025-26_regular: 6 real lineup states (both fives from stored segments): all checks pass = **True** — valid ids on the correct teams, no overlap, usage / zone / outcome distributions sum to 1, probabilities in (0,1), uncertainty fields present, deterministic repeat call, model provenance (bundle id, train_through, calibration cutoff, lineage). Cutoff before game date: 0/6 (states were taken from the latest stored games, which the served bundle was trained on; the pregame test covers the true-cutoff case).
- 2026-27_preseason: 6 real lineup states (both fives from stored segments): all checks pass = **True** — valid ids on the correct teams, no overlap, usage / zone / outcome distributions sum to 1, probabilities in (0,1), uncertainty fields present, deterministic repeat call, model provenance (bundle id, train_through, calibration cutoff, lineage). Cutoff before game date: 0/6 (states were taken from the latest stored games, which the served bundle was trained on; the pregame test covers the true-cutoff case).

## 6. Frontend verification
Dependency, Efficiency and Possession views were compared value-by-value with direct backend calls on the same state (SGA, OKC starters vs DAL starters, Q1 / Q4 variations): all displayed probabilities, intervals, deltas and support counts matched the backend to the displayed precision (screenshots 09–12 in docs/screenshots).


## 7. Classification summary

| model | classification (2024-25 / 2025-26) | deployment |
|---|---|---|
| shot make (context over player ability) | VALIDATED / EXPERIMENTAL | served at the level that validated best (serve_levels); champion bundle via registry |
| shot selection (context over player shares) | VALIDATED / VALIDATED | served at the level that validated best (serve_levels); champion bundle via registry |
| usage (context over player shares) | VALIDATED / VALIDATED | served at the level that validated best (serve_levels); champion bundle via registry |
| possession outcome | VALIDATED / VALIDATED | served at the level that validated best (serve_levels); champion bundle via registry |
| xPPP composition | see section 1 | EXPERIMENTAL — used for Machine with its bias reported; not a validated standalone predictor |
| defensive personnel indices | by ablation (section 3) | feature layer, not a standalone predictor |
| hot-zone rating, EB zone FG% | descriptive-estimated | DESCRIPTIVE/ESTIMATED display only |
| consistency statistics | observed dispersion | DESCRIPTIVE ONLY |
| preseason bundle (54 games) | context slopes do not validate | EXPERIMENTAL — serves player-level usage / selection / make and league outcome rates |

## 8. Findings and caveats from the audit

- **Usage model: defensive-personnel and game-state columns are alternative-invariant.** In a conditional logit over
  the five players, a feature that takes the same value for all five (the defensive five's indices, the period, the
  score) cancels in the softmax; the ablation shows exactly zero effect. Only the role-interaction columns (own usage ×
  best handler, own rim share × rim_prevent) and the teammate-composition columns carry context into usage, and the
  teammate composition is the group that matters (+0.0013 / +0.0005 log loss when removed). The invariant columns are
  harmless but useless; the next bundle version removes them and adds player-specific interactions with defence / state.
- **Per-player usage-share 95% interval under-covers** (0.79 / 0.78 observed vs 0.95 nominal): the interval combines
  binomial noise with the intercept's posterior sd but ignores correlation between possessions of the same lineup and
  the slopes' uncertainty. The usage *point* predictions are validated; the per-player interval is EXPERIMENTAL and
  Machine should treat `p_use_sd` as a lower bound. The make model's 90% family predictive intervals cover 0.90 / 0.88.
- **Shot-make context is small.** Context over player ability is worth −0.0006 (validated) on 2024-25 and −0.0002
  (CI includes 0) on 2025-26; shot location is the dominant feature (+0.007 when removed). Player ability over the
  league surface is validated on both seasons (≈ −0.002). The serve level mechanism already serves the richest level
  only when it wins the holdout; for Machine, the practical message is that defensive personnel moves shot *selection*
  and possession *outcomes* measurably, and shot *accuracy* only slightly.
- **xPPP** is unbiased after two corrections found by this audit (and-one possessions labelled as made field goals;
  renewal of the terminal attempt), but at the lineup-group level it only ties the league mean (RMSE 0.306 vs 0.311
  and 0.295 vs 0.293). It is EXPERIMENTAL for Machine: coherent and unbiased, not yet more accurate than a constant.
- **Preseason bundle**: the 2025-26 prior is used (make strength 0.5, usage 2.0), the sparse preseason offsets are
  shrunk toward it (correlation 0.74 with the prior for players with < 10 attempts, magnitudes about half the prior's),
  and no context level validates on 54 games, so player-level models are served. Machine should prefer the 2025-26
  regular-season bundle as the prior-season reference until the 2026-27 regular season accumulates games.
- **Machine provenance**: `train_through` is the last game in the served bundle; `calibration_train_through` is the
  cutoff of the holdout that produced the calibration numbers. Both are returned on every call.

## 9. Rotation learning (chronological, as-of tip, inactive list known)

- Softmax temperature calibrated on 24 games (48 team-lineups): hit rate of the top five 0.479; mean P(top five) by
  T = 6 / 10 / 14 / 20 / 30 → 0.364 / 0.570 / 0.678 / 0.767 / 0.840; chosen T = 10 (closest; still over-confident by ≈ 0.09).
- 30 most recent 2025-26 games (60 team-lineups, all PROJECTED): exact five 0.45, starters matched 4.23 of 5, mean
  P(top five) 0.547, marginal start log loss 0.457, minutes MAE 7.1, 80% minutes-interval coverage 0.58 (nominal 0.80).
- Classification: starting-five point prediction VALIDATED for use with its stated accuracy (≈ 85–91% of starters in
  mid-season windows, lower in the April tanking window shown here); lineup probability and minutes intervals
  EXPERIMENTAL (over-confident / too narrow) until the temperature and minute dispersion are learned from more games.

## 10. Feature engine (Phase III) — validation summary

Chronological 70/30 split by game date on 2025-26 regular season (production store), game-clustered bootstrap intervals (90%) where shown; rows persisted in `feature_validation` (`GET /api/features/validation?season=2025-26`).

| Task | Feature | Metric | Model | Baseline | Δ | 90% CI | n | Verdict |
|---|---|---|---|---|---|---|---|---|
| shot_location | SDD | zone log loss | 1.5112 | 1.6241 (league mix) | −0.1129 | [−0.138, −0.085] | 18,435 | VALIDATED |
| fga_distribution | OEI | ending-class log loss | 0.7906 | 0.8001 (league mix) | −0.0095 | [−0.0121, −0.0069] | 90,596 | VALIDATED |
| foul_trip | FGI | log loss | 0.3353 | 0.3420 (league rate) | −0.0068 | [−0.0091, −0.0044] | 20,572 | VALIDATED |
| turnover | TSM | log loss | 0.3974 | 0.3990 (league rate) | −0.0016 | [−0.0029, −0.0004] | 20,572 | VALIDATED |
| team_possession | POE | RMSE pts/poss | 1.1891 | 1.1917 (team mean) | −0.0026 | — | 78,945 | DESCRIPTIVE (origin alone explains it) |
| rebound_recovery | ORRP | log loss | 0.5708 | 0.5716 (league) | −0.0008 | — | 33,999 | EXPERIMENTAL |
| horizon_selection | decayed rate | next-20 share log loss | 0.5282 (h=10 g) | 0.5284 (season) | −0.0002 | — | 4,132 | NOT BETTER THAN BASELINE |
| usage_redistribution | URE | binomial log loss Δ | 0.0000 | 0 (pooled) | 0.0 | [−0.0005, 0.0004] | 180 | NOT BETTER THAN BASELINE |
| role_change | change-points | next-5 log-loss gain | −0.0029 (BIC) / −0.0036 (2·ln N) | 0 (full history) | — | [−0.0036, −0.0023] / [−0.0054, −0.0023] | 1,877 / 645 | NOT PREDICTIVE; shuffled false positives 46% → 12% after tightening; flags are hypotheses |

Shot make (conversion) and next-shot player (usage model) remain as in sections 1 and 7 (VALIDATED on 2024-25; EXPERIMENTAL context on 2025-26).
