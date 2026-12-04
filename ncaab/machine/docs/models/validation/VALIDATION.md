# SM V1 section 6: validation, pregame checkpoint (2026-12-04)

Code `backend/tools/v1/sm_validate.py`; frozen protocol `protocol.json`; results `pregame_results.json`; per-game predictions `predictions_exposed_test_matched.csv`; sha256 in `MANIFEST.sha256` (files made read-only).
**What exists here: the PREGAME checkpoint only.** Halftime / first-2H-media-timeout checkpoints, strike ladders, bonus and slow/cold-half breakdowns and the live ablation steps need the supervisor/live snapshots and are NOT RUN (listed at the end).

## Split (chronological, all rows of a game together; counts)
| block | ET dates | games | team rows | role |
|---|---|---|---|---|
| TRAIN | 11-01..11-10 | 587 | 1,174 | fit |
| DEV | 11-11..11-17 | 369 | 738 | hyper-parameters, blend weights |
| EXPOSED_TEST | 11-18..11-30 | 679 | 1,358 | **already scored once** (M1 report, M5-M8 work): retrospective, not untouched |
| SEALED_TEST | >= 12-02 | 0 | 0 | not read; scored only forward after the freeze |
Ratings, imputations, transforms, calibrators and blend weights use games dated before the forecast ET date (walk-forward). Elo/blend constants: DEV only.

## Matched comparison, winner probability (EXPOSED_TEST, n = 114)
The matched set is limited by Kalshi coverage: only 114 of 676 identity games have a mapped Kalshi event with an at-forecast quote (77 ALIAS, 37 NAME_CROSSWALK); all are D-I vs D-I, cross-conference, mostly before 11-29; 113 of 114 quotes are <= 60 min old at forecast time (max 180); 281 games have a sportsbook line (not Kalshi).
| forecast | log loss | Brier | slope | paired log-loss diff vs Kalshi-at-forecast [95% CI] |
|---|---|---|---|---|
| Elo (opponent-adjusted baseline) | 0.5654 | 0.1877 | 0.63 | +0.110 [+0.043, +0.172] |
| M1 independent SM | 0.4842 | 0.1610 | 1.54 | +0.029 [-0.016, +0.071] |
| M5 1.1.0 independent SM | 0.4791 | 0.1588 | 1.15 | +0.023 [-0.016, +0.063] |
| Kalshi mid at forecast time | 0.4558 | 0.1510 | 1.10 | reference |
| Kalshi mid at close | 0.4474 | 0.1478 | 1.22 | -0.008 [-0.020, +0.002] |
| SM-Kalshi blend (M5 x Kalshi, DEV fit) | 0.4580 | 0.1522 | 1.07 | +0.002 [-0.003, +0.008] |
Independent SM is not distinguishable from the Kalshi midpoint on 114 games; both beat the Elo baseline. The blend weights fitted on DEV (470 games) are a_SM -0.07, b_Kalshi 1.07, c -0.08: on DEV the SM adds nothing to the Kalshi mid, and the blend equals Kalshi. No SM-market edge is claimed. Independent SM on its **full** sample (676): M5 0.4544, M1 0.4661, Elo 0.5440 (see IDENTITY_COMPARISON.md).

## Margin, total, score (same 114 games; 51 also have a sportsbook line)
| | margin MAE | bias | margin CRPS | margin cov50 / cov90 | 90% width | total MAE | total bias | total CRPS | total cov50 / cov90 |
|---|---|---|---|---|---|---|---|---|---|
| M5 | 9.22 | -1.03 | 6.61 | 0.61 / 0.96 | 44.4 | 15.77 | -1.77 | 11.27 | 0.49 / 0.87 |
| M1 | 9.33 | -0.98 | n/a | n/a | n/a | 15.68 | +4.57 | 11.18 (ensemble) | n/a |
| Elo | 14.53 | -7.76 | 9.95 | 0.52 / 0.95 | 68.8 | n/a | | | |
| Flat | | | | | | 17.60 | -2.65 | 12.54 | 0.46 / 0.87 |
| Sportsbook line (n=51; bias/sd from DEV) | 8.52 | -0.05 | 5.89 | 0.47 / 0.96 | 37.4 | 15.24 | +4.01 | 10.84 | 0.43 / 0.84 |
Home / away score MAE: M5 8.76 / 9.42, M1 9.18 / 9.10, sportsbook 8.68 / 8.23 (n=51). Paired absolute-error differences (game bootstrap): margin M5-Elo -5.31 [-6.90, -3.76]; M5-M1 -0.11 [-0.67, +0.49]; total M5-M1 +0.09 [-1.41, +1.38]; M5-flat -1.83 [-3.13, -0.44]; vs sportsbook (n=51) margin +0.48 [-0.61, +1.58], total -0.54 [-2.14, +1.02]. M5's margin interval is conservative (cov90 0.96, sample is mostly mismatches), its total interval slightly narrow (0.87). Game-balanced weights are automatic at pregame (one row per game).

