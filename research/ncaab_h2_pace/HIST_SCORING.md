# NCAAB H2 pace: scoring-only benchmarks on prior seasons

Research only. These are ESPN play-by-play scoring benchmarks for **P5-vs-P5 games only** (the local stores hold
nothing else). No market data and no 2026-27 data are used. Under PROTOCOL §3 this is scoring-only DEV history.
The runner is `hist_scoring.py`
(`nice -n 10 uv run --with duckdb --with pandas --with numpy --with pyarrow python research/ncaab_h2_pace/hist_scoring.py`;
it processes one game at a time and peaked at about 250 MB RSS). Outputs are in `~/MomentoArchive/ncaab/h2pace/hist/`.

* **TRAIN 2024-25:** `Backtesting Suite/Data/NCAAB/2024-2025/warehouse/raw/espn/summary/*.json` (819 summaries).
* **TEST 2025-26:** `Backtesting Suite/Data/NCAAB/2025-2026/warehouse/raw/espn/summary/*.json` (849 summaries). These are
  the same 847 ESPN ids as `ROLLER/data/ncaab/2025_2026/canonical/pbp`, which is derived from them. Raw summaries are used
  for both seasons, so one parser handles both and the pickcenter is available.
* **Pregame total:** the ESPN pickcenter DraftKings `overUnder` (equal to the closing total). It is present for 793 of
  836 kept TEST games and 0 of 801 TRAIN games, because the 2024-25 pickcenter is empty. Anything that uses the pregame
  total (PT) is therefore TEST-only. E_PT and B_PT are cross-fitted in 5 chronological folds within 2025-26 and are
  **EXPLORATORY**.

## Data handling and drops

* `sequenceNumber` is not game order: late-inserted plays receive high numbers. Sorting by sequence produces backward
  scores in 40% of games. Plays are therefore ordered by (period, clock descending, feed order), and the score at a clock
  is the maximum within that (period, clock) group, because free-throw trips carry inconsistent intermediate scores. Under
  this ordering, 4 of 1,661 games still run backwards across clocks, and they are dropped.
* Kept 801 of 819 games for 2024-25 and 836 of 849 for 2025-26. Dropped games:

| Reason | 2024-25 | 2025-26 |
|---|---|---|
| No plays | 5 | 2 |
| Score runs backwards across clocks | 4 | 0 |
| One team's score jumps by more than 4 points between clocks (missing plays) | 7 | 10 |
| Half does not end at 0:00 | 2 | 0 |
| Last play's score differs from the final score | 0 | 1 |

* No duplicate play ids were found. Overtime is period ≥ 3. Every kept game has all six 2H clock states within 60 s.
* A state at clock X is the score group at the first 2H clock ≤ X. Its m is the actual clock reading (mean 15.87 at
  16:00).

## 1. Paired difference D = S2 − F (2H regulation points minus 1H points)

| | n | mean | median | SD | 95% CI (game bootstrap) |
|---|---|---|---|---|---|
| 2024-25 | 801 | 8.07 | 8.0 | 13.8 | 7.14 – 9.03 |
| 2025-26 | 836 | 7.55 | 7.0 | 14.8 | 6.56 – 8.57 |
| Pooled | 1637 | 7.80 | 7.0 | 14.3 | 7.14 – 8.53 |

**H775 is consistent on average:** t versus 7.75 is +0.65 for 2024-25, −0.40 for 2025-26 and +0.14 pooled.

**H775 is badly wrong conditionally, because 1H points regress to the mean:**

| F tercile (pooled) | F range | D mean [CI] |
|---|---|---|
| Low | 37–66 | **+16.6** [15.6, 17.7] |
| Mid | 67–75 | +6.6 [5.6, 7.5] |
| High | 76–106 | **−0.7** [−1.8, 0.4] |

Regressions:

* D on F has slope −0.69 in TRAIN and −0.82 in TEST. Equivalently, S2 on F has slope 0.31 [0.23, 0.39] in TRAIN and
  0.18 [0.10, 0.26] in TEST.
* In TEST, D on (F − PT/2) has slope −1.00 [−1.09, −0.92]. In the joint fit D = 13.6 − 1.00·F + 0.43·PT, which means
  **S2 ≈ 13.6 + 0.43·PT with essentially no weight on F once the pregame total is known**. The 1H overshoot or
  undershoot relative to the line carries no information about 2H regulation points.
* By PT tercile (TEST), D is 7.9, 8.9 and 6.1 (all CIs overlap).

## 2. Pace, efficiency and free throws (pooled; per-season values in `halves.csv`)

| | 1H | 2H |
|---|---|---|
| Points | 70.5 | 78.3 |
| Possessions per team | 33.32 | 33.44 |
| Pace (combined possessions per min) | 3.33 | 3.34 |
| Points per possession | 1.059 | 1.172 |
| FTA (combined) | 14.3 | 24.3 |
| FTM | 10.5 | 18.0 |
| Fouls | 14.1 | 20.0 |
| Turnovers | 11.5 | 10.3 |

* Midpoint decomposition of D (7.80): pace contributes **+0.30** and efficiency **+7.50**.
* Free-throw points contribute **+7.49** [7.09, 7.89], and non-FT points +0.31 [−0.33, 0.97].
* **The 2H uplift is almost entirely free throws.** It comes from bonus fouling, which raises PPP rather than
  possessions.

## 3. Clock curve and late fouling

* The per-minute curve is in `minute_curve.csv`. The pooled average is about 3.5 points per minute in the 1H and 3.8–3.9
  in the 2H. The final minute averages 6.24 points.
