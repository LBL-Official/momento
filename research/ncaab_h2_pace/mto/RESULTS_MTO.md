# Media-timeout test (dev, chronological out-of-fold, Nov 2–23)

Folds: ['2026-11-11', '2026-11-14', '2026-11-17', '2026-11-20', '2026-11-23'] (expanding). OOS games 532, strikes 7088.

**Remaining points MAE**: baseline 8.67, challenger 8.82; challenger − baseline +0.15 [-0.11, +0.54] (negative = possessions help)

**Brier (lower is better; differences game-clustered, negative = first is better)**

| set                      |   strikes |   games |   Brier_mkt |   Brier_base |   Brier_chal | chal−base                  | chal−mkt                   | base−mkt                   |
|:-------------------------|----------:|--------:|------------:|-------------:|-------------:|:---------------------------|:---------------------------|:---------------------------|
| all strikes 5–95%        |      5457 |     526 |      0.1496 |       0.1514 |       0.152  | +0.0006 [-0.0016, +0.0029] | +0.0024 [-0.0008, +0.0054] | +0.0018 [-0.0008, +0.0045] |
| NO bid 25–60¢            |      1519 |     512 |      0.2347 |       0.2388 |       0.2385 | -0.0003 [-0.0046, +0.0036] | +0.0038 [-0.0022, +0.0099] | +0.0041 [-0.0012, +0.0096] |
| NO bid 25–60¢, mid-major |       916 |     327 |      0.237  |       0.2406 |       0.2411 | +0.0005 [-0.0046, +0.0052] | +0.0041 [-0.0044, +0.0131] | +0.0036 [-0.0037, +0.0104] |

**Selection economics at the media timeout (one strike per game; fill model = prints within 300 s)**

| rule                                                        |   eligible_games |   signals |   under |   mkt_p |   model_p |   net_c_assumed_fill | ci           |   100_opt_unfilled |   100_opt_partial |   100_opt_net_c_per_filled |   100_opt_net_c_per_elig_game |   100_strict_unfilled |   100_strict_partial |   100_strict_net_c_per_filled |   100_strict_net_c_per_elig_game |
|:------------------------------------------------------------|-----------------:|----------:|--------:|--------:|----------:|---------------------:|:-------------|-------------------:|------------------:|---------------------------:|------------------------------:|----------------------:|---------------------:|------------------------------:|---------------------------------:|
| challenger: max-edge strike, edge ≥ 3¢                      |              528 |       163 |   0.509 |   0.49  |     0.563 |                2.68  | -4.7 … +10.1 |              0.362 |             0.141 |                     -4.338 |                        -0.723 |                 0.497 |                0.092 |                        -5.361 |                           -0.719 |
| challenger: same, mid-major only                            |              339 |        87 |   0.54  |   0.493 |     0.565 |                5.448 | -4.4 … +15.4 |              0.402 |             0.149 |                      1.618 |                         0.205 |                 0.54  |                0.103 |                        -0.751 |                           -0.074 |
| baseline: max-edge strike, edge ≥ 3¢                        |              528 |       132 |   0.508 |   0.497 |     0.557 |                1.69  | -6.8 … +10.2 |              0.348 |             0.144 |                     -2.642 |                        -0.366 |                 0.462 |                0.114 |                        -3.691 |                           -0.427 |
| baseline: same, mid-major only                              |              339 |        75 |   0.52  |   0.495 |     0.549 |                3.112 | -6.8 … +13.4 |              0.36  |             0.173 |                      6.191 |                         0.725 |                 0.493 |                0.107 |                         2.268 |                            0.224 |
| market (control, edge<0 always): max-edge strike, edge ≥ 3¢ |              528 |        41 |   0.293 |   0.444 |     0.444 |              -11.26  | -24.7 … +3.0 |              0.537 |             0.244 |                    -32.504 |                        -0.734 |                 0.634 |                0.171 |                       -42.679 |                           -0.858 |
| market (control, edge<0 always): same, mid-major only       |              339 |        32 |   0.281 |   0.439 |     0.439 |              -11.812 | -26.8 … +3.8 |              0.594 |             0.219 |                    -27.383 |                        -0.567 |                 0.688 |                0.156 |                       -44.891 |                           -0.767 |
| reference: strike nearest 42.5¢, every game                 |              528 |       512 |   0.438 |   0.435 |   nan     |                0.757 | -3.6 … +5.1  |              0.381 |             0.182 |                     -0.749 |                        -0.36  |                 0.518 |                0.139 |                        -3.587 |                           -1.342 |

800-contract fills:

| rule                                                        |   800_opt_unfilled |   800_opt_partial |   800_opt_net_c_per_filled |   800_opt_net_c_per_elig_game |   800_strict_unfilled |   800_strict_partial |   800_strict_net_c_per_filled |   800_strict_net_c_per_elig_game |
|:------------------------------------------------------------|-------------------:|------------------:|---------------------------:|------------------------------:|----------------------:|---------------------:|------------------------------:|---------------------------------:|
| challenger: max-edge strike, edge ≥ 3¢                      |              0.362 |             0.38  |                    -11.181 |                        -1.247 |                 0.497 |                0.307 |                       -10.331 |                           -0.88  |
| challenger: same, mid-major only                            |              0.402 |             0.437 |                     -8.25  |                        -0.574 |                 0.54  |                0.333 |                        -8.671 |                           -0.443 |
| baseline: max-edge strike, edge ≥ 3¢                        |              0.348 |             0.409 |                     -6.345 |                        -0.565 |                 0.462 |                0.364 |                        -6.056 |                           -0.412 |
| baseline: same, mid-major only                              |              0.36  |             0.427 |                      5.212 |                         0.37  |                 0.493 |                0.347 |                         3.316 |                            0.193 |
| market (control, edge<0 always): max-edge strike, edge ≥ 3¢ |              0.537 |             0.366 |                    -45.842 |                        -0.482 |                 0.634 |                0.268 |                       -49.13  |                           -0.498 |
| market (control, edge<0 always): same, mid-major only       |              0.594 |             0.344 |                    -44.438 |                        -0.411 |                 0.688 |                0.25  |                       -50.256 |                           -0.438 |
| reference: strike nearest 42.5¢, every game                 |              0.381 |             0.406 |                     -3.155 |                        -0.982 |                 0.518 |                0.32  |                        -4.007 |                           -0.958 |

**Coefficients (full Nov 2–23 fit; remaining points per unit)**

| feature        |   challenger |   baseline |
|:---------------|-------------:|-----------:|
| pre_total      |        0.234 |      0.309 |
| abs_pre_margin |       -0.096 |     -0.104 |
| S              |        0.28  |      0.06  |
| m              |        4.975 |      4.169 |
| abs_margin     |       -0.017 |      0.007 |
| pace40_1h      |       -0.086 |    nan     |
| pace_2h_rate   |        0.576 |    nan     |
| ppp_1h         |      -13.207 |    nan     |
| ppp_2h         |       -2.303 |    nan     |
| 3p_luck_pts    |       -0.127 |    nan     |
| fta_rate       |       -0.964 |    nan     |