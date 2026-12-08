# Direct model and independent live models vs the Kalshi winner / totals mid, and the possession-missing fallback (2026-12-04)

Code `ldirect/evaluate_vs_market.py` (stages `build`, `report`, `fallback`; no existing file changed). Results `~/MomentoArchive/ncaab/machine/live/direct/market_eval.json`.
FORECAST SCORING ONLY: a price touch is not a fill, nothing here is a trade rule, and no edge is claimed. Research; submits nothing.

## Set-up (declared before the numbers were read)
- Checkpoints: EVAL (>= 2026-11-18) halftime + official TV timeouts from `rows_eval.pkl` (6207 checkpoints, 677 games). The Kalshi panel only maps 257 EVAL games (11-18..23) with 2331 checkpoints.
- Quote rule: latest winner quote (home YES, `KXNCAAMBGAME-..-<home>`) with `wall_ns <= receipt_ns`, <= 300 s old, bid > 0, ask > bid, spread <= 20c; mid = (bid+ask)/2.
- Models (all basketball-only, no market input): L3 Kalman with the team-form prior as contract (same point-in-time prior the direct model uses); L8 state-only; direct model FULL and PRIOR_SCORE (frozen on DEV; P(home win) and P(total > strike) from 2000 `Direct.sample` joint paths incl. overtime).
- Intervals: game-clustered bootstrap (`lcommon.analyze.boot`, 1000 reps), paired differences (model minus market; positive = model worse).

## Coverage / freshness / missing (EVAL)
| | checkpoints | games |
|---|---|---|
| all EVAL checkpoints | 6207 | 677 |
| not in the Kalshi panel (no mapped market) | 3876 (62.4 %) | 420 |
| in panel | 2331 | 257 |
| matched valid quote | 2253 (96.7 % of in-panel; 36.3 % of all) | 257 |
| no valid two-sided quote (crossed / empty book) | 60 | |
| stale (> 5 min) | 18 | |
Matched quote age: median 4.7 s, p90 35.7 s, p99 78.5 s; spread median 1c, p90 1c, p99 2c (no quote was dropped for spread > 20c). Halftime 37.7 % / TV timeouts 36.1 % of all checkpoints matched.
Quotes exist for DEV too: 2026-11-02..17. DEV hold (11-11..17): 2595 valid-quote checkpoints in 287 games.

## Winner probability on matched EVAL checkpoints (2253 checkpoints, 257 games)
| source | Brier | log loss | paired minus market: dBrier [95 % CI] | dLogLoss [95 % CI] |
|---|---|---|---|---|
| Kalshi mid | **0.1131** | **0.3462** | | |
| L3 (team-form prior) | 0.1332 | 0.4043 | +0.0201 [0.0085, 0.0310] | +0.0581 [0.0284, 0.0862] |
| direct FULL | 0.1410 | 0.4275 | +0.0278 [0.0148, 0.0413] | +0.0813 [0.0431, 0.1199] |
| direct PRIOR_SCORE | 0.1421 | 0.4299 | +0.0290 [0.0166, 0.0420] | +0.0837 [0.0481, 0.1224] |
| L8 state-only | 0.1491 | 0.4441 | +0.0360 [0.0210, 0.0521] | +0.0979 [0.0579, 0.1404] |
Direct FULL minus L3: dBrier +0.0078 [-0.0034, 0.0195], dLogLoss +0.0231 [-0.0098, 0.0562] (not distinguishable; L3 nominally better).
Halftime only (255 games): market 0.1168 / 0.3548; L3 0.1335 / 0.3988; direct FULL 0.1415 / 0.4293 (FULL minus market dLogLoss +0.0745 [0.0256, 0.1280]). TV timeouts (256 games): market 0.1127 / 0.3451; L3 0.1332 / 0.4050; direct FULL 0.1409 / 0.4272.
By phase, direct FULL minus market dLogLoss: elapsed < 1200 s +0.1345 [0.078, 0.195] (n=940); 1200-1800 s +0.0557 [0.024, 0.091] (n=825); >= 1800 s +0.0219 [-0.002, 0.045] (n=488). The gap shrinks as the game proceeds and is not significant in the last phase.
Reading: every basketball-only model is significantly worse than the contemporaneous Kalshi winner mid on proper scores; the market adds information (team strength beyond the team-form prior, lineup news) that these models do not have.

## SM-market blend (separately identified)
Eligible DEV market history exists (quotes 11-02..17), so the blend is fitted, on DEV only: DEV hold 11-11..17, 2595 checkpoints / 287 games, with the direct model refit on <= 2026-11-10 (out-of-sample on that hold). Logit-average, weight on the model grid 0..1, minimising DEV log loss, then frozen.
| blend | weight on model | DEV log loss: blend / market / model | EVAL log loss: blend / market | EVAL blend minus market dLogLoss [95 % CI] |
|---|---|---|---|---|
| market + direct FULL | 0.25 | 0.3385 / 0.3421 / 0.3750 | 0.3523 / 0.3462 | +0.0061 [-0.0050, 0.0162] |
| market + L3 | 0.10 | 0.3414 / 0.3421 / 0.4050 | 0.3462 / 0.3462 | +0.0001 [-0.0032, 0.0030] |
The blend helped slightly on DEV (-0.004 log loss) and did not carry to EVAL (direct blend nominally worse, L3 blend equal); no improvement over the market alone is shown.

## Totals-ladder strikes (direct P(over) vs KXNCAAMBTOTAL mid at matched strikes)
Totals quotes exist in the same files (ticker suffix N = over N-0.5; settles on the final total including overtime, verified against the panel's `result`). Strike rows use the same freshness rule, spread <= 20c, mid within 0.05..0.95 (declared up front): 27,569 strike rows, 2311 checkpoints, 257 games. Paired differences average over a checkpoint's strikes first (checkpoint-balanced), game-clustered CI.
| | Brier | log loss | minus market dBrier [CI] | dLogLoss [CI] |
|---|---|---|---|---|
| mid | 0.1530 | 0.4704 | | |
| direct FULL | 0.1583 | 0.4875 | +0.0048 [0.0000, 0.0099] | +0.0155 [-0.0008, 0.0332] |
| direct PRIOR_SCORE | 0.1574 | 0.4840 | +0.0043 [-0.0011, 0.0098] | +0.0136 [-0.0026, 0.0305] |
| L3 Gaussian | 0.1756 | 0.5568 | +0.0220 [0.0133, 0.0309] | +0.0890 [0.0550, 0.1256] |
Halftime only (257 games): direct FULL dLogLoss +0.0193 [-0.0074, 0.0536]. Calibration by mid bucket: direct is slightly below the mid in every bucket; realized over frequency is above the mid in every bucket (0.13 / 0.37 / 0.63 / 0.87 mid vs 0.128 / 0.406 / 0.653 / 0.891 realized; direct 0.120 / 0.359 / 0.613 / 0.867). So the totals market is roughly as good as the direct model, with the direct model not distinguishable from it (CIs touch zero); the direct model is the closest independent model to the market. The realized over-frequency exceeding both is a 22-day EVAL sample (high-scoring period) and not a reliable bias estimate. Not a trade statement: no fills, fees, queue or depth are modelled.

## Fallback path when possession / lineup inputs are missing
Fallback = PRIOR_SCORE (prior + score + clock; no possession log); SCORE_ONLY and PRIOR_ONLY for reference. EVAL possession coverage is nearly complete: 0 rows with no possession logged at elapsed >= 240 s; 7 rows (7 games) with logged possessions < 60 % of the expected count. Natural low/missing data is therefore too rare to evaluate, so a stress test was added: the possession log (counts and points per possession) blanked on every EVAL row with elapsed >= 240 s (6182 rows, 677 games), i.e. what FULL would see if the possession feed were absent.
| remaining regulation total / margin, EVAL | total MAE | margin MAE | total CRPS |
|---|---|---|---|
| intact log: FULL | 8.81 | 8.73 | 6.28 |
| intact: PRIOR_SCORE | 8.99 | 8.89 | 6.37 |
| intact: SCORE_ONLY | 9.20 | 8.97 | 6.54 |
| intact: PRIOR_ONLY | 8.98 | 8.79 | 6.33 |
| log blanked: FULL (zeros fed in) | 15.76 | 10.66 | 11.69 |
| log blanked: PRIOR_SCORE / SCORE_ONLY / PRIOR_ONLY (do not use the log: unchanged) | 8.99 / 9.20 / 8.98 | 8.89 / 8.97 / 8.79 | 6.37 / 6.54 / 6.33 |
Paired differences (game-clustered CI): intact, FULL minus PRIOR_SCORE total MAE -0.17 [-0.29, -0.06], CRPS -0.10 [-0.18, -0.03] (the possession log is worth a small but real amount); blanked, FULL minus PRIOR_SCORE total MAE +6.77 [6.05, 7.45], CRPS +5.32 [4.80, 5.83]. So FULL must never be served with a zero or absent possession log (its pace term reads zero possessions as extremely slow pace): the serving rule is to switch to PRIOR_SCORE (cost 0.17 MAE / 0.10 CRPS vs intact FULL) when possession counts are missing or implausibly low. SCORE_ONLY vs PRIOR_SCORE: +0.21 MAE [-0.04, 0.45], CRPS +0.17 [0.00, 0.33]: the team-form prior is worth about that much. PRIOR_ONLY is within noise of PRIOR_SCORE at the remaining-total level (-0.01 MAE [-0.19, 0.18]).
The 7 naturally low rows (7 games): FULL 13.8 / PRIOR_SCORE 19.5 / SCORE_ONLY 22.9 total MAE; FULL minus PRIOR_SCORE -5.7 [-11.8, +2.3]. Seven games, CI includes zero and the subset is not random: not evidence for or against the fallback. The fallback detector (low-possession ratio) is not wired into serving; this analysis only specifies the rule.

## Limits
Winner quotes cover only 257 EVAL games / 6 dates and the mids are the collector's top-of-book (no depth, no fills). The prior in the direct model is the team-form baseline, not an M model's forecast. EVAL here spans 2026-11-18..23; checkpoint rows in a game are correlated (games are the bootstrap cluster). No result here supports a trade or an edge.
