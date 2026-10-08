# NBA RV Theory season report — 2026-10-07, 2026-10-08

Store: `/private/tmp/claude-501/-Users-user-Desktop-Momento/f0840b8b-c834-4e14-888e-02a2623ba8be/scratchpad/hoststore/store`

## Feed health
- BetOnline polls 940 (ok 940, failed/skipped 0), latency median 228.103451 ms, changes 9, post-tip observations 2
- external states: {None: 2200, 'BETONLINE_UNCHANGED': 518, 'BETONLINE_FRESH': 6, 'BETONLINE_POSTTIP_FROZEN': 106, 'BETONLINE_SUSPENDED': 1, 'BETONLINE_MISSING': 7168}
- Kalshi gaps 0, reconnects 484; ESPN anomalies 3

## BetOnline movements
- movements 6 (post-tip 0), observation latency upper bound median 10439.205406000001 ms, Kalshi moved within 2 s before 0.0 / after 0.0

## Games
- monitored 22, with signals 4, settled 4, by season {'preseason': 22}

## Sample (units)
- ticks (top-of-book changes) 465809; signals 46; unique episodes 45; entries 38; games with episodes 4; cross-venue rows 101

## MICROSTRUCTURE
- mechanisms: {'TARGET_PRICE_CONVERGED': 16, 'ASYNC_KALSHI_REPRICING': 4, 'GAME_STATE_FEED_ORDERING': 20, 'UNKNOWN': 5}
- convergence decomposition: {'TARGET_PRICE_CONVERGED': 20, 'MIXED_CONVERGENCE': 14, 'FAIR_VALUE_CONVERGED': 6, 'NOT_CONVERGED': 5}

| z bucket | episodes | entries | median life ms | surv 50 | surv 100 | surv 150 | surv 250 | surv 500 | surv 1s | conv % | inval % | target-conv % | fair-moved % | lock % | acc 100ms | fill 100ms | net edge@100 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2.0-2.5 | 8 | 5 | 20728.422732 | 1.0 | 0.875 | None | 0.875 | 0.625 | 0.625 | 0.286 | 0.429 | 0.5 | 0.0 | 0.0 | 0.5 | 0.8 | 11.68 |
| 2.5-3.0 | 6 | 6 | 15130.659615 | 1.0 | 1.0 | None | 0.667 | 0.5 | 0.5 | 0.0 | 0.833 | 0.5 | 0.333 | 0.0 | 1.0 | 1.0 | 12.26 |
| 3.0-4.0 | 23 | 19 | 10638.738493 | 0.875 | 0.875 | None | 0.833 | 0.708 | 0.5 | 0.364 | 0.273 | 0.435 | 0.13 | 0.043 | 0.583 | 0.947 | 11.12 |
| 4.0-inf | 8 | 8 | 27068.176774 | 1.0 | 0.875 | None | 0.75 | 0.125 | 0.25 | 0.375 | 0.375 | 0.375 | 0.125 | 0.0 | 0.25 | 0.625 | 11.38 |

Lead/lag P(B moves within h after A moves):
- winner->spread: n=704 10ms=0.145 25ms=0.292 50ms=0.414 100ms=0.551 150ms=0.651 250ms=0.756 500ms=0.863 1000ms=0.93 2000ms=0.945
- winner->total: n=704 10ms=0.044 25ms=0.079 50ms=0.153 100ms=0.244 150ms=0.301 250ms=0.376 500ms=0.458 1000ms=0.504 2000ms=0.571
- spread->winner: n=70699 10ms=0.002 25ms=0.004 50ms=0.005 100ms=0.008 150ms=0.01 250ms=0.014 500ms=0.02 1000ms=0.035 2000ms=0.057
- spread->total: n=70699 10ms=0.045 25ms=0.086 50ms=0.141 100ms=0.226 150ms=0.286 250ms=0.367 500ms=0.483 1000ms=0.594 2000ms=0.691
- total->winner: n=39567 10ms=0.001 25ms=0.002 50ms=0.003 100ms=0.005 150ms=0.007 250ms=0.01 500ms=0.016 1000ms=0.028 2000ms=0.047
- total->spread: n=39567 10ms=0.07 25ms=0.135 50ms=0.22 100ms=0.345 150ms=0.438 250ms=0.554 500ms=0.704 1000ms=0.812 2000ms=0.885

