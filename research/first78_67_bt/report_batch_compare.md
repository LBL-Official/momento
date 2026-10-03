# B9-B12 vs full sample: batches of 10 trades (gross EV c/trade; 78c entry, 67c stop, no fees)

A batch = 10 consecutive trades in signal-time order, no overlap, remainder dropped. A batch of k wins has EV 3.3k - 11 (k=4 is the break-even step: 4 wins = +2.2c).

## Summary of batch EVs

| set | trades | batches | mean | sd | min | p10 | p25 | median | p75 | p90 | max | pos_pct | ge_5_5 | le_m1_1 | skew |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| B9-B12 | 319 | 31 | 5.61 | 5.22 | -7.7 | -1.1 | 2.2 | 5.5 | 8.8 | 12.1 | 15.4 | 83.9 | 67.7 | 16.1 | -0.52 |
| Full sample | 695 | 69 | 4.54 | 4.7 | -4.4 | -1.1 | 2.2 | 5.5 | 8.8 | 8.8 | 18.7 | 79.7 | 52.2 | 20.3 | 0.55 |
| Other buckets | 376 | 37 | 3.72 | 4.83 | -7.7 | -1.1 | 2.2 | 2.2 | 5.5 | 8.8 | 15.4 | 75.7 | 43.2 | 24.3 | 0.19 |

## Distribution of wins per batch of 10 (count of batches; % in brackets)

| wins | EV c | B9-B12 | Full sample | Other buckets | Binomial(10, p=B9-12 win rate) | Binomial(10, p=full win rate) |
|---|---|---|---|---|---|---|
| 0 | -11.0 | 0 (0%) | 0 (0%) | 0 (0%) | 0% | 0% |
| 1 | -7.7 | 1 (3%) | 0 (0%) | 1 (3%) | 1% | 2% |
| 2 | -4.4 | 1 (3%) | 2 (3%) | 1 (3%) | 4% | 6% |
| 3 | -1.1 | 3 (10%) | 12 (17%) | 7 (19%) | 12% | 15% |
| 4 | +2.2 | 5 (16%) | 19 (28%) | 12 (32%) | 20% | 23% |
| 5 | +5.5 | 8 (26%) | 17 (25%) | 7 (19%) | 25% | 24% |
| 6 | +8.8 | 8 (26%) | 13 (19%) | 6 (16%) | 21% | 18% |
| 7 | +12.1 | 4 (13%) | 3 (4%) | 2 (5%) | 12% | 9% |
| 8 | +15.4 | 1 (3%) | 2 (3%) | 1 (3%) | 4% | 3% |
| 9 | +18.7 | 0 (0%) | 1 (1%) | 0 (0%) | 1% | 1% |
| 10 | +22.0 | 0 (0%) | 0 (0%) | 0 (0%) | 0% | 0% |

## Histogram of batch EV (each # = one batch)

B9-B12 (31 batches)
   0 wins (-11.0c) | 
   1 wins ( -7.7c) | # 1
   2 wins ( -4.4c) | # 1
   3 wins ( -1.1c) | ### 3
   4 wins ( +2.2c) | ##### 5
   5 wins ( +5.5c) | ######## 8
   6 wins ( +8.8c) | ######## 8
   7 wins (+12.1c) | #### 4
   8 wins (+15.4c) | # 1
   9 wins (+18.7c) | 
  10 wins (+22.0c) | 

Full sample (69 batches)
   0 wins (-11.0c) | 
   1 wins ( -7.7c) | 
   2 wins ( -4.4c) | ## 2
   3 wins ( -1.1c) | ############ 12
   4 wins ( +2.2c) | ################### 19
   5 wins ( +5.5c) | ################# 17
   6 wins ( +8.8c) | ############# 13
   7 wins (+12.1c) | ### 3
   8 wins (+15.4c) | ## 2
   9 wins (+18.7c) | # 1
  10 wins (+22.0c) | 

Other buckets (37 batches)
   0 wins (-11.0c) | 
   1 wins ( -7.7c) | # 1
   2 wins ( -4.4c) | # 1
   3 wins ( -1.1c) | ####### 7
   4 wins ( +2.2c) | ############ 12
   5 wins ( +5.5c) | ####### 7
   6 wins ( +8.8c) | ###### 6
   7 wins (+12.1c) | ## 2
   8 wins (+15.4c) | # 1
   9 wins (+18.7c) | 
  10 wins (+22.0c) | 

## Tests on batch means (batches are the unit; B9-B12 batches overlap in time and trades with the full sample batches)

| comparison | diff of batch means c | 90% bootstrap CI | permutation p (two-sided) | KS D | P(random B9-12 batch > random other batch) |
|---|---|---|---|---|---|
| B9-B12 vs Full sample | +1.06 | [-0.77, +2.81] | 0.305 | 0.16 | 0.59 |
| B9-B12 vs Other buckets | +1.89 | [-0.13, +3.86] | 0.119 | 0.24 | 0.62 |

## Trade-level (unit = trade)

- B9-B12 vs Full sample: diff +1.03c, 90% bootstrap CI [-0.83, +2.88], permutation p 0.382
- B9-B12 vs Other buckets: diff +1.89c, 90% bootstrap CI [-0.18, +3.94], permutation p 0.147
- trade outcome mix: B9-B12 win 50.2% (n=319), full 47.1% (n=695), other 44.4% (n=376); SD per trade 16.5 / 16.5 / 16.4c

## Cumulative gross EV (c) by trade count, each set in its own time order

| trades | B9-B12 | Full sample | Other buckets |
|---|---|---|---|
| 50 | 341 | 341 | 176 |
| 100 | 583 | 517 | 319 |
| 150 | 891 | 792 | 462 |
| 200 | 1100 | 902 | 638 |
| 250 | 1375 | 1045 | 847 |
| 300 | 1683 | 1254 | 990 |
| 350 | - | 1529 | 1397 |
| 400 | - | 1738 | - |
| 500 | - | 2156 | - |
| 600 | - | 2673 | - |
| 695 | - | 3146 | - |
- B9-B12: max drawdown 99c (9.0R), end +1771c, per-trade +5.55c
- Full sample: max drawdown 110c (10.0R), end +3146c, per-trade +4.53c
- Other buckets: max drawdown 110c (10.0R), end +1375c, per-trade +3.66c