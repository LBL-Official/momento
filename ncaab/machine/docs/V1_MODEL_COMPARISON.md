# V1 model comparison — finished 2026-27 games (ncaab-model-comparison/1.0)

Population: **1645 finished games**, 30 ET dates (2026-11-01 … 2026-11-30), 274 neutral, home win rate 0.765.
One forecast per (game, model) at cutoff = tip − 12 h, point-in-time fit (train_through < min(game ET date, cutoff ET date)). `ok` forecasts are scored; ineligible / cold-start / error counted, never imputed. CIs: day-clustered bootstrap. Verdict needs ≥ 30 paired games.
Meta: {"generated": "2026-12-03", "n_sims": 2000, "cutoff": "tip-12h", "store": "ncaab/machine/v1/db copy (games through 2026-11-30)", "code": "tools/backfill_models.py + tools/kalshi_hist_quotes.py"}

## 1. Per model (each on its own scored games)

| model | version | scored / attempted | cold start | Brier | log loss | acc | BSS vs 50% | margin MAE | total MAE | p≥.97 or ≤.03 (n, wrong rate) |
|---|---|---|---|---|---|---|---|---|---|---|
| M1 | ncaab-machine-mcs1/1.1.0 | 1635 / 1645 | 10 | 0.1591 [0.1324, 0.1892] | 0.4649 | 0.741 | 0.364 | 13.86 | 15.16 | 305 (18.7%), wrong 1 = 0.003 |
| M2 | m2-ncaab-0.2.0 | 498 / 1645 | 832 | 0.2010 [0.1912, 0.2128] | 0.5876 | 0.671 | 0.196 | 10.79 | 14.42 | 0 (0.0%), wrong 0 = — |
| M3 | m3-ncaab-0.1.0-reduced | 184 / 1645 | 1196 | 0.2031 [0.1801, 0.2261] | 0.5926 | 0.685 | 0.188 | 11.04 | 15.92 | 1 (0.5%), wrong 0 = 0.000 |
| M4 | m4-ncaab-0.3.0 | 646 / 1645 | 832 | 0.1915 [0.1747, 0.2078] | 0.5580 | 0.675 | 0.234 | 11.06 | 14.97 | 17 (2.6%), wrong 1 = 0.059 |
| M5 | ncaab-m5-eb-avail-1.1.0 | 1461 / 1645 | 0 | 0.1419 [0.1282, 0.1564] | 0.4223 | 0.775 | 0.432 | 11.82 | 14.40 | 336 (23.0%), wrong 4 = 0.012 |
| M6 | ncaab-m6-stack-avail-1.0.0 | 592 / 1645 | 0 | 0.2172 [0.1932, 0.2395] | 0.6363 | 0.652 | 0.131 | n/m | n/m | 7 (1.2%), wrong 2 = 0.286 **OVERCONFIDENT** |
| M7 | ncaab-m7-rf-avail-1.0.0 | 807 / 1645 | 0 | 0.2182 [0.2018, 0.2410] | 0.6356 | 0.654 | 0.127 | n/m | n/m | 3 (0.4%), wrong 1 = 0.333 **OVERCONFIDENT** |
| M8 | ncaab-m8-refit-1.0.0 | 807 / 1645 | 0 | 0.2234 [0.2037, 0.2475] | 0.6745 | 0.649 | 0.106 | 13.52 | n/m | 29 (3.6%), wrong 9 = 0.310 **OVERCONFIDENT** |

Status counts / top reasons:

