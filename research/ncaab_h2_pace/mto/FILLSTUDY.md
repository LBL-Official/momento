# Paired baseline-vs-challenger fill study: mid-major media timeouts (dev, out-of-fold Nov 11–23)

Eligible mid-major games 339; baseline signals 75, challenger signals 87. Strict print fills within 300 s. Frozen forward tests untouched. Displayed depth is not available in our projected quotes; pre-order prints stand in for liquidity.

## 1. Selection overlap

Games: {'same strike': 40, 'challenger only': 36, 'baseline only': 24, 'different strikes': 11}

| group             | model      |   size |   games |   filled games |   contracts |   ¢ per filled contract |   equal-wt ¢ per filled game |   $ total |   $ per eligible game |
|:------------------|:-----------|-------:|--------:|---------------:|------------:|------------------------:|-----------------------------:|----------:|----------------------:|
| baseline only     | baseline   |    100 |      24 |             10 |      851.17 |                  -10.92 |                        -7.72 |    -92.96 |                 -0.27 |
| baseline only     | baseline   |    800 |      24 |             10 |     4744.46 |                   -5.69 |                        -7.72 |   -269.73 |                 -0.8  |
| challenger only   | challenger |    100 |      36 |             14 |      990.93 |                   -8.67 |                         7.92 |    -85.9  |                 -0.25 |
| challenger only   | challenger |    800 |      36 |             14 |     4314.07 |                  -21.66 |                         7.92 |   -934.49 |                 -2.76 |
| different strikes | baseline   |    100 |      11 |              8 |      763.46 |                   17.6  |                        17.83 |    134.33 |                  0.4  |
| different strikes | baseline   |    800 |      11 |              8 |     4963.46 |                   21.81 |                        17.83 |   1082.69 |                  3.19 |
| different strikes | challenger |    100 |      11 |              6 |      600    |                    4.41 |                         4.41 |     26.45 |                  0.08 |
| different strikes | challenger |    800 |      11 |              6 |     3454.66 |                    0.65 |                         4.41 |     22.51 |                  0.07 |
| same strike       | baseline   |    100 |      40 |             20 |     1730.26 |                    1.99 |                         4.67 |     34.5  |                  0.1  |
| same strike       | baseline   |    800 |      40 |             20 |     6085.67 |                   -4.75 |                         4.67 |   -289.31 |                 -0.85 |
| same strike       | challenger |    100 |      40 |             20 |     1730.26 |                    1.99 |                         4.67 |     34.5  |                  0.1  |
| same strike       | challenger |    800 |      40 |             20 |     6085.67 |                   -4.75 |                         4.67 |   -289.31 |                 -0.85 |

baseline 100: total $+75.87 (+2.27¢/filled); largest winning game 401918988 $+74.67; without it $+1.20 (+0.04¢/filled).

baseline 800: total $+523.65 (+3.32¢/filled); largest winning game 401918988 $+597.36; without it $-73.71 (-0.49¢/filled).

challenger 100: total $-24.95 (-0.75¢/filled); largest winning game 401920973 $+60.58; without it $-85.53 (-2.66¢/filled).

challenger 800: total $-1201.29 (-8.67¢/filled); largest winning game 401924266 $+444.48; without it $-1645.77 (-12.61¢/filled).


## 2. 100 vs 800 on identical signals and tape

Nested (100 sequence = 800 sequence truncated): 100% of 162 signals.

|                                          | 0        | 1          |
|:-----------------------------------------|:---------|:-----------|
| model                                    | baseline | challenger |
| signals                                  | 75       | 87         |
| orders with fill                         | 38       | 40         |
| contracts 100                            | 3344.89  | 3321.19    |
| contracts 800                            | 15793.59 | 13854.4    |
| increment contracts                      | 12448.7  | 10533.21   |
| of which same print                      | 4393.04  | 4357.51    |
| of which later prints                    | 8055.66  | 6175.7     |
| increment $                              | 447.78   | -1176.34   |
| increment ¢/contract                     | 3.6      | -11.17     |
| $ on same-print extras                   | -504.12  | -432.7     |
| $ on later-print extras                  | 951.89   | -743.64    |
| markout +15 s ¢/contract (all 800 fills) | -8.58    | -7.67      |
| markout +30 s                            | -8.67    | -7.69      |
| markout +60 s                            | -9.48    | -7.92      |
| markout +60 s on increment only          | -5.69    | -4.28      |
| settlement ¢/contract (800)              | 3.32     | -8.67      |

Challenger games driving the increment (worst five by incremental $):

|   espn_id | sched_date   | ticker                            |   no_bid |   under |   q100 |   q800 |   inc_same_print |   inc_later |   inc_usd |
|----------:|:-------------|:----------------------------------|---------:|--------:|-------:|-------:|-----------------:|------------:|----------:|
| 401927357 | 2026-11-18   | KXNCAAMBTOTAL-26NOV18PFWBRAD-145  |     0.55 |       0 |    100 |    800 |           700    |        0    |   -388.08 |
| 401921038 | 2026-11-14   | KXNCAAMBTOTAL-26NOV14JKSTWIN-145  |     0.54 |       0 |    100 |    800 |            50    |      650    |   -381.08 |
| 401920073 | 2026-11-12   | KXNCAAMBTOTAL-26NOV12UMKCGMU-138  |     0.49 |       0 |    100 |    800 |            38.33 |      661.67 |   -346.08 |
| 401921029 | 2026-11-23   | KXNCAAMBTOTAL-26NOV23GASONKU-149  |     0.49 |       0 |    100 |    800 |           216    |      484    |   -346.08 |
| 401920373 | 2026-11-16   | KXNCAAMBTOTAL-26NOV16TXSOUCSD-189 |     0.45 |       0 |    100 |    800 |            48.8  |      651.2  |   -318.08 |


## 3. Actionable coefficients (data available before the post / cancel decision)

Posting: OLS of incremental $ (800 vs 100, unfilled = 0) on standardized predictors; per-fold sign; game bootstrap CI (pooled).

| predictor (per 1 SD)   |      SD |   $ per signal |     lo |    hi | fold 2026-11-11   | fold 2026-11-14   | fold 2026-11-17   | fold 2026-11-20   | fold 2026-11-23   |
|:-----------------------|--------:|---------------:|-------:|------:|:------------------|:------------------|:------------------|:------------------|:------------------|
| spread_c               |    1.82 |           6.56 |  -8.42 | 26.29 | +                 | +                 | +                 | −                 | +                 |
| pre_prints_120s        | 2910.72 |          11.35 | -14.97 | 83.5  | +                 | +                 | −                 | −                 | +                 |
| nb_move_pre60_c        |    2.82 |          -5.73 | -25.67 | 16.88 | −                 | +                 | +                 | +                 | −                 |
| disagree_c             |    3.67 |           3.88 | -14.12 | 24.04 | +                 | +                 | +                 | −                 | +                 |

157 signals (108 games, both models pooled; a game picked by both counts twice).


Resting: $ filled in the next 15 s on the remaining quantity vs NEW neighbour move since posting (¢, + = toward the over) and seconds since posting.

| predictor (per 1 SD)         |    SD |   $ per slice |     lo |    hi |
|:-----------------------------|------:|--------------:|-------:|------:|
| neighbour move since posting |  4.79 |        -1.601 | -4.274 | 0.812 |
| seconds since posting        | 86.2  |        -0.691 | -2.101 | 0.675 |

Slices after the neighbours moved ≥ 2¢ toward the over: 619 slices, fills 14821 contracts, $-927.70 (-6.26¢/contract) vs all other slices $+250.05 (+1.69¢/contract).


## 4. Bot comparison (fit adaptive rule on folds before 2026-11-20, score on 2026-11-20 onward)

Scored block: 2026-11-20 … 2026-11-23, 118 eligible mid-major games.