## Breakdowns (paired log loss M5 minus Kalshi at forecast; negative = M5 better; n in brackets; CI only if n >= 20, full CIs in the JSON)
| dimension | levels (n: M5 / Kalshi / Elo log loss) |
|---|---|
| season part | early (<= 11-29) 104: .505/.483/.594 (+0.021); later 10: .211/.168/.267 |
| conference vs cross | conference 0 games with Kalshi quotes; cross-conference 114 (the whole matched set) |
| opponent class | D-I vs D-I 113: .483/.460/.569; non-D-I 1: not reportable |
| venue | home/away 94: .448/.417/.538 (+0.031); neutral 20: .624/.637/.693 (-0.013) |
| mismatch (\|M5 margin\|) | < 10: 70: .648/.612/.737 (+0.036); 10-20: 30: .288/.295/.374 (-0.006); >= 20: 14: .042/.020/.116 |
| roster continuity (top-8 minutes overlap) | high 105: .480/.459/.560; low (< 0.6) 8: .523/.468/.689; n/a 1 |
| input coverage | warm (>= 5 prior games) 111: .483/.460/.569; cold 3 |
| market freshness | <= 60 min 113; 60-360 min 1 (no quote > 180 min old matched); missing at-forecast quote: 562 of 676 identity games |
| result closeness (outcome-conditioned, post hoc) | close (<= 5) 32: .526/.546/.555 (-0.020); middle 55: .567/.548/.656; blowout (>= 20) 27: .245/.162/.393 (+0.082) |
Reading: the SM-vs-Kalshi gap sits in close, low-mismatch games (+0.036 for |margin| < 10) and neutral-court games are the only level where M5 is nominally ahead; none of these cells is large enough for a claim. Conference games, non-D-I opponents, cold inputs and stale quotes cannot be assessed on the matched set (coverage), only on the sportsbook/identity samples elsewhere.

## Ablation, pregame-feasible steps, same 114 games (publishing regressions)
| step | log loss | Brier | paired vs previous step [95% CI] | verdict |
|---|---|---|---|---|
| 1 team strength + pace (M5, availability off) | 0.4798 | 0.1591 | | |
| 2 + roster/minutes proxy, flat availability | 0.4790 | 0.1587 | -0.0008 [-0.0047, +0.0027] | no change |
| 2b + roster/minutes proxy, recency (registered M5) | 0.4791 | 0.1588 | +0.0001 [-0.0002, +0.0005] vs step 2 | negligible regression |
Earlier results on the 585-game set: M6 availability columns regress (+0.015 [-0.005, +0.039]); M7's availability columns improve (-0.021 [-0.037, -0.008]) but via a star-quality proxy, not injuries (AVAILABILITY_COVERAGE.md).

## NOT RUN (dependencies, not omissions)
* Halftime and first-2H-media-timeout checkpoints, slow/cold-half and bonus-state breakdowns: need the supervisor's checkpoint snapshots (section 2).
* Strike (totals ladder) Brier/log loss with game-balanced weights, matched strikes/timestamps, market freshness at checkpoints: need the live session's ladder probabilities and listed-strike quotes.
* Ablation steps matchup (m234 features), live pace/efficiency, foul/FT, endgame: run on these same games once those predictions are saved; the harness takes any saved per-game prediction file.
* Matched Kalshi coverage is 114 games; widening it requires more Kalshi event mapping (`kalshi_hist_quotes.py` mapping_confidence).
* The sealed test: score only forward, with protocol.json unchanged.