- **M1** {'error': 10, 'ok': 1635} {'ReleaseError: no completed 2026-27 games before 2026-11-01 i': 9, 'ReleaseError: no completed 2026-27 games before 2026-10-31 i': 1}
- **M2** {'unavailable': 832, 'not_eligible': 315, 'ok': 498} {'COLD_START: a team has < 3 earlier 2026-27 games (no forecas': 832, 'M2-NCAAB needs >= 300 cold-start-filtered training games bef': 315}
- **M3** {'unavailable': 1196, 'not_eligible': 265, 'ok': 184} {'COLD_START: a team has < 5 earlier 2026-27 games (the last-5': 1196, 'M3-NCAAB needs >= 250 training games with both teams at >= 5': 265}
- **M4** {'unavailable': 832, 'not_eligible': 167, 'ok': 646} {'COLD_START: a team has < 3 earlier 2026-27 games (no team ve': 832, 'M4-NCAAB needs >= 150 completed games with play-by-play and ': 167}
- **M5** {'not_eligible': 184, 'ok': 1461} {'only 2 training games before 2026-11-02 (< 150)': 182, 'only 0 training games before 2026-11-01 (< 150)': 2}
- **M6** {'unavailable': 832, 'not_eligible': 221, 'ok': 592} {'cold start: 0 prior 2026-27 games < 3': 336, 'cold start: 1 prior 2026-27 games < 3': 251, 'cold start: 2 prior 2026-27 games < 3': 245, '165 training rows < stack minimum 200': 56}
- **M7** {'unavailable': 832, 'not_eligible': 2, 'error': 4, 'ok': 807} {'cold start: 0 prior 2026-27 games < 3': 336, 'cold start: 1 prior 2026-27 games < 3': 251, 'cold start: 2 prior 2026-27 games < 3': 245, 'ValueError: 1 is not in list': 4}
- **M8** {'unavailable': 832, 'not_eligible': 6, 'ok': 807} {'cold start: 0 prior 2026-27 games < 3': 336, 'cold start: 1 prior 2026-27 games < 3': 251, 'cold start: 2 prior 2026-27 games < 3': 245, 'This solver needs samples of at least 2 classes in the data,': 4}

## 2. Common set — 1461 games where ['M1', 'M5'] all forecast

| model | Brier | log loss | acc | margin MAE |
|---|---|---|---|---|
| M1 | 0.1436 | 0.4276 | 0.777 | 12.08 |
| M5 | 0.1419 | 0.4223 | 0.775 | 11.82 |

Head-to-head (paired Brier, a − b, negative = a better):

- M1_vs_M5: n=1461, diff 0.0017 [-0.0065, 0.0078] → not distinguishable from noise

## 2b. Mature common set — 498 games ['2026-11-20', '2026-11-30'] where ['M1', 'M2', 'M4', 'M5', 'M6', 'M7', 'M8'] all forecast

| model | Brier | log loss | acc | margin MAE | p≥.97/≤.03 n (wrong) |
|---|---|---|---|---|---|
| M1 | 0.1939 | 0.5592 | 0.665 | 10.37 | 24 (0) |
| M2 | 0.2010 | 0.5876 | 0.671 | 10.79 | 0 (0) |
| M4 | 0.1979 | 0.5739 | 0.663 | 10.95 | 15 (1) |
| M5 | 0.1880 | 0.5452 | 0.685 | 10.15 | 28 (0) |
| M6 | 0.2197 | 0.6399 | 0.641 | n/m | 3 (2) |
| M7 | 0.2227 | 0.6360 | 0.627 | n/m | 0 (0) |
| M8 | 0.2225 | 0.6373 | 0.631 | 12.36 | 0 (0) |

Head-to-head vs the first model (paired Brier, negative = first listed better):