| model      | policy                                                                             |   signals |   contracts filled |   $ total |   $ per eligible game |   $ per calendar week |   worst game $ |
|:-----------|:-----------------------------------------------------------------------------------|----------:|-------------------:|----------:|----------------------:|----------------------:|---------------:|
| baseline   | fixed 100                                                                          |        19 |            1307    |    -97.21 |                 -0.82 |               -170.12 |         -59.43 |
| baseline   | fixed 800                                                                          |        19 |            6111.48 |     96.58 |                  0.82 |                169.02 |        -467.44 |
| baseline   | adaptive (800 if spread ≤ 3¢ else 100; no cancel)                                  |        19 |            5880.48 |    155.09 |                  1.31 |                271.41 |        -467.44 |
| challenger | fixed 100                                                                          |        23 |            1441    |   -126.23 |                 -1.07 |               -220.91 |         -59.43 |
| challenger | fixed 800                                                                          |        23 |            5777.55 |   -412.87 |                 -3.5  |               -722.53 |        -395.52 |
| challenger | adaptive (800 if spread ≤ 1¢ else 100; cancel if neighbours move ≥ 1¢ toward over) |        23 |             614    |    -61.78 |                 -0.52 |               -108.12 |         -52.44 |

## Reading (exploratory; dev data only, the frozen forward tests are unchanged)

1. **Selection: the baseline's profit is one game.**
   - Baseline: +$75.87 at 100 and +$523.65 at 800, but game 401918988 alone is +$74.67 / +$597.36. Without it the
     baseline is +$1.20 (+0.04¢/filled) at 100 and −$73.71 (−0.49¢) at 800.
   - The 36 challenger-only games lost −$934 at 800 (−21.7¢/filled). The 24 baseline-only games also lost (−$270
     at 800).
   - No repeatable strike-selection lead.
2. **Size: the increment loses on both the same print and later prints.**
   - Challenger increment −$1,176 on 10,533 contracts (−11.2¢), confirming your estimate. Same-print extras
     −$433, later-print extras −$744.
   - Every 100-contract sequence is nested in its 800 counterpart (162 of 162).
3. **Timing: the loss is mostly in place at the fill.**
   - NO-bid markouts on all 800-contract fills are −7.7¢ (challenger) and −8.6¢ (baseline) after only 15 s, and
     barely change by 60 s.
   - A shorter order lifetime alone would not avoid it. The information arrives with the print that fills us.
4. **Cancellation lead.**
   - While an order rests, fills that come after the neighbouring strikes' mids moved ≥ 2¢ toward the over since
     posting lose −6.3¢/contract (14,821 contracts). All other fills earn +1.7¢.
   - The regression slope has the same sign (−$1.60 per SD per 15-s slice) but its CI includes 0.
   - Posting-time predictors (spread, prior prints, prior neighbour move, model−mid) have unstable signs across folds
     and CIs that include 0. Nothing tells us before posting which bids can take more size.
5. **Adaptive rule.** Chosen on Nov 11–19 and scored on Nov 20–23 (23 challenger signals, 118 eligible games):

   | Challenger policy | Net |
   |---|---|
   | Fixed 100 | −$126 |
   | Fixed 800 | −$413 |
   | Adaptive (800 if spread ≤ 1¢, cancel on a 1¢ neighbour move) | −$62 |

   It loses less but still loses, on 4 days. For the baseline the chosen rule had no cancel (+$155 vs +$97 fixed
   800, carried by the same kind of single-game swing). **The adaptive rule has not earned its complexity yet.**

**Candidate for a forward paper run** (written down so it can be frozen before Nov 25+ games are looked at; not yet
frozen or scheduled):
- Mid-major games, first 2H media timeout, frozen baseline strike selection (edge ≥ 3¢, NO bid 25–60¢).
- Post 100 contracts at the NO bid. Raise to 800 only if the YES spread ≤ 1¢.
- Cancel all remaining quantity as soon as either neighbouring strike's mid has moved ≥ 1¢ toward the over since
  posting, or at 300 s.
- Measure fills against prints, settlement P&L and +15/30/60 s markouts per filled contract.
