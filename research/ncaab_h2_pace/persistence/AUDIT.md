# Why is scoring slow at ~16:00, and does the market price it? (EXPLORATORY, Nov 2–23)

State: first scoreboard receipt at 2H ≤ 16:00 (within 60 s), strike nearest 50%. Games with a pregame total, complete plays and both teams in the 2025-26 prior: **802** of 805. 2025-26 league tempo 68.7 possessions per team per game, league PPP 1.092 (367 teams with ≥ 8 games).

## 2. Pace measurement audit

* Observed possessions per team = (FGA − OREB + TO + 0.44·FTA) summed over both teams / 2, from ESPN plays.
* Feature lab / bot `pace_ratio_1h` expected possessions = pregame total / (2 × 1.026) per 40 min, with 1.026 = median 1H PPP of the Nov 2–23 halftime rows. **It has no independent tempo input**: it is the pregame total divided by a common PPP, so any game whose total is high because of efficiency looks 'slow'.
* Independent alternative used below: 2025-26 team tempo (possessions per game), multiplicative tA·tB/league, and expected PPP = offence × opposing defence / league.

Correlation of the two expected-possession measures at 16:00: **0.63**; mean total-implied 44.2 vs tempo 41.2 possessions per team by the clock.

Play-feed age at the decision (decision time − ESPN event time of the last play received): median 75 s, 90th pct 107 s. Plays already played but not yet received: median 6, mean 7.0; possessions missing per team: mean 0.99, 90th pct 1.50; points the scoreboard shows that plays don't: mean 1.87.

Effect on apparent pace (801 games; 1 had no possessions received yet): log(received/expected) averages -0.013 vs true +0.010 (received reads -2.2%). Received PPP 1.060 vs true 1.036 (missing possessions inflate PPP when the scoreboard score is used).

Contrasting games (slowest, fastest, lowest PPP, on-expectation). App State–Yale (401929285, Nov 24) is excluded from the panel by protocol; its order-time values are in the hand-off README §3 / MOTIVATING_REPLAY.md.

| sched_date   |   espn_id |   clock_s |   S |   pre_total |   poss_recv |   poss_true |   exp_poss_total_implied |   exp_poss_tempo |   ppp_true |   exp_ppp |   feed_age_s |   n_plays_missing |
|:-------------|----------:|----------:|----:|------------:|------------:|------------:|-------------------------:|-----------------:|-----------:|----------:|-------------:|------------------:|
| 2026-11-21   | 401911022 |       954 |  78 |      147.64 |       32.52 |       33.02 |                    43.35 |            43.19 |       1.18 |      1.05 |        58.86 |                11 |
| 2026-11-10   | 401925107 |       948 |  78 |      137.33 |       30.1  |       31.1  |                    40.49 |            39.87 |       1.25 |      1.06 |        76.22 |                 4 |
| 2026-11-18   | 401920682 |       957 | 117 |      173.33 |       49.34 |       50.34 |                    50.79 |            39.1  |       1.16 |      1.05 |        41.54 |                 9 |
| 2026-11-21   | 401924884 |       958 | 105 |      161.08 |       46.46 |       47.46 |                    47.16 |            37.4  |       1.11 |      1.05 |        69.64 |                 9 |
| 2026-11-17   | 401925064 |       958 |  53 |      142.33 |       40.52 |       41.96 |                    41.68 |            40.85 |       0.63 |      1.1  |       107.52 |                 7 |
| 2026-11-17   | 401920857 |       958 |  54 |      145.57 |       39.04 |       39.04 |                    42.62 |            40.84 |       0.69 |      1.14 |        44.33 |                 2 |
| 2026-11-21   | 401924722 |       927 |  81 |      162.17 |       43.48 |       45.48 |                    48.5  |            45.48 |       0.89 |      1.19 |        94.37 |                10 |
| 2026-11-06   | 401917949 |       947 |  76 |      161.67 |       43.08 |       44.52 |                    47.7  |            44.51 |       0.85 |      1.11 |       121.84 |                12 |

## 3. Slow possessions vs low efficiency: do they persist, and does the market price it?

One row per game. Continuous OLS with controls (pregame total, logit market P(under), raw acceleration, |pregame spread|); bootstrap 95% CI over games. pace_dev = log(true possessions / tempo-prior expected), ppp_dev = PPP so far − prior PPP.