- M1_vs_M2: n=498, diff -0.0071 [-0.0203, 0.0040] → not distinguishable from noise
- M1_vs_M4: n=498, diff -0.0039 [-0.0186, 0.0085] → not distinguishable from noise
- M1_vs_M5: n=498, diff 0.0059 [-0.0052, 0.0156] → not distinguishable from noise
- M1_vs_M6: n=498, diff -0.0257 [-0.0390, -0.0144] → better
- M1_vs_M7: n=498, diff -0.0287 [-0.0461, -0.0125] → better
- M1_vs_M8: n=498, diff -0.0286 [-0.0465, -0.0108] → better
- M2_vs_M4: n=498, diff 0.0031 [-0.0055, 0.0118] → not distinguishable from noise
- M2_vs_M5: n=498, diff 0.0130 [0.0024, 0.0251] → worse
- M2_vs_M6: n=498, diff -0.0187 [-0.0286, -0.0080] → better
- M2_vs_M7: n=498, diff -0.0217 [-0.0285, -0.0141] → better
- M2_vs_M8: n=498, diff -0.0215 [-0.0302, -0.0132] → better
- M4_vs_M5: n=498, diff 0.0099 [-0.0041, 0.0243] → not distinguishable from noise
- M4_vs_M6: n=498, diff -0.0218 [-0.0341, -0.0115] → better
- M4_vs_M7: n=498, diff -0.0248 [-0.0381, -0.0130] → better
- M4_vs_M8: n=498, diff -0.0247 [-0.0408, -0.0113] → better
- M5_vs_M6: n=498, diff -0.0317 [-0.0447, -0.0204] → better
- M5_vs_M7: n=498, diff -0.0347 [-0.0503, -0.0179] → better
- M5_vs_M8: n=498, diff -0.0345 [-0.0498, -0.0200] → better
- M6_vs_M7: n=498, diff -0.0030 [-0.0186, 0.0122] → not distinguishable from noise
- M6_vs_M8: n=498, diff -0.0029 [-0.0180, 0.0112] → not distinguishable from noise
- M7_vs_M8: n=498, diff 0.0001 [-0.0085, 0.0075] → not distinguishable from noise

Mature set ∩ Kalshi quote at forecast: 116 games; Kalshi Brier 0.1573.

| model | Brier | diff vs Kalshi [CI] | verdict |
|---|---|---|---|
| M1 | 0.1625 | 0.0052 [-0.0049, 0.0112] | not distinguishable from noise |
| M2 | 0.1859 | 0.0286 [0.0159, 0.0464] | worse |
| M4 | 0.1705 | 0.0132 [0.0094, 0.0179] | worse |
| M5 | 0.1624 | 0.0052 [-0.0004, 0.0119] | not distinguishable from noise |
| M6 | 0.1846 | 0.0273 [0.0244, 0.0346] | worse |
| M7 | 0.2202 | 0.0629 [0.0470, 0.0836] | worse |
| M8 | 0.2148 | 0.0575 [0.0406, 0.0779] | worse |

## 3. Versus Kalshi

728 of 1645 finished games have a mapped event. Quote age at forecast: {'median': 0.0, 'p90': 59.0}.

### Kalshi at_forecast — 711 games with a quote

Kalshi alone: Brier 0.1299, log loss 0.3883, acc 0.792

| model | n paired | model Brier | Kalshi Brier | diff [95% CI] | verdict |
|---|---|---|---|---|---|
| M1 | 705 | 0.1800 | 0.1285 | 0.0516 [0.0161, 0.0974] | worse |
| M2 | 116 | 0.1859 | 0.1573 | 0.0286 [0.0159, 0.0464] | worse |
| M3 | 114 | 0.1900 | 0.1576 | 0.0325 [0.0273, 0.0421] | worse |
| M4 | 116 | 0.1705 | 0.1573 | 0.0132 [0.0094, 0.0179] | worse |
| M5 | 590 | 0.1619 | 0.1339 | 0.0279 [0.0120, 0.0464] | worse |
| M6 | 116 | 0.1846 | 0.1573 | 0.0273 [0.0244, 0.0346] | worse |
| M7 | 215 | 0.2344 | 0.1573 | 0.0771 [0.0403, 0.1721] | worse |
| M8 | 215 | 0.2578 | 0.1573 | 0.1006 [0.0501, 0.1958] | worse |

### Kalshi closing — 698 games with a quote

Kalshi alone: Brier 0.1319, log loss 0.3976, acc 0.785

| model | n paired | model Brier | Kalshi Brier | diff [95% CI] | verdict |
|---|---|---|---|---|---|
| M1 | 691 | 0.1795 | 0.1308 | 0.0487 [0.0173, 0.0881] | worse |
| M2 | 116 | 0.1859 | 0.1549 | 0.0310 [0.0230, 0.0432] | worse |
| M3 | 114 | 0.1900 | 0.1555 | 0.0346 [0.0300, 0.0399] | worse |
| M4 | 116 | 0.1705 | 0.1549 | 0.0156 [0.0063, 0.0225] | worse |
| M5 | 584 | 0.1636 | 0.1340 | 0.0296 [0.0138, 0.0484] | worse |
| M6 | 116 | 0.1846 | 0.1549 | 0.0297 [0.0219, 0.0365] | worse |
| M7 | 215 | 0.2342 | 0.1566 | 0.0776 [0.0414, 0.1701] | worse |
| M8 | 215 | 0.2575 | 0.1566 | 0.1008 [0.0520, 0.1937] | worse |