* The TRAIN 2H share of points remaining after each clock is:

| 2H clock | 16:00 | 12:00 | 8:00 | 4:00 | 2:00 |
|---|---|---|---|---|---|
| Share of 2H points still to come | 0.812 | 0.618 | 0.427 | 0.229 | 0.133 |
| Uniform share | 0.800 | 0.600 | 0.400 | 0.200 | 0.100 |

* The table below shows pooled remaining regulation points (rem), and their rate as a ratio to the game's own 2H rate,
  by |margin| (full table: `remaining_by_margin.csv`).

| Clock | All | 0-3 | 4-7 | 8-10 | 11-15 | 16+ |
|---|---|---|---|---|---|---|
| 16:00 | 62.9 (1.01) | 61.6 | 62.7 | 61.5 | 64.6 | 64.3 |
| 8:00 | 32.7 (1.06) | 32.3 | 32.5 | 33.2 | 33.0 | 32.5 |
| 4:00 | 17.1 (1.13) | 16.2 (1.11) | 17.9 (1.19) | **19.2 (1.24)** | 18.1 (1.17) | 15.2 (1.00) |
| 2:00 | 9.6 (1.31) | 9.1 (1.30) | 11.4 (1.58) | **12.5 (1.67)** | 9.5 (1.28) | 7.1 (0.97) |

* As a share of the pregame total, remaining points at 2:00 are 0.08 for margins 4–10 against 0.05 under a uniform pace.
  At 16:00 they are 0.41–0.43 against 0.40.
* Fouling peaks at 4–10-point margins inside the last 4 minutes. Margins of 16+ show none.

## 4. P(OT) by |margin| and minutes left (pooled, Wilson 95% intervals in `p_ot.csv`)

| Clock | 0 | 0-3 | 4-7 | 8-10 | 11-15 | 16+ |
|---|---|---|---|---|---|---|
| 16:00 | .14 | .10 | .09 | .06 | .04 | .01 |
| 12:00 | .11 | .13 | .06 | .07 | .03 | .01 |
| 8:00 | .16 | .15 | .08 | .05 | .02 | .00 |
| 4:00 | .28 | .17 | .09 | .03 | .01 | .00 |
| 2:00 | .27 | .19 | .09 | .01 | .00 | .00 |

* The unconditional OT rate is 6.2% (101 of 1,637 games; 6.1% in 2024-25 and 6.2% in 2025-26).
* Mean OT points are 26.9 per OT game and 21.1 per OT period. 21 games went to more than one OT.

## 5. Forecasts of remaining regulation points (fitted on TRAIN, scored on TEST, n = 836)

* **At 16:00:**

| Method | MAE | RMSE | Bias (actual − forecast) | Residual SD | ΔMAE vs C [95% CI] |
|---|---|---|---|---|---|
| A straight line | 10.44 | 13.22 | +5.83 | 11.88 | +0.52 [0.15, 0.92] |
| C H775 uniform | 9.92 | 12.51 | +0.36 | 12.51 | – |
| C' (TRAIN uplift 8.07) | 9.92 | 12.51 | +0.11 | 12.51 | −0.00 [−0.02, 0.02] |
| C'' (TRAIN curve) | 10.00 | 12.61 | −0.89 | 12.59 | +0.09 [0.01, 0.17] |
| **E regression** | **7.94** | **10.12** | +0.33 | 10.12 | **−1.98 [−2.36, −1.59]** |
| E_PT (exploratory) | 8.74 | 10.99 | −0.05 | 11.00 | −1.18 [−1.72, −0.64] |
| B_PT = PT × share (exploratory) | 8.72 | 11.01 | −0.04 | 11.01 | −1.20 [−1.73, −0.67] |

* MAE at the other clocks (C → E): 12:00 8.20 → 6.91; 8:00 6.69 → 5.86; 4:00 5.03 → 4.57; 2:00 4.03 → 3.67. E beats C at
  every clock, with CIs that exclude 0.
* C under-forecasts late (bias +1.85 at 4:00 and +2.25 at 2:00) because it ignores fouling.
* A is worst at every clock: it extrapolates the 1H rate and misses the 2H free-throw uplift.
* E's signal comes mostly from **pace so far** (+9.3 points per possession-per-minute at 16:00) and the 2H points so far.
  F gets almost no weight.
* E_PT is worse than E because it was cross-fitted on only about 630 TEST rows. B_PT shows that the pregame total alone
  already beats H775 by 1.2 MAE.

## 6. Residual table

* File: `residual_table.csv`.
* Rows are (clock in {20, 16, 12, 8, 4, 2}) × (|margin| bin plus ALL) × method (E, C''). Columns are n, n_train, n_test,
  mean, SD and quantiles q05/q25/q50/q75/q95.
* Data are pooled TRAIN+TEST. TRAIN residuals are in-sample (E is OLS per clock) and TEST residuals are out-of-sample.
* At 16:00 the E residual SD is 10.1 (q05 −15.5, q95 +17.5); C'' is 12.4.
* At 4:00, E is 5.8 and C'' is 6.3. At 2:00, E is 4.7 and C'' is 5.1.
* Residuals are right-skewed: the median sits below the mean.

## Caveats

* P5-only. The 2026-27 panel includes non-P5 D-I games with lower totals. Re-check the curve and P(OT) on DEV before
  carrying them over.
* Possessions are estimated from plays. Team-attributed FGA, OREB, TO and FTA are those with `team.id`. Team or dead-ball
  rebounds are not counted as OREB.
* The pregame total is DraftKings' closing number (the ESPN snapshot was taken after the game) and exists only for 2025-26.
