# Identity-games comparison, M5-M8 vs Elo / flat / market / M1

**Games.** The 677 EVAL games of the M1 model half (2026-11-18..11-30, never used for any choice); 676 exist in the store copy. M5 forecasts all 676; M6, M7, M8
forecast the **585** where both teams had >= 3 earlier 2026-27 games (cold start is `Unavailable`, never filled). The **common set** is those 585. 281 of
the 676 have a pre-tip DraftKings line (last scoreboard snapshot before tip, **not a closing line**, can be hours old; no model ever sees it).

**Benchmarks (all PIT, constants chosen on DEV only).** FLAT: expanding home-win rate / margin / total. ELO: margin Elo, k and home advantage chosen jointly on DEV
by margin MSE over a grid (k 0.22, hfa 16 pts; the raw mean home margin of ~21 pts in November is the schedule confound: hosts of buy games are far stronger
than visitors). MARKET: de-vigged moneyline, else normal around the spread with DEV-fitted bias and sd. M1: `ncaab-machine-mcs1/1.1.0` scores from its own EVAL run.

**Rule (NBA V1, transposed).** A model is called better than a benchmark only if the paired game-bootstrap 95% CI of the log-loss difference (2,000 resamples,
seed 20261203) is entirely below 0 **and** the test survives Holm-Bonferroni over its family. Families: {M5..M8} x {ELO, FLAT} on the common set (8 tests);
{M5..M8} x MARKET on the line subset (4 tests). M1 is a reference, not a family member. Otherwise the result is reported plainly, no claim.

## Win probability, common set (n = 585), lower is better

| model | log loss | Brier | accuracy | calibration slope |
|---|---|---|---|---|
| M5 (1.1.0) | **0.5231** | 0.1799 | 0.697 | 1.07 |
| M1 | 0.5369 | 0.1854 | 0.696 | 1.19 |
| ELO | 0.5930 | 0.2025 | 0.682 | 0.82 |
| M6 | 0.6172 | 0.2116 | 0.653 | 0.69 |
| M8 | 0.6325 | 0.2160 | 0.655 | 0.62 |
| M7 | 0.6376 | 0.2194 | 0.641 | 0.59 |
| FLAT | 0.7145 | 0.2532 | 0.641 | -0.14 |

On the 676 games M5 scores 0.4544 (M1 0.4661, Elo 0.5440, flat 0.6500, market on its 281: 0.4767; M5 on those 281: 0.5042, M1 0.5015). Numbers are for M5 1.1.0 (heteroscedastic sigma, see CALIBRATION.md); 1.0.0 scored 0.4512 on the 676 and 0.5208 on the 585.
(The 585 are harder than the 676: cold-start games are mismatches against unseen opponents.)

## Paired log-loss differences (model minus benchmark; negative = model better) and verdict

| pair | mean diff | 95% CI | verdict (V1 rule) |
|---|---|---|---|
| M5 vs ELO | -0.070 | [-0.102, -0.037] | **BETTER** (survives Holm) |
| M5 vs FLAT | -0.192 | [-0.239, -0.144] | **BETTER** (survives Holm) |
| M5 vs MARKET (n=281) | +0.028 | [-0.005, +0.058] | no difference detected |
| M5 vs M1 (reference) | -0.014 | [-0.029, +0.002] | no difference detected |
| M6 vs ELO | +0.024 | [-0.016, +0.067] | no difference detected |
| M6 vs FLAT | -0.097 | [-0.142, -0.050] | BETTER (survives Holm) |
| M6 vs MARKET | +0.146 | [+0.081, +0.216] | WORSE |
| M7 vs ELO | +0.045 | [+0.003, +0.087] | WORSE on the CI, but does not survive Holm as a "better" test; read as no benefit |
| M7 vs FLAT | -0.077 | [-0.124, -0.028] | BETTER (survives Holm) |
| M7 vs MARKET | +0.173 | [+0.107, +0.237] | WORSE |
| M8 vs ELO | +0.040 | [-0.005, +0.083] | no difference detected |
| M8 vs FLAT | -0.082 | [-0.128, -0.034] | BETTER (survives Holm) |
| M8 vs MARKET | +0.175 | [+0.107, +0.245] | WORSE |
| M1 vs ELO / vs MARKET | -0.056 [-0.088,-0.027] / +0.025 [-0.009,+0.058] | | M1 beats Elo; not the market |
| ELO vs FLAT | -0.122 | [-0.164, -0.078] | the Elo baseline is real (not a straw man) |

Holm-adjusted p (family 1): M5 vs ELO 0.004, M5 vs FLAT 0.004, M6/M8/M7 vs FLAT 0.004, M7 vs ELO 0.072, M8 vs ELO 0.12, M6 vs ELO 0.20.

## Margin and total (Gaussian CRPS, points, n = 676; M1 / market values are the M1 report's ensemble CRPS)

| | margin | total |
|---|---|---|
| M5 | **7.57** | **10.07** |
| M1 | 7.75 | 10.14 |
| M8 (refit margin branch) | 8.86 | not modelled |
| ELO | 10.48 | not modelled |
| FLAT | 12.29 | 10.94 |

On the 281 line games: margin CRPS M5 7.29, M1 7.36, market 7.03; total M5 9.61, M1 10.10, market 9.70. M5 total bias -0.9 points (M1 +4.5: the November
scoring-level drift is why the registered M5 level window matters; DEV picked the all-games window, so M5's lower bias is not from the recency window).

## What this does and does not show
* **M5 beats a simple team-rating baseline and flat** (rule met). It is **not shown better than the market** and the difference from M1 is within noise. The Elo baseline has
  no conference structure while M5 and M1 do, so "beats Elo" partly means "conference structure helps early in the season".
* **M6, M7, M8 add nothing over Elo** on 585 games and lose clearly to the market. They are sample-starved reproductions, not evidence about the NBA-published methods.
* M7 raw (0.620) beats its Platt-calibrated output (0.638) and M8's raw logit (0.617) beats its Platt + floored headline (0.633): Platt fitted on 100-300 OOF
  rows **hurts**. The calibrators were specified before EVAL, so the headline was left as specified; ticket TK-CAL-1 fixes the rule for v1.1 (identity until n_oof >= 400), not tuned on EVAL.
* Sampling: 13 days, games within a day are correlated, bootstrap resamples games independently; CIs are if anything slightly narrow.