## 4. Per-date coverage (games / forecasts per model)

| date | games | M1 | M2 | M3 | M4 | M5 | M6 | M7 | M8 |
|---|---|---|---|---|---|---|---|---|---|
| 2026-11-01 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2026-11-02 | 182 | 174 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 2026-11-03 | 29 | 29 | 0 | 0 | 0 | 29 | 0 | 0 | 0 |
| 2026-11-04 | 26 | 26 | 0 | 0 | 0 | 26 | 0 | 0 | 0 |
| 2026-11-05 | 65 | 65 | 0 | 0 | 0 | 65 | 0 | 0 | 0 |
| 2026-11-06 | 72 | 72 | 0 | 0 | 0 | 72 | 0 | 0 | 0 |
| 2026-11-07 | 61 | 61 | 0 | 0 | 0 | 61 | 0 | 0 | 0 |
| 2026-11-08 | 36 | 36 | 0 | 0 | 0 | 36 | 0 | 0 | 0 |
| 2026-11-09 | 50 | 50 | 0 | 0 | 0 | 50 | 0 | 0 | 0 |
| 2026-11-10 | 69 | 69 | 0 | 0 | 0 | 69 | 0 | 0 | 0 |
| 2026-11-11 | 67 | 67 | 0 | 0 | 0 | 67 | 0 | 0 | 0 |
| 2026-11-12 | 29 | 29 | 0 | 0 | 0 | 29 | 0 | 14 | 14 |
| 2026-11-13 | 61 | 61 | 0 | 0 | 0 | 61 | 0 | 41 | 41 |
| 2026-11-14 | 68 | 68 | 0 | 0 | 0 | 68 | 0 | 50 | 50 |
| 2026-11-15 | 43 | 43 | 0 | 0 | 0 | 43 | 0 | 33 | 33 |
| 2026-11-16 | 33 | 33 | 0 | 0 | 0 | 33 | 0 | 21 | 21 |
| 2026-11-17 | 68 | 68 | 0 | 0 | 54 | 68 | 0 | 56 | 56 |
| 2026-11-18 | 71 | 71 | 0 | 0 | 62 | 71 | 62 | 62 | 62 |
| 2026-11-19 | 36 | 36 | 0 | 0 | 29 | 36 | 29 | 29 | 29 |
| 2026-11-20 | 59 | 59 | 48 | 0 | 51 | 59 | 51 | 51 | 51 |
| 2026-11-21 | 57 | 57 | 52 | 0 | 52 | 57 | 52 | 52 | 52 |
| 2026-11-22 | 42 | 42 | 38 | 0 | 38 | 42 | 38 | 38 | 38 |
| 2026-11-23 | 46 | 46 | 34 | 0 | 34 | 46 | 34 | 34 | 34 |
| 2026-11-24 | 85 | 85 | 76 | 0 | 76 | 85 | 76 | 76 | 76 |
| 2026-11-25 | 69 | 69 | 59 | 0 | 59 | 69 | 59 | 59 | 59 |
| 2026-11-26 | 23 | 23 | 23 | 18 | 23 | 23 | 23 | 23 | 23 |
| 2026-11-27 | 55 | 55 | 49 | 49 | 49 | 55 | 49 | 49 | 49 |
| 2026-11-28 | 76 | 76 | 64 | 62 | 64 | 76 | 64 | 64 | 64 |
| 2026-11-29 | 50 | 50 | 45 | 45 | 45 | 50 | 45 | 45 | 45 |
| 2026-11-30 | 15 | 15 | 10 | 10 | 10 | 15 | 10 | 10 | 10 |
