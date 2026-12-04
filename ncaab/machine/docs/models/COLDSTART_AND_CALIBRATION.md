# Cold-start rules and calibration checks for M2 / M3 / M4 (2026-12-03)

## Cold-start rules (enforced in code, tested)
| model | needs | otherwise |
|---|---|---|
| M2 | both teams >= 3 earlier 2026-27 games (strictly before the target ET date, PIT-known at cutoff) | `Unavailable(COLD_START)` |
| M3 | both teams >= 5 earlier games (the last-5 sequence must exist) | `Unavailable(COLD_START)` |
| M4 | both teams >= 3 earlier games (team vector) | `Unavailable(COLD_START)` |
| pool | M2 >= 300 / M3 >= 250 / M4 >= 150 usable training games dated before the target | `NotEligible` (the trigger waits) |
Nothing is filled. In the 2026-12-01 end-to-end slate (66 games) M2 forecast 56, M3 54, M4 56.

## Is a partial-history fallback justified? **No** (measured)
Experiment (`tools/m234/coldstart_experiment.py`, 2026-11-10..12-01, walk-forward): of the games the served rule refuses, **49 have a side with ZERO earlier games** (non-D1 or unseen teams; no fallback can exist) and **26** have both sides with 1-2 earlier games (20 with 1, 6 with 2). For those 26 a labelled fallback (form shrunk to the league mean by n/(n+3), `partial_history=1`) gave:
win Brier 0.076 vs flat 0.107 (-0.032 [-0.052,-0.009]) but **the home team won all 26** (they are mismatches), margin MAE 34.1 vs flat 36.1 (-2.0 [-4.3,+0.2]) with margin bias -33.7 (the model cannot see mismatches this large), and M1 on the same 26 games has Brier 0.0002 and margin MAE 18.6 (fallback worse by +15.5 [+7.9,+22.4] MAE). Total MAE 14.0 vs flat 16.0 is the only real gain.
Conclusion: cold-start games are mostly mismatches against sides with no D1 history, which M1 (conference-level effects, `NONE` bucket) forecasts better; n = 26 cannot support a fallback. **Rule: M2/M3/M4 stay silent on cold-start games; the supervisor's comparison should be on the games all models cover.** Revisit when college rows per team reach ~8 (mid-December) or if a pre-season prior (ticket) is added. The experiment code stays (`pregame_features(..., partial_k=k)`), unused by the served path.

## Calibration check on finished games (`tools/m234/calibration.py`)
Chronological and PIT: for every ET date D, fit on games dated before D only, forecast D's completed games, pool, score. Output `~/MomentoArchive/ncaab/machine/m234/calibration/<MODEL>_<version>.json` (reliability bins, ECE, logit slope/intercept, Brier/log loss vs flat, margin/total bias, 50/90% coverage, first-vs-second-half stability, verdict). Regenerate with `python tools/m234/calibration.py all [first] [last]` (NCAAB_STRYKE_DATA set).
| model | n (window) | win slope / intercept / ECE | Brier (flat) | margin bias / cov50 / cov90 | total bias / cov50 / cov90 | verdict |
|---|---|---|---|---|---|---|
| M2 0.2.0 | 498 (11-20..11-30) | 1.09 / 0.03 / 0.031 | 0.2021 (0.2358) | +0.7 / 0.54 / 0.92 | +2.6 / 0.48 / 0.88 | win calibrated, margin ok, **total +2.6 high** |
| M3 0.1.0-reduced | 187 (11-26..11-30) | 1.29 / -0.01 / 0.060 | 0.2050 (0.2298) | +0.5 / 0.54 / 0.90 | -2.2 / 0.51 / 0.89 | **not calibrated by the rule (slope 1.29: under-confident; n small)**, total -2.2 |
| M4 0.3.0 | 643 (11-17..11-30) | 1.04 / -0.17 / 0.038 | 0.1887 (0.2306) | +0.6 / 0.57 / 0.92 | -1.8 / 0.44 / **0.81** | win calibrated, margin ok, total -1.8, **total interval too narrow** |
Rule used for the verdict: slope in [0.75,1.25] and ECE < 0.06; |bias| < 1.5 pts; coverage 50% in [.4,.6], 90% in [.85,.95]. Stability: the total bias flips sign across halves for M3 (+1.2 / -5.6) and moves for M4 (-3.5 / -0.1), M2 (+3.3 / +2.0): all three track a November scoring-rate drift that none of them models; margin biases stay within about +-3. These are dev checks on the same block the models were developed against; the supervisor's own forward record (dates after 12-03) is the evidence that counts.