Breakdowns (signals / entries / accessible 100 ms / target-price converged / realised 100 ms mean c):
- by_family: spread: 21/18/0.571/0.333/-47.08; total: 22/17/0.5/0.545/-24.59; winner: 3/3/1.0/0.667/0.51
- by_period: P1: 1/1/1.0/1.0/9.09; P2: 11/7/0.0/0.545/-46.52; P3: 2/2/0.5/1.0/-19.46; P4: 32/28/0.75/0.375/-31.85
- by_liquidity: deep: 15/13/0.733/0.533/-19.42; mid: 13/10/0.846/0.462/-42.42; thin: 18/15/0.222/0.389/-36.77
- by_mechanism: ASYNC_KALSHI_REPRICING: 5/5/0.2/1.0/-29.13; GAME_STATE_FEED_ORDERING: 20/15/0.45/0.0/-60.91; TARGET_PRICE_CONVERGED: 16/14/0.688/1.0/-13.1; UNKNOWN: 5/4/1.0/0.0/-8.87
- by_season: preseason: 46/38/0.565/0.457/-32.53
- episodes per game 2.05, liquidity terciles (contracts at decision) [10.0, 84.0]

## MODEL_CALIBRATION
- {"all": {"n_rows": 246076, "brier": 0.1515, "log_loss": 0.4561, "reliability": {"0.0-0.1": {"n": 37389, "mean_p": 0.039, "freq": 0.034}, "0.1-0.2": {"n": 29638, "mean_p": 0.152, "freq": 0.213}, "0.2-0.3": {"n": 29432, "mean_p": 0.248, "freq": 0.25}, "0.3-0.4": {"n": 29195, "mean_p": 0.349, "freq": 0.279}, "0.4-0.5": {"n": 26376, "mean_p": 0.449, "freq": 0.368}, "0.5-0.6": {"n": 21438, "mean_p": 0.548, "freq": 0.525}, "0.6-0.7": {"n": 17678, "mean_p": 0.648, "freq": 0.632}, "0.7-0.8": {"n": 16171, "mean_p": 0.751, "freq": 0.789}, "0.8-0.9": {"n": 16816, "mean_p": 0.848, "freq": 0.943}, "0.9-1.0": {"n": 21943, "mean_p": 0.967, "freq": 1.0}}, "rough_coverage": 0.845}, "n_games": 4, "brier_game_bootstrap_95": [0.1101, 0.1909], "note": "fair snapshots are autocorrelated within a game; the game-block bootstrap is the honest interval"}
- MODEL_CALIBRATION_ABLATION_PRIOR_ONLY: brier 0.0427 log_loss 0.1355 rows 35487
- MODEL_CALIBRATION_ABLATION_NO_SAME_FAMILY: brier None log_loss None rows 0

## EXECUTION
- fills by latency: {'0': {'fill_rate': 0.947, 'filled': 31, 'partial': 5, 'nofill': 2, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': -0.017, 'fees_c': 438.69}, '50': {'fill_rate': 0.895, 'filled': 30, 'partial': 4, 'nofill': 4, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.123, 'fees_c': 435.16}, '100': {'fill_rate': 0.868, 'filled': 28, 'partial': 5, 'nofill': 5, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.041, 'fees_c': 403.84}, '150': {'fill_rate': 0.868, 'filled': 28, 'partial': 5, 'nofill': 5, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': -0.02, 'fees_c': 403.6}, '250': {'fill_rate': 0.816, 'filled': 26, 'partial': 5, 'nofill': 7, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': -0.002, 'fees_c': 385.93}, '500': {'fill_rate': 0.789, 'filled': 26, 'partial': 4, 'nofill': 8, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': -0.147, 'fees_c': 384.22}, '1000': {'fill_rate': 0.711, 'filled': 24, 'partial': 3, 'nofill': 11, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': -0.297, 'fees_c': 358.28}}
- realized by scenario: {'0': {'n': 35, 'sum': -1105.36, 'mean': -31.58}, '100': {'n': 32, 'sum': -1006.91, 'mean': -31.47}}
- by exit reason: {'RESIDUAL_CONVERGED': {'n': 9, 'sum': -212.25}, 'THESIS_INVALIDATED': {'n': 33, 'sum': -2096.65}, 'LOCKED': {'n': 25, 'sum': 196.63}}
- depth at decision (contracts): {'n': 38, 'median': 17.0}

## Locks
- {'cross_contract_opportunities': 2, 'by_kind': {'SAME_CONTRACT_OFFSET': 23, 'WINNER_COMPLEMENT': 2}, 'same_contract_offsets': 23, 'guaranteed_profit_c_cross_contract': 1.47, 'guaranteed_profit_c_offsets': 23.4}

## Warnings
- Kalshi gaps/reconnects observed
- FEE_UNVERIFIED for KXNBASPREAD/KXNBATOTAL (metadata only)

Counts and rates only. Episodes/games are the units; no significance is claimed from a small N.