| outcome                          |   games | coef pace_dev            | coef ppp_dev             |
|:---------------------------------|--------:|:-------------------------|:-------------------------|
| subsequent pace dev (log)        |     802 | +0.642 [+0.546, +0.737]  | +0.287 [+0.209, +0.379]  |
| subsequent PPP dev               |     802 | +0.308 [+0.156, +0.464]  | +0.426 [+0.275, +0.598]  |
| remaining pts − market remaining |     766 | +9.988 [-1.924, +22.752] | +4.106 [-7.571, +16.181] |
| under − market P(under)          |     802 | +0.092 [-0.410, +0.592]  | +0.222 [-0.247, +0.753]  |

Scale: 1 SD of pace_dev = 0.084 (8.7% possessions); 1 SD of ppp_dev = 0.141 PPP.

| group (market P(under) 0.3–0.7)   |   games |   pre_total |   raw_accel |   pace_dev |   after_pace_dev |   ppp_dev |   after_ppp_dev |   rem_all |   mkt_rem |   under |   mkt_p | excess [95% CI]         |
|:----------------------------------|--------:|------------:|------------:|-----------:|-----------------:|----------:|----------------:|----------:|----------:|--------:|--------:|:------------------------|
| slow possessions, ordinary PPP    |     177 |     147.799 |       0.123 |     -0.082 |           -0.024 |     0.033 |           0.045 |    61.554 |    62.199 |   0.508 |   0.498 | +0.011 [-0.059, +0.088] |
| ordinary possessions, low PPP     |     177 |     152.454 |       0.269 |      0.059 |            0.031 |    -0.217 |           0.019 |    64.288 |    64.292 |   0.531 |   0.51  | +0.021 [-0.053, +0.095] |
| both slow and low PPP             |      76 |     148.962 |       0.363 |     -0.075 |           -0.023 |    -0.2   |           0.04  |    64.763 |    62.203 |   0.461 |   0.508 | -0.048 [-0.145, +0.061] |
| neither                           |     328 |     150.555 |       0.064 |      0.054 |            0.042 |     0.005 |           0.063 |    65.046 |    64.185 |   0.494 |   0.501 | -0.007 [-0.059, +0.051] |

Bins are bottom terciles within the 0.3–0.7 market band; the continuous estimate above is the main result.


## 4. Anchor statistic check


**halftime first signals (feature lab)**: 826 games. |pregame-anchor − straight-line| < 2 pts: 14.8%; < 5: 29.4%. Median D +7.3 pts (IQR +0.4 … +14.4).

By |D| (points; err = actual remaining − forecast, + = forecast too low):

| bin   |   games |   market_minus_anchor |   market_minus_straight |   err_market |   err_anchor |   err_straight |   mae_market |   mae_anchor |   excess |
|:------|--------:|----------------------:|------------------------:|-------------:|-------------:|---------------:|-------------:|-------------:|---------:|
| <2    |     122 |                  0.96 |                    1.02 |         2.55 |         3.52 |           3.57 |         9.11 |         9.4  |    -0.05 |
| 2–5   |     121 |                  0.86 |                    1.61 |         1.53 |         2.39 |           3.14 |         9.55 |         9.69 |    -0.1  |
| 5–10  |     202 |                  0.8  |                    4.4  |         0.33 |         1.13 |           4.73 |         8.91 |         9.19 |     0.01 |
| ≥10   |     381 |                  0.29 |                   14.02 |         0.48 |         0.77 |          14.5  |         9.76 |         9.76 |    -0.01 |

With |D| ≥ 5 (583 games): corr(anchor weight, excess) +0.079; corr(market − anchor in points, excess) +0.035.


**16:00 state**: 766 games. |pregame-anchor − straight-line| < 2 pts: 15.7%; < 5: 39.8%. Median D +5.6 pts (IQR +0.6 … +10.4).

By |D| (points; err = actual remaining − forecast, + = forecast too low):

| bin   |   games |   market_minus_anchor |   market_minus_straight |   err_market |   err_anchor |   err_straight |   mae_market |   mae_anchor |   excess |
|:------|--------:|----------------------:|------------------------:|-------------:|-------------:|---------------:|-------------:|-------------:|---------:|
| <2    |     120 |                  2.46 |                    2.55 |        -0.42 |         2.04 |           2.13 |         9.22 |         8.8  |     0.02 |
| 2–5   |     185 |                  2    |                    3.33 |         1.06 |         3.06 |           4.38 |         7.28 |         7.6  |    -0.05 |
| 5–10  |     231 |                  1.55 |                    6.59 |        -0.53 |         1.02 |           6.06 |         8.36 |         8.52 |     0.03 |
| ≥10   |     230 |                  0.57 |                   12.53 |         2.23 |         2.8  |          14.76 |        10.08 |         9.82 |    -0.02 |

With |D| ≥ 5 (461 games): corr(anchor weight, excess) +0.042; corr(market − anchor in points, excess) -0.011.
