# NBA RV Theory RETROSPECTIVE_REPLAY_V2_2026-10-07 report — 2026-10-07

Store: `/private/tmp/claude-501/-Users-user-Desktop-Momento/f0840b8b-c834-4e14-888e-02a2623ba8be/scratchpad/hoststore/retro/v2_replay_2026-10-07`

## Feed health
- BetOnline polls 0 (ok 0, failed/skipped 0), latency median None ms, changes 0, post-tip observations 0
- external states: {'BETONLINE_MISSING': 1716}
- Kalshi gaps 0, reconnects 0; ESPN anomalies 0

## BetOnline movements
- movements 0 (post-tip 0), observation latency upper bound median None ms, Kalshi moved within 2 s before None / after None

## Games
- monitored 11, with signals 1, settled 0, by season {'preseason': 11}

## Sample (units)
- ticks (top-of-book changes) 118728; signals 6; unique episodes 6; entries 4; games with episodes 1; cross-venue rows 0

## MICROSTRUCTURE
- mechanisms: {'TARGET_PRICE_CONVERGED': 2, 'GAME_STATE_FEED_ORDERING': 3, 'ASYNC_KALSHI_REPRICING': 1}
- convergence decomposition: {'TARGET_PRICE_CONVERGED': 3, 'MIXED_CONVERGENCE': 2, 'FAIR_VALUE_CONVERGED': 1}

| z bucket | episodes | entries | median life ms | surv 50 | surv 100 | surv 150 | surv 250 | surv 500 | surv 1s | conv % | inval % | target-conv % | fair-moved % | lock % | acc 100ms | fill 100ms | net edge@100 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2.0-2.5 | 1 | 0 | 113926.640608 | 1.0 | 1.0 | None | 1.0 | 1.0 | 1.0 | 1.0 | 0.0 | 1.0 | 0.0 | 0.0 | 1.0 | None | None |
| 3.0-4.0 | 2 | 1 | 17343.761312 | 1.0 | 1.0 | None | 1.0 | 1.0 | 0.0 | 1.0 | 0.0 | 0.0 | 0.5 | 0.0 | 0.5 | 0.0 | None |
| 4.0-inf | 3 | 3 | 27068.176774 | 1.0 | 1.0 | None | 0.667 | 0.333 | 0.333 | 0.667 | 0.333 | 0.667 | 0.0 | 0.0 | 0.667 | 0.667 | 13.16 |

Lead/lag P(B moves within h after A moves):
- winner->spread: n=0 10ms=None 25ms=None 50ms=None 100ms=None 150ms=None 250ms=None 500ms=None 1000ms=None 2000ms=None
- winner->total: n=0 10ms=None 25ms=None 50ms=None 100ms=None 150ms=None 250ms=None 500ms=None 1000ms=None 2000ms=None
- spread->winner: n=12858 10ms=0.0 25ms=0.0 50ms=0.0 100ms=0.0 150ms=0.0 250ms=0.0 500ms=0.0 1000ms=0.0 2000ms=0.0
- spread->total: n=12858 10ms=0.081 25ms=0.157 50ms=0.266 100ms=0.422 150ms=0.513 250ms=0.631 500ms=0.771 1000ms=0.874 2000ms=0.925
- total->winner: n=15169 10ms=0.0 25ms=0.0 50ms=0.0 100ms=0.0 150ms=0.0 250ms=0.0 500ms=0.0 1000ms=0.0 2000ms=0.0
- total->spread: n=15169 10ms=0.062 25ms=0.125 50ms=0.211 100ms=0.343 150ms=0.436 250ms=0.552 500ms=0.683 1000ms=0.782 2000ms=0.86

## MODEL_CALIBRATION
- {"n_rows": 0, "n_games": 0, "note": "no settled games with fair snapshots yet"}

## EXECUTION
- fills by latency: {'0': {'fill_rate': 0.5, 'filled': 2, 'partial': 0, 'nofill': 2, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.0, 'fees_c': 20.4}, '50': {'fill_rate': 0.5, 'filled': 2, 'partial': 0, 'nofill': 2, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.0, 'fees_c': 20.4}, '100': {'fill_rate': 0.5, 'filled': 2, 'partial': 0, 'nofill': 2, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.0, 'fees_c': 20.4}, '150': {'fill_rate': 0.75, 'filled': 2, 'partial': 1, 'nofill': 1, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.647, 'fees_c': 23.45}, '250': {'fill_rate': 0.25, 'filled': 1, 'partial': 0, 'nofill': 3, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.0, 'fees_c': 5.16}, '500': {'fill_rate': 0.5, 'filled': 2, 'partial': 0, 'nofill': 2, 'median_slip_c': 1.988000000000003, 'mean_gap_decision_vs_arrival_c': 0.994, 'fees_c': 20.4}, '1000': {'fill_rate': 0.25, 'filled': 1, 'partial': 0, 'nofill': 3, 'median_slip_c': 0.0, 'mean_gap_decision_vs_arrival_c': 0.0, 'fees_c': 5.16}}
- realized by scenario: {'0': {'n': 2, 'sum': -126.2, 'mean': -63.1}, '100': {'n': 2, 'sum': -116.48, 'mean': -58.24}}
- by exit reason: {'THESIS_INVALIDATED': {'n': 2, 'sum': -109.6}, 'RESIDUAL_CONVERGED': {'n': 2, 'sum': -133.08}}
- depth at decision (contracts): {'n': 4, 'median': 10.0}

## Locks
- {'cross_contract_opportunities': 0, 'by_kind': {}, 'same_contract_offsets': 0, 'guaranteed_profit_c_cross_contract': 0, 'guaranteed_profit_c_offsets': 0}

## Warnings
- FEE_UNVERIFIED for KXNBASPREAD/KXNBATOTAL (metadata only)
- small N: 6 episodes
- model calibration: no settled games with fair snapshots

Counts and rates only. Episodes/games are the units; no significance is claimed from a small N.
