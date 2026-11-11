## T1. Exact-arbitrage scan

games scanned 137 · 10 s snapshots with an LP 142,121 · hit snapshots 372 (0.262%) in 69 games · windows 132

cheapest $1 lock (taker, fees in), quantiles [0.001, 0.01, 0.1, 0.5, 0.9, 0.99]: [0.9934, 1.0027, 1.0103, 1.0121, 1.016, 1.0282]

hit classes: SAME_VARIABLE_A 117, CROSS_HMT 51, CROSS_AHMT 45, SAME_VARIABLE_H 40, SAME_VARIABLE_M 38, CROSS_AMT 36, SAME_VARIABLE_T 25, SAME_VARIABLE_M_WINNER_SPREAD 10, CROSS_HT 7, CROSS_AHM 3

| windows | locked > 0 (exact fee) | > 0 with fee rounded up per leg, 1 unit | > 0 at displayed size, rounded fee | total $ at displayed size | median legs | ≤ 4 legs | median visible s | Q4 last 2 min or OT |
|---|---|---|---|---|---|---|---|---|
| 132 | 132 | 19 | 24 | $22.46 | 2.0 | 113 | 10.0 | 50 |

| acquisition route (1 unit per window, settled at the real result) | windows | complete baskets | total net | mean net | worst | losing windows |
|---|---|---|---|---|---|---|
| IOC at detected price, 0.5 s | 132 | 19 | $5.10 | $0.04 | −$1.13 | 64 |
| IOC at detected price, 2 s | 132 | 11 | −$3.64 | −$0.03 | −$2.29 | 68 |
| scarcest leg first (0.5 s), rest only if it fills (1.0 s) | 132 | 18 | −$0.47 | −$0.00 | −$1.13 | 35 |
| all legs passive 60 s, CONS | 132 | 4 | −$5.44 | −$0.04 | −$3.74 | 37 |
| all legs passive 60 s, BASE | 132 | 4 | −$5.67 | −$0.04 | −$3.74 | 43 |

| ladder | at-the-money obs | spread c | L(all others) − bid c | L(other variables only) − bid c | width of cross-variable bounds c | share L(all) > bid |
|---|---|---|---|---|---|---|
| T | 3978 | 1.0 | -7.7 | -39.5 | 80.6 | 0.5% |
| M | 3981 | 1.0 | -7.7 | -43.8 | 89.3 | 0.4% |
| H | 3985 | 5.0 | -10.7 | -41.0 | 87.3 | 3.9% |
| A | 3979 | 5.0 | -10.7 | -41.0 | 87.5 | 3.8% |

## T2. Distribution disagreement (in play, 15 s)

observations 74,149 in 137 games. |H+A−T| mean 1.89 pt, significant 42%; |H−A−M| mean 1.85 pt, significant 42%.
team residual |d|≥1 and z≥2: home 5.4%, away 4.9% of the time; ≥1.5: 1.9%.
persistence of |d_H|≥1: 15s still ≥1 62% (same sign 94%), 60s still ≥1 45% (same sign 87%), 300s still ≥1 30% (same sign 76%)
variance (σH²+σA²)/((σT²+σM²)/2): median 1.14; significantly > 1 69%, < 1 1%; by share of game left {'0.75-1.00': 1.1826196032790484, '0.50-0.75': 1.149554297615502, '0.25-0.50': 1.0966332072698977, '0.04-0.25': 1.2181540464630791}
correlation ρ(H,A): implied by A and B 0.1621, joint C 0.1953, live model D 0.2321 (medians)
skew γ median (share significant +/−): T 0.147 (55%/5%); M 0.0049 (19%/17%); H 0.1451 (30%/6%); A 0.1323 (28%/8%)

| ladder : region | n | mid − C (c, signed on survival) | abs(mid − C) c | half-spread c | C outside bid/ask | abs(D − mid) c | abs(A0 − mid) c | abs(B0 − mid) c |
|---|---|---|---|---|---|---|---|---|
| A:body_high | 48,313 | 1.23 | 2.212 | 3.842 | 29% | 5.155 | 2.3 | 1.48 |
| A:body_low | 47,480 | -1.192 | 2.204 | 3.779 | 32% | 5.803 | 2.443 | 1.5 |
| A:centre | 57,870 | -0.28 | 1.983 | 3.676 | 30% | 6.169 | 2.125 | 1.458 |
| A:lower_tail | 59,117 | -3.088 | 3.42 | 4.103 | 36% | 4.384 | 3.434 | 2.284 |
| A:upper_tail | 73,946 | 4.253 | 4.386 | 4.599 | 51% | 4.882 | 4.406 | 2.728 |
| H:body_high | 48,360 | 1.335 | 2.323 | 3.923 | 31% | 5.193 | 2.403 | 1.483 |
| H:body_low | 47,508 | -1.144 | 2.182 | 3.813 | 31% | 5.26 | 2.411 | 1.533 |
| H:centre | 57,737 | -0.231 | 1.988 | 3.749 | 29% | 5.915 | 2.13 | 1.42 |
| H:lower_tail | 55,674 | -3.039 | 3.397 | 4.17 | 34% | 4.165 | 3.45 | 2.199 |
| H:upper_tail | 79,004 | 4.456 | 4.577 | 4.72 | 52% | 5.025 | 4.613 | 2.823 |
| M:body_high | 80,632 | -0.35 | 1.18 | 1.046 | 56% | 5.035 | 1.134 | 2.831 |
| M:body_low | 77,208 | 0.242 | 1.177 | 1.034 | 55% | 4.858 | 1.141 | 2.696 |
| M:centre | 109,752 | -0.024 | 1.336 | 0.996 | 62% | 5.537 | 1.302 | 2.358 |
| M:lower_tail | 74,871 | -0.172 | 0.891 | 1.0 | 43% | 2.759 | 0.891 | 2.314 |
| M:upper_tail | 75,614 | 0.212 | 0.929 | 1.002 | 45% | 2.941 | 0.928 | 2.378 |
| T:body_high | 73,872 | -0.318 | 0.805 | 0.986 | 37% | 4.766 | 0.735 | 2.786 |
| T:body_low | 72,787 | 0.448 | 0.875 | 0.995 | 40% | 6.881 | 0.784 | 2.828 |
| T:centre | 89,196 | -0.319 | 0.926 | 0.958 | 44% | 6.427 | 0.868 | 2.065 |
| T:lower_tail | 63,146 | 0.331 | 0.871 | 1.018 | 40% | 5.256 | 0.818 | 2.944 |
| T:upper_tail | 89,943 | 1.064 | 1.326 | 1.034 | 48% | 3.05 | 1.329 | 2.493 |

| Brier, contracts 15–85c | games | market mid | joint C | model D | D − mid (se) | C − mid (se) |
|---|---|---|---|---|---|---|
| train:A | 60 | 0.20072 | 0.19859 | 0.20241 | 0.00193 (0.00427) | -0.00201 (0.00074) |
| train:H | 60 | 0.1948 | 0.19484 | 0.197 | 0.00313 (0.00387) | 6e-05 (0.00069) |
| train:M | 60 | 0.2082 | 0.20874 | 0.2132 | 0.00486 (0.00317) | 0.0005 (0.00034) |
| train:T | 60 | 0.21714 | 0.21696 | 0.21686 | 0.00087 (0.00515) | -0.00021 (0.00021) |
| validation:A | 42 | 0.18802 | 0.18272 | 0.18889 | 0.00158 (0.00495) | -0.00469 (0.00151) |
| validation:H | 42 | 0.1899 | 0.1816 | 0.18687 | -0.00123 (0.0041) | -0.00673 (0.00241) |
| validation:M | 42 | 0.21318 | 0.21311 | 0.21402 | 0.00055 (0.00447) | -9e-05 (0.00055) |
| validation:T | 42 | 0.19832 | 0.19856 | 0.2079 | 0.00941 (0.00503) | 0.00024 (0.00029) |
| test:A | 35 | 0.20346 | 0.20308 | 0.20899 | 0.00518 (0.00472) | -0.00036 (0.00089) |
| test:H | 35 | 0.19781 | 0.19664 | 0.19213 | -0.00542 (0.00437) | -0.00085 (0.00114) |
| test:M | 35 | 0.20351 | 0.2043 | 0.20167 | -0.00367 (0.00502) | 0.00064 (0.0005) |
| test:T | 35 | 0.20114 | 0.20077 | 0.20755 | 0.00608 (0.00486) | -0.00031 (0.00034) |

## T3. Frictionless (mid to mid) view of the intended baskets, threshold 1.0 pt

| builder | episodes | model edge $ | cost $ | cost to cross $ | converged | median s | ΔV to convergence $ (95% CI) | ΔV>0 | primary / hedges $ | settle P&L $ (CI) | settle sd $ | abs Δhome / Δaway | unhedged Δ | shock variance vs primary |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| SINGLE | 1215 | 0.60 | 5.30 | 0.23 | 100% | 75 | 0.454 (0.406, 0.502) | 74% | 0.454 / 0.000 | 0.342 (0.04, 0.61) | 4.43 | 0.209 / 0.215 | 0.424 | 1.00 |
| SINGLE:control | 1547 | 0.25 | 6.39 | 0.23 | 100% | 120 | 0.050 (0.025, 0.076) | 53% | 0.050 / 0.000 | 0.145 (-0.08, 0.36) | 4.23 | 0.184 / 0.195 | 0.379 | 1.00 |
| NAIVE | 1052 | 0.64 | 10.53 | 0.36 | 100% | 75 | 0.455 (0.413, 0.491) | 90% | 0.435 / 0.020 | 0.296 (0.03, 0.54) | 3.61 | 0.075 / 0.077 | 0.409 | 0.84 |
| NAIVE:control | 1360 | 0.25 | 11.47 | 0.31 | 100% | 120 | 0.057 (0.041, 0.074) | 60% | 0.051 / 0.006 | 0.102 (-0.12, 0.34) | 3.57 | 0.060 / 0.062 | 0.368 | 0.87 |
| SENSBAL | 1051 | 0.66 | 11.68 | 0.38 | 100% | 75 | 0.451 (0.417, 0.487) | 90% | 0.434 / 0.016 | 0.378 (0.11, 0.65) | 3.76 | 0.012 / 0.012 | 0.409 | 0.88 |
| SENSBAL:control | 1360 | 0.25 | 11.89 | 0.32 | 100% | 120 | 0.057 (0.040, 0.073) | 61% | 0.051 / 0.006 | 0.114 (-0.12, 0.36) | 3.61 | 0.012 / 0.011 | 0.368 | 0.90 |
| JDOPT | 1714 | 1.82 | 27.35 | 1.06 | 99% | 60 | 1.065 (1.003, 1.135) | 93% | 1.046 / 0.018 | 0.904 (0.46, 1.35) | 7.85 | 0.040 / 0.038 | 0.355 | 0.93 |
| JDOPT:control | 1690 | 1.28 | 27.26 | 0.85 | 100% | 120 | 0.506 (0.471, 0.539) | 80% | 0.488 / 0.018 | 0.605 (0.07, 1.19) | 7.98 | 0.038 / 0.039 | 0.275 | 0.95 |

## T4. Leaderboard, net $ per initiated basket, threshold 1.0 pt, all development games


**CONS**

| strategy (builder · entry · completion · exit) | initiated | traded | complete | primary fill | net/initiated (95% CI) | total $ |
|---|---|---|---|---|---|---|
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE | 1799 | 21 | 0% | 1% | 0.008 (-0.009, 0.026) | 14.78 |
| SENSBAL · SEQ_P · NONE · SETTLE | 1799 | 21 | 0% | 1% | 0.008 (-0.016, 0.031) | 13.72 |
| SINGLE · SIMUL · NONE · SETTLE | 1799 | 29 | 2% | 2% | 0.007 (-0.020, 0.034) | 12.10 |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 29 | 2% | 2% | 0.006 (-0.015, 0.027) | 11.70 |
| SINGLE · SIMUL · NONE · PASSIVE_TAKER | 1799 | 29 | 2% | 2% | 0.004 (-0.006, 0.013) | 6.27 |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 38 | 2% | 2% | 0.002 (-0.022, 0.027) | 3.60 |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 38 | 2% | 2% | 0.001 (-0.009, 0.011) | 1.47 |
| SENSBAL · SEQ_P · NONE · PASSIVE_TAKER | 1799 | 21 | 0% | 1% | 0.001 (-0.006, 0.009) | 1.46 |
| SENSBAL · SEQ_P · TAKER_HEDGE · SETTLE | 1799 | 21 | 0% | 1% | -0.005 (-0.022, 0.012) | -8.36 |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE | 1799 | 1215 | 57% | 59% | -0.005 (-0.164, 0.145) | -8.77 |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 21 | 0% | 1% | -0.005 (-0.013, 0.002) | -9.33 |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 21 | 0% | 1% | -0.009 (-0.027, 0.010) | -16.01 |
| SENSBAL · SIMUL · NONE · SETTLE | 1799 | 556 | 0% | 1% | -0.017 (-0.107, 0.070) | -31.35 |
| NAIVE · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 559 | 0% | 1% | -0.080 (-0.126, -0.035) | -144.06 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 556 | 0% | 1% | -0.080 (-0.133, -0.028) | -144.17 |
| SENSBAL · SEQ_H · NONE · PASSIVE_SETTLE | 1799 | 504 | 0% | 0% | -0.085 (-0.133, -0.033) | -152.11 |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE | 1799 | 1051 | 8% | 51% | -0.087 (-0.213, 0.047) | -156.40 |
| JDOPT · DYN · NONE · SETTLE | 1799 | 723 | 0% | 10% | -0.092 (-0.387, 0.217) | -165.69 |
| NAIVE · SIMUL · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 559 | 0% | 1% | -0.092 (-0.108, -0.077) | -166.15 |
| SENSBAL · SIMUL · TAKER_HEDGE · SETTLE | 1799 | 556 | 0% | 1% | -0.094 (-0.124, -0.065) | -169.74 |
| SENSBAL · SEQ_H · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 504 | 0% | 0% | -0.102 (-0.123, -0.082) | -183.90 |
| SENSBAL · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 608 | 0% | 2% | -0.103 (-0.161, -0.046) | -185.81 |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 556 | 0% | 1% | -0.107 (-0.139, -0.079) | -192.50 |
| SENSBAL · SIMUL · NONE · PASSIVE_TAKER | 1799 | 556 | 0% | 1% | -0.111 (-0.141, -0.081) | -199.36 |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 556 | 0% | 1% | -0.114 (-0.133, -0.097) | -204.93 |
| SENSBAL · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 608 | 0% | 2% | -0.124 (-0.156, -0.094) | -224.03 |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 608 | 0% | 2% | -0.128 (-0.148, -0.107) | -229.73 |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 608 | 0% | 2% | -0.129 (-0.166, -0.095) | -231.26 |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE | 1799 | 305 | 17% | 17% | -0.138 (-0.221, -0.057) | -247.70 |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER | 1799 | 305 | 17% | 17% | -0.162 (-0.211, -0.119) | -292.13 |
| JDOPT · SIMUL · NONE · SETTLE | 1799 | 763 | 1% | 15% | -0.165 (-0.504, 0.179) | -297.41 |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE | 1799 | 1051 | 8% | 51% | -0.181 (-0.334, -0.026) | -326.35 |
| SINGLE · TAKER · NONE · PASSIVE_TAKER | 1799 | 1215 | 57% | 59% | -0.216 (-0.272, -0.155) | -388.68 |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE | 1799 | 1051 | 46% | 51% | -0.266 (-0.407, -0.119) | -477.76 |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 763 | 1% | 15% | -0.298 (-0.477, -0.118) | -536.00 |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE | 1799 | 1007 | 7% | 13% | -0.346 (-0.456, -0.237) | -623.04 |
| JDOPT · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 829 | 1% | 17% | -0.354 (-0.530, -0.170) | -636.56 |
| JDOPT · DYN · NONE · PASSIVE_SETTLE | 1799 | 723 | 0% | 10% | -0.358 (-0.523, -0.196) | -644.37 |
| JDOPT · SIMUL · NONE · PASSIVE_TAKER | 1799 | 763 | 1% | 15% | -0.377 (-0.459, -0.300) | -677.45 |
| JDOPT · DYN · NONE · PASSIVE_TAKER | 1799 | 723 | 0% | 10% | -0.378 (-0.451, -0.310) | -680.19 |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 1007 | 7% | 13% | -0.399 (-0.455, -0.342) | -717.26 |
| JDOPT · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 829 | 1% | 17% | -0.425 (-0.513, -0.347) | -765.04 |
| JDOPT · DYN · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 723 | 0% | 10% | -0.426 (-0.476, -0.379) | -766.66 |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 1051 | 8% | 51% | -0.496 (-0.547, -0.444) | -892.39 |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER | 1799 | 1051 | 46% | 51% | -0.556 (-0.611, -0.502) | -1000.78 |

**BASE**

| strategy (builder · entry · completion · exit) | initiated | traded | complete | primary fill | net/initiated (95% CI) | total $ |
|---|---|---|---|---|---|---|
| SENSBAL · SEQ_P · NONE · SETTLE | 1799 | 24 | 0% | 1% | 0.018 (-0.004, 0.043) | 32.40 |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE | 1799 | 24 | 0% | 1% | 0.015 (-0.004, 0.034) | 26.95 |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 33 | 2% | 2% | 0.013 (-0.006, 0.033) | 23.60 |
| SINGLE · SIMUL · NONE · SETTLE | 1799 | 33 | 2% | 2% | 0.013 (-0.016, 0.041) | 23.00 |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 43 | 2% | 2% | 0.007 (-0.018, 0.032) | 13.14 |
| SINGLE · SIMUL · NONE · PASSIVE_TAKER | 1799 | 33 | 2% | 2% | 0.006 (-0.002, 0.016) | 10.93 |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE | 1799 | 1215 | 57% | 59% | 0.002 (-0.138, 0.148) | 4.20 |
| SENSBAL · SEQ_P · NONE · PASSIVE_TAKER | 1799 | 24 | 0% | 1% | 0.002 (-0.005, 0.011) | 3.94 |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 43 | 2% | 2% | 0.002 (-0.009, 0.013) | 3.39 |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 24 | 0% | 1% | -0.004 (-0.021, 0.015) | -6.28 |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 24 | 0% | 1% | -0.005 (-0.011, 0.002) | -8.61 |
| SENSBAL · SEQ_P · TAKER_HEDGE · SETTLE | 1799 | 24 | 0% | 1% | -0.005 (-0.024, 0.012) | -8.79 |
| SENSBAL · SIMUL · NONE · SETTLE | 1799 | 582 | 0% | 1% | -0.007 (-0.104, 0.081) | -12.70 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 582 | 0% | 1% | -0.061 (-0.114, -0.010) | -110.42 |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE | 1799 | 1051 | 9% | 51% | -0.063 (-0.191, 0.069) | -113.15 |
| NAIVE · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 585 | 0% | 2% | -0.064 (-0.108, -0.020) | -115.48 |
| SENSBAL · SEQ_H · NONE · PASSIVE_SETTLE | 1799 | 530 | 0% | 0% | -0.074 (-0.121, -0.022) | -133.58 |
| SENSBAL · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 641 | 0% | 2% | -0.082 (-0.137, -0.026) | -147.19 |
| NAIVE · SIMUL · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 585 | 0% | 2% | -0.091 (-0.107, -0.077) | -164.36 |
| SENSBAL · SIMUL · TAKER_HEDGE · SETTLE | 1799 | 582 | 0% | 1% | -0.096 (-0.126, -0.067) | -171.93 |
| SENSBAL · SEQ_H · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 530 | 0% | 0% | -0.099 (-0.118, -0.080) | -177.92 |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 582 | 0% | 1% | -0.105 (-0.132, -0.080) | -189.58 |
| SENSBAL · SIMUL · NONE · PASSIVE_TAKER | 1799 | 582 | 0% | 1% | -0.106 (-0.136, -0.077) | -191.29 |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 582 | 0% | 1% | -0.113 (-0.131, -0.095) | -203.81 |
| JDOPT · DYN · NONE · SETTLE | 1799 | 796 | 0% | 11% | -0.115 (-0.434, 0.205) | -207.30 |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE | 1799 | 311 | 17% | 17% | -0.117 (-0.199, -0.034) | -210.55 |
| SENSBAL · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 641 | 0% | 2% | -0.123 (-0.155, -0.092) | -220.68 |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 641 | 0% | 2% | -0.129 (-0.163, -0.096) | -231.09 |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 641 | 0% | 2% | -0.129 (-0.149, -0.110) | -232.18 |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER | 1799 | 311 | 17% | 17% | -0.154 (-0.203, -0.110) | -276.75 |
| JDOPT · SIMUL · NONE · SETTLE | 1799 | 811 | 1% | 16% | -0.161 (-0.500, 0.191) | -289.88 |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE | 1799 | 1051 | 9% | 51% | -0.172 (-0.320, -0.021) | -310.02 |
| SENSBAL · TAKER · NONE · SETTLE | 1799 | 1051 | 46% | 51% | -0.212 (-0.392, -0.029) | -381.24 |
| SINGLE · TAKER · NONE · PASSIVE_TAKER | 1799 | 1215 | 57% | 59% | -0.213 (-0.270, -0.151) | -382.86 |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE | 1799 | 1051 | 46% | 51% | -0.238 (-0.378, -0.104) | -428.75 |
| SINGLE · TAKER · NONE · TAKER_EXIT | 1799 | 1215 | 57% | 59% | -0.258 (-0.319, -0.195) | -464.76 |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 811 | 1% | 16% | -0.270 (-0.451, -0.094) | -485.62 |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE | 1799 | 1011 | 7% | 13% | -0.323 (-0.428, -0.219) | -580.94 |
| JDOPT · DYN · NONE · PASSIVE_SETTLE | 1799 | 796 | 0% | 11% | -0.347 (-0.519, -0.172) | -623.54 |
| JDOPT · SIMUL · NONE · PASSIVE_TAKER | 1799 | 811 | 1% | 16% | -0.355 (-0.440, -0.268) | -638.04 |
| JDOPT · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 905 | 1% | 19% | -0.358 (-0.567, -0.159) | -643.38 |
| JDOPT · DYN · NONE · PASSIVE_TAKER | 1799 | 796 | 0% | 11% | -0.363 (-0.442, -0.283) | -653.62 |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 1011 | 7% | 13% | -0.385 (-0.441, -0.332) | -693.03 |
| JDOPT · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 905 | 1% | 19% | -0.420 (-0.507, -0.338) | -755.06 |
| JDOPT · DYN · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 796 | 0% | 11% | -0.426 (-0.475, -0.375) | -766.23 |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 1051 | 9% | 51% | -0.481 (-0.530, -0.431) | -865.04 |
| NAIVE · TAKER · NONE · TAKER_EXIT | 1799 | 1052 | 46% | 51% | -0.528 (-0.595, -0.462) | -949.49 |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER | 1799 | 1051 | 46% | 51% | -0.544 (-0.595, -0.491) | -978.86 |
| SENSBAL · TAKER · NONE · TAKER_EXIT | 1799 | 1051 | 46% | 51% | -0.577 (-0.648, -0.511) | -1037.76 |
| JDOPT · TAKER · NONE · SETTLE | 1799 | 1714 | 52% | 83% | -0.957 (-1.427, -0.485) | -1721.46 |
| JDOPT · TAKER · NONE · TAKER_EXIT | 1799 | 1714 | 52% | 83% | -2.347 (-2.547, -2.141) | -4221.62 |

**OPT**

| strategy (builder · entry · completion · exit) | initiated | traded | complete | primary fill | net/initiated (95% CI) | total $ |
|---|---|---|---|---|---|---|
| SENSBAL · SEQ_P · NONE · SETTLE | 1799 | 27 | 0% | 2% | 0.009 (-0.016, 0.035) | 16.12 |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 37 | 2% | 2% | 0.008 (-0.015, 0.029) | 14.71 |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE | 1799 | 27 | 0% | 2% | 0.008 (-0.011, 0.030) | 14.59 |
| SINGLE · SIMUL · NONE · SETTLE | 1799 | 37 | 2% | 2% | 0.008 (-0.024, 0.040) | 13.70 |
| SINGLE · SIMUL · NONE · PASSIVE_TAKER | 1799 | 37 | 2% | 2% | 0.007 (-0.002, 0.018) | 12.69 |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 45 | 2% | 2% | 0.004 (-0.022, 0.029) | 6.65 |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 45 | 2% | 2% | 0.002 (-0.010, 0.013) | 2.63 |
| SENSBAL · SEQ_P · NONE · PASSIVE_TAKER | 1799 | 27 | 0% | 2% | 0.001 (-0.007, 0.010) | 2.18 |
| SENSBAL · SIMUL · NONE · SETTLE | 1799 | 633 | 0% | 2% | -0.000 (-0.102, 0.094) | -0.11 |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 27 | 0% | 2% | -0.006 (-0.013, 0.001) | -10.34 |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 27 | 0% | 2% | -0.010 (-0.030, 0.011) | -17.65 |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE | 1799 | 1215 | 57% | 59% | -0.014 (-0.159, 0.130) | -25.23 |
| SENSBAL · SEQ_P · TAKER_HEDGE · SETTLE | 1799 | 27 | 0% | 2% | -0.014 (-0.035, 0.006) | -25.45 |
| SENSBAL · SEQ_H · NONE · PASSIVE_SETTLE | 1799 | 578 | 1% | 1% | -0.057 (-0.104, -0.011) | -101.85 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 633 | 0% | 2% | -0.062 (-0.110, -0.009) | -111.37 |
| NAIVE · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 636 | 0% | 2% | -0.069 (-0.115, -0.026) | -124.73 |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE | 1799 | 1051 | 10% | 51% | -0.071 (-0.204, 0.059) | -128.42 |
| SENSBAL · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 674 | 0% | 2% | -0.080 (-0.137, -0.026) | -144.54 |
| SENSBAL · SIMUL · NONE · PASSIVE_TAKER | 1799 | 633 | 0% | 2% | -0.087 (-0.114, -0.062) | -157.28 |
| NAIVE · SIMUL · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 636 | 0% | 2% | -0.093 (-0.108, -0.078) | -167.60 |
| SENSBAL · SEQ_H · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 578 | 1% | 1% | -0.104 (-0.125, -0.085) | -187.98 |
| SENSBAL · SIMUL · TAKER_HEDGE · SETTLE | 1799 | 633 | 0% | 2% | -0.105 (-0.139, -0.073) | -189.51 |
| SENSBAL · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 674 | 0% | 2% | -0.106 (-0.137, -0.078) | -190.98 |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 633 | 0% | 2% | -0.114 (-0.146, -0.084) | -205.46 |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 633 | 0% | 2% | -0.115 (-0.135, -0.098) | -207.68 |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE | 1799 | 321 | 18% | 18% | -0.121 (-0.201, -0.043) | -218.52 |
| JDOPT · SIMUL · NONE · SETTLE | 1799 | 881 | 1% | 18% | -0.129 (-0.464, 0.214) | -231.64 |
| JDOPT · DYN · NONE · SETTLE | 1799 | 907 | 1% | 13% | -0.129 (-0.451, 0.203) | -232.69 |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 674 | 0% | 2% | -0.131 (-0.151, -0.111) | -236.27 |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_SETTLE | 1799 | 674 | 0% | 2% | -0.133 (-0.165, -0.103) | -239.98 |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER | 1799 | 321 | 18% | 18% | -0.153 (-0.202, -0.108) | -274.78 |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE | 1799 | 1051 | 10% | 51% | -0.158 (-0.300, -0.006) | -283.48 |
| JDOPT · DYN · NONE · PASSIVE_SETTLE | 1799 | 907 | 1% | 13% | -0.202 (-0.383, -0.020) | -363.77 |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE | 1799 | 881 | 1% | 18% | -0.205 (-0.386, -0.023) | -368.58 |
| SINGLE · TAKER · NONE · PASSIVE_TAKER | 1799 | 1215 | 57% | 59% | -0.208 (-0.265, -0.151) | -374.83 |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE | 1799 | 1051 | 46% | 51% | -0.250 (-0.391, -0.109) | -449.18 |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE | 1799 | 1018 | 8% | 14% | -0.272 (-0.371, -0.169) | -489.63 |
| JDOPT · SIMUL_IMP · NONE · PASSIVE_SETTLE | 1799 | 958 | 1% | 20% | -0.311 (-0.526, -0.111) | -558.91 |
| JDOPT · DYN · NONE · PASSIVE_TAKER | 1799 | 907 | 1% | 13% | -0.330 (-0.411, -0.252) | -593.02 |
| JDOPT · SIMUL · NONE · PASSIVE_TAKER | 1799 | 881 | 1% | 18% | -0.334 (-0.422, -0.248) | -601.06 |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 1018 | 8% | 14% | -0.354 (-0.410, -0.300) | -636.50 |
| JDOPT · SIMUL_IMP · NONE · PASSIVE_TAKER | 1799 | 958 | 1% | 20% | -0.406 (-0.500, -0.319) | -731.07 |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 1051 | 10% | 51% | -0.439 (-0.490, -0.387) | -789.83 |
| JDOPT · DYN · TAKER_HEDGE · PASSIVE_TAKER | 1799 | 907 | 1% | 13% | -0.463 (-0.517, -0.411) | -832.36 |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER | 1799 | 1051 | 46% | 51% | -0.514 (-0.565, -0.463) | -923.92 |

## T5. Frozen on train+validation, then test

| tag | strategy @ thr | dev n | dev BASE (CI) | test n | test CONS (CI) | test BASE (CI) | test OPT (CI) |
|---|---|---|---|---|---|---|---|
| best_maker_only | SENSBAL · SIMUL · NONE · PASSIVE_SETTLE @ 2.0 | 311 | 0.032 (-0.070, 0.131) | 45 | 0.111 (0.000, 0.308) | 0.063 (-0.102, 0.298) | 0.063 (-0.095, 0.275) |
| best_mixed_maker_taker | SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE @ 2.0 | 311 | 0.151 (-0.107, 0.452) | 45 | 0.044 (-0.516, 0.649) | 0.046 (-0.527, 0.693) | 0.046 (-0.510, 0.659) |
| best_all_taker | SINGLE · TAKER · NONE · PASSIVE_SETTLE @ 2.0 | 311 | 0.063 (-0.141, 0.265) | 45 | 0.107 (-0.459, 0.875) | 0.107 (-0.465, 0.873) | 0.107 (-0.455, 0.898) |
| declared_primary | SENSBAL · SIMUL · NONE · PASSIVE_SETTLE @ 1.0 | 1457 | -0.072 (-0.130, -0.012) | 342 | -0.037 (-0.174, 0.095) | -0.017 (-0.121, 0.091) | -0.032 (-0.184, 0.104) |
| declared_primary | JDOPT · SIMUL · NONE · PASSIVE_SETTLE @ 1.0 | 1457 | -0.284 (-0.495, -0.085) | 342 | -0.254 (-0.658, 0.209) | -0.209 (-0.579, 0.155) | -0.169 (-0.573, 0.220) |
| declared_primary | SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER @ 1.0 | 1457 | -0.485 (-0.544, -0.430) | 342 | -0.480 (-0.580, -0.372) | -0.461 (-0.566, -0.356) | -0.409 (-0.501, -0.319) |

cells (strategy × threshold × mode × split) with a 95% CI lower bound above zero: 1
- SENSBAL|SEQ_P|NONE|SETTLE @ 1.0 BASE train: 0.039 (0.001, 0.082), n=873

**Forward (games never seen, frozen spec):** KXNBAGAME-26NOV10BOSPHI, KXNBAGAME-26NOV10LACPHX, KXNBAGAME-26NOV10MIAUTA, KXNBAGAME-26NOV10MILNYK, KXNBAGAME-26NOV10OKCPOR, KXNBAGAME-26NOV10ORLSAC

| strategy @ thr : mode | initiated | traded | net/initiated (CI) | total $ | complete | worst | best |
|---|---|---|---|---|---|---|---|
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@thr2.0:CONS | 9 | 1 | -0.108 (-0.417, 0.000) | -0.97 | 0% | -0.97 | 0.00 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@thr2.0:BASE | 9 | 1 | -0.098 (-0.377, 0.000) | -0.88 | 0% | -0.88 | 0.00 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@thr2.0:OPT | 9 | 1 | -0.098 (-0.439, 0.000) | -0.88 | 0% | -0.88 | 0.00 |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@thr2.0:CONS | 9 | 1 | -0.377 (-1.454, 0.000) | -3.39 | 0% | -3.39 | 0.00 |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@thr2.0:BASE | 9 | 1 | -0.347 (-1.563, 0.000) | -3.13 | 11% | -3.13 | 0.00 |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@thr2.0:OPT | 9 | 1 | -0.347 (-1.346, 0.000) | -3.13 | 11% | -3.13 | 0.00 |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@thr2.0:CONS | 9 | 4 | -0.126 (-1.074, 0.375) | -1.13 | 33% | -2.63 | 1.33 |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@thr2.0:BASE | 9 | 4 | -0.126 (-0.987, 0.375) | -1.13 | 33% | -2.63 | 1.33 |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@thr2.0:OPT | 9 | 4 | -0.126 (-0.987, 0.375) | -1.13 | 33% | -2.63 | 1.33 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@thr1.0:CONS | 57 | 20 | -0.055 (-0.318, 0.269) | -3.16 | 0% | -3.57 | 3.89 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@thr1.0:BASE | 57 | 20 | -0.077 (-0.290, 0.241) | -4.41 | 0% | -4.45 | 3.89 |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@thr1.0:OPT | 57 | 26 | -0.135 (-0.429, 0.251) | -7.69 | 0% | -4.45 | 3.89 |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@thr1.0:CONS | 57 | 26 | -0.231 (-0.874, 0.324) | -13.15 | 0% | -7.28 | 13.28 |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@thr1.0:BASE | 57 | 28 | -0.167 (-0.809, 0.377) | -9.50 | 0% | -7.28 | 13.28 |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@thr1.0:OPT | 57 | 31 | 0.078 (-0.648, 0.718) | 4.43 | 0% | -7.28 | 13.28 |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@thr1.0:CONS | 57 | 37 | -0.347 (-0.553, -0.042) | -19.75 | 9% | -4.01 | 3.43 |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@thr1.0:BASE | 57 | 37 | -0.363 (-0.552, -0.057) | -20.70 | 16% | -4.01 | 3.43 |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@thr1.0:OPT | 57 | 37 | -0.260 (-0.405, 0.018) | -14.85 | 18% | -4.01 | 3.43 |

## T6. Baselines (threshold 1.0, BASE fills, all development games)

| baseline | initiated | traded | complete | net/initiated (CI) | when complete | when partial | fees $ | worst | best |
|---|---|---|---|---|---|---|---|---|---|
| single_leg_maker | 1799 | 33 | 2% | 0.013 (-0.006, 0.033) | 0.715 | – | 0.00 | -7.40 | 6.30 |
| single_leg_taker | 1799 | 1215 | 57% | -0.258 (-0.319, -0.195) | -0.440 | -0.078 | 280.72 | -8.11 | 6.58 |
| naive_equal_weight_maker | 1799 | 585 | 0% | -0.064 (-0.108, -0.020) | 0.461 | -0.204 | 26.99 | -8.04 | 6.06 |
| sensitivity_balanced_maker | 1799 | 582 | 0% | -0.061 (-0.114, -0.010) | 0.398 | -0.195 | 32.56 | -9.25 | 6.19 |
| sensitivity_balanced_taker | 1799 | 1051 | 46% | -0.577 (-0.648, -0.511) | -1.064 | -0.705 | 639.36 | -8.63 | 6.39 |
| joint_optimised_maker | 1799 | 811 | 1% | -0.270 (-0.451, -0.094) | 0.031 | -0.608 | 112.69 | -18.96 | 21.29 |
| joint_optimised_dynamic | 1799 | 796 | 0% | -0.347 (-0.519, -0.172) | -2.056 | -0.772 | 127.37 | -21.61 | 17.90 |
| direct_to_settlement_sensbal | 1799 | 582 | 0% | -0.007 (-0.104, 0.081) | -0.207 | -0.020 | 19.38 | -12.51 | 8.89 |
| direct_to_settlement_jdopt | 1799 | 811 | 1% | -0.161 (-0.500, 0.191) | 1.126 | -0.380 | 66.42 | -23.80 | 24.99 |
| direct_to_settlement_taker_sensbal | 1799 | 1051 | 46% | -0.212 (-0.392, -0.029) | -0.415 | -0.171 | 330.71 | -12.88 | 11.24 |
| no_trade | – | – | – | 0 | – | – | 0 | – | – |

## T7. Residual-aware vs matched residual-unaware control (threshold 1.0)

| strategy : mode | signal net/initiated (CI) | control net/initiated (CI) | signal primary fill | control primary fill |
|---|---|---|---|---|
| JDOPT · DYN · NONE · PASSIVE_SETTLE:BASE | -0.347 (-0.516, -0.168) | -0.276 (-0.494, -0.052) | 11% | 12% |
| JDOPT · DYN · NONE · PASSIVE_SETTLE:CONS | -0.358 (-0.508, -0.199) | -0.247 (-0.454, -0.041) | 10% | 11% |
| JDOPT · DYN · NONE · PASSIVE_SETTLE:OPT | -0.202 (-0.383, -0.016) | -0.211 (-0.455, 0.042) | 13% | 15% |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE:BASE | -0.270 (-0.454, -0.086) | -0.445 (-0.634, -0.254) | 16% | 22% |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE:CONS | -0.298 (-0.476, -0.117) | -0.447 (-0.652, -0.254) | 15% | 21% |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE:OPT | -0.205 (-0.395, -0.022) | -0.369 (-0.559, -0.178) | 18% | 24% |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE:BASE | 0.015 (-0.004, 0.035) | -0.009 (-0.028, 0.007) | 1% | 1% |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE:CONS | 0.008 (-0.008, 0.028) | -0.011 (-0.028, 0.005) | 1% | 1% |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE:OPT | 0.008 (-0.011, 0.029) | 0.000 (-0.019, 0.019) | 2% | 1% |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER:BASE | -0.005 (-0.012, 0.002) | -0.017 (-0.032, -0.005) | 1% | 1% |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER:CONS | -0.005 (-0.012, 0.001) | -0.019 (-0.032, -0.007) | 1% | 1% |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER:OPT | -0.006 (-0.013, 0.001) | -0.017 (-0.032, -0.005) | 2% | 1% |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE:BASE | -0.323 (-0.428, -0.214) | -0.358 (-0.471, -0.246) | 13% | 15% |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE:CONS | -0.346 (-0.453, -0.235) | -0.384 (-0.500, -0.266) | 13% | 14% |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE:OPT | -0.272 (-0.372, -0.171) | -0.360 (-0.491, -0.244) | 14% | 15% |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER:BASE | -0.385 (-0.442, -0.335) | -0.465 (-0.519, -0.409) | 13% | 15% |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER:CONS | -0.399 (-0.460, -0.341) | -0.479 (-0.535, -0.426) | 13% | 14% |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER:OPT | -0.354 (-0.410, -0.302) | -0.439 (-0.493, -0.385) | 14% | 15% |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER:BASE | -0.129 (-0.150, -0.109) | -0.214 (-0.246, -0.185) | 2% | 4% |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER:CONS | -0.128 (-0.149, -0.108) | -0.210 (-0.241, -0.182) | 2% | 4% |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER:OPT | -0.131 (-0.152, -0.111) | -0.216 (-0.249, -0.187) | 2% | 4% |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE:BASE | -0.061 (-0.109, -0.011) | -0.112 (-0.184, -0.038) | 1% | 3% |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE:CONS | -0.080 (-0.134, -0.027) | -0.113 (-0.189, -0.039) | 1% | 3% |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE:OPT | -0.062 (-0.114, -0.011) | -0.102 (-0.171, -0.035) | 2% | 3% |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER:BASE | -0.113 (-0.132, -0.096) | -0.202 (-0.230, -0.175) | 1% | 3% |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER:CONS | -0.114 (-0.133, -0.096) | -0.200 (-0.230, -0.173) | 1% | 3% |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER:OPT | -0.115 (-0.134, -0.098) | -0.206 (-0.236, -0.177) | 2% | 3% |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE:BASE | -0.063 (-0.198, 0.072) | -0.179 (-0.340, -0.020) | 51% | 70% |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE:CONS | -0.087 (-0.226, 0.048) | -0.214 (-0.383, -0.049) | 51% | 70% |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE:OPT | -0.071 (-0.212, 0.064) | -0.208 (-0.378, -0.050) | 51% | 70% |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER:BASE | -0.481 (-0.531, -0.433) | -0.828 (-0.910, -0.751) | 51% | 70% |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER:CONS | -0.496 (-0.547, -0.442) | -0.848 (-0.929, -0.770) | 51% | 70% |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER:OPT | -0.439 (-0.489, -0.386) | -0.776 (-0.850, -0.701) | 51% | 70% |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE:BASE | -0.172 (-0.327, -0.028) | -0.249 (-0.423, -0.080) | 51% | 70% |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE:CONS | -0.181 (-0.327, -0.032) | -0.254 (-0.420, -0.093) | 51% | 70% |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE:OPT | -0.158 (-0.315, -0.002) | -0.229 (-0.400, -0.064) | 51% | 70% |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE:BASE | -0.238 (-0.386, -0.099) | -0.499 (-0.689, -0.319) | 51% | 70% |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE:CONS | -0.266 (-0.405, -0.120) | -0.524 (-0.716, -0.334) | 51% | 70% |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE:OPT | -0.250 (-0.389, -0.117) | -0.500 (-0.687, -0.317) | 51% | 70% |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER:BASE | -0.544 (-0.596, -0.488) | -0.885 (-0.959, -0.806) | 51% | 70% |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER:CONS | -0.556 (-0.612, -0.503) | -0.898 (-0.977, -0.822) | 51% | 70% |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER:OPT | -0.514 (-0.562, -0.461) | -0.840 (-0.913, -0.762) | 51% | 70% |
| SENSBAL · TAKER · NONE · TAKER_EXIT:BASE | -0.577 (-0.648, -0.510) | -0.863 (-0.941, -0.785) | 51% | 70% |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE:BASE | -0.117 (-0.198, -0.040) | -0.139 (-0.219, -0.062) | 17% | 18% |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE:CONS | -0.138 (-0.225, -0.054) | -0.143 (-0.224, -0.069) | 17% | 18% |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE:OPT | -0.121 (-0.200, -0.043) | -0.150 (-0.234, -0.071) | 18% | 19% |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER:BASE | -0.154 (-0.204, -0.110) | -0.177 (-0.220, -0.135) | 17% | 18% |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER:CONS | -0.162 (-0.212, -0.117) | -0.177 (-0.220, -0.137) | 17% | 18% |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER:OPT | -0.153 (-0.197, -0.108) | -0.176 (-0.220, -0.137) | 18% | 19% |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER:BASE | 0.002 (-0.009, 0.013) | -0.041 (-0.067, -0.018) | 2% | 5% |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER:CONS | 0.001 (-0.010, 0.010) | -0.040 (-0.066, -0.017) | 2% | 4% |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER:OPT | 0.001 (-0.010, 0.013) | -0.037 (-0.063, -0.014) | 2% | 5% |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE:BASE | 0.013 (-0.008, 0.035) | -0.026 (-0.059, 0.006) | 2% | 3% |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE:CONS | 0.007 (-0.015, 0.027) | -0.024 (-0.058, 0.008) | 2% | 3% |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE:OPT | 0.008 (-0.014, 0.031) | -0.026 (-0.060, 0.007) | 2% | 4% |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE:BASE | 0.002 (-0.149, 0.147) | -0.185 (-0.371, -0.006) | 59% | 80% |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE:CONS | -0.005 (-0.151, 0.152) | -0.190 (-0.379, 0.001) | 59% | 80% |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE:OPT | -0.014 (-0.161, 0.131) | -0.190 (-0.374, -0.014) | 59% | 80% |
| SINGLE · TAKER · NONE · PASSIVE_TAKER:BASE | -0.213 (-0.271, -0.159) | -0.537 (-0.591, -0.485) | 59% | 80% |
| SINGLE · TAKER · NONE · PASSIVE_TAKER:CONS | -0.216 (-0.276, -0.157) | -0.538 (-0.590, -0.489) | 59% | 80% |
| SINGLE · TAKER · NONE · PASSIVE_TAKER:OPT | -0.208 (-0.266, -0.148) | -0.530 (-0.585, -0.477) | 59% | 80% |

## T8. Fills and adverse selection of passive entry fills

| basket : episodes : scenario | episodes | primary fill | hedge fill | any fill | maker fills | mark-out 30 s c | mark-out 120 s c | 120 s negative |
|---|---|---|---|---|---|---|---|---|
| SINGLE join:signal:CONS | 1799 | 2% | – | 2% | 29 | 0.67 | 2.60 | 31% |
| SINGLE join:signal:BASE | 1799 | 2% | – | 2% | 35 | 1.27 | 3.34 | 31% |
| SINGLE join:signal:OPT | 1799 | 2% | – | 2% | 40 | 1.04 | 3.38 | 32% |
| SINGLE join:control:CONS | 1799 | 3% | – | 3% | 56 | -3.16 | -2.84 | 62% |
| SINGLE join:control:BASE | 1799 | 3% | – | 3% | 62 | -2.82 | -2.94 | 63% |
| SINGLE join:control:OPT | 1799 | 4% | – | 4% | 74 | -2.22 | -3.03 | 65% |
| SINGLE improve:signal:CONS | 1799 | 2% | – | 2% | 38 | 0.49 | 2.53 | 34% |
| SINGLE improve:signal:BASE | 1799 | 2% | – | 2% | 46 | 0.95 | 2.63 | 30% |
| SINGLE improve:signal:OPT | 1799 | 2% | – | 3% | 49 | 0.91 | 2.33 | 33% |
| SINGLE improve:control:CONS | 1799 | 4% | – | 4% | 74 | -2.60 | -2.72 | 62% |
| SINGLE improve:control:BASE | 1799 | 5% | – | 5% | 95 | -2.11 | -2.66 | 60% |
| SINGLE improve:control:OPT | 1799 | 5% | – | 5% | 99 | -1.94 | -2.90 | 62% |
| SENSBAL join:signal:CONS | 1799 | 1% | 34% | 31% | 737 | -1.48 | -1.55 | 58% |
| SENSBAL join:signal:BASE | 1799 | 1% | 36% | 32% | 806 | -1.24 | -1.31 | 57% |
| SENSBAL join:signal:OPT | 1799 | 2% | 39% | 35% | 931 | -0.82 | -0.69 | 55% |
| SENSBAL join:control:CONS | 1799 | 3% | 44% | 49% | 1248 | -1.65 | -1.65 | 58% |
| SENSBAL join:control:BASE | 1799 | 3% | 46% | 51% | 1311 | -1.45 | -1.54 | 57% |
| SENSBAL join:control:OPT | 1799 | 3% | 50% | 54% | 1501 | -1.05 | -1.17 | 56% |
| SENSBAL improve:signal:CONS | 1799 | 2% | 37% | 34% | 816 | -1.48 | -1.37 | 58% |
| SENSBAL improve:signal:BASE | 1799 | 2% | 40% | 36% | 895 | -1.19 | -1.16 | 56% |
| SENSBAL improve:signal:OPT | 1799 | 2% | 42% | 37% | 967 | -0.98 | -0.86 | 55% |
| SENSBAL improve:control:CONS | 1799 | 4% | 46% | 50% | 1307 | -1.56 | -1.64 | 58% |
| SENSBAL improve:control:BASE | 1799 | 4% | 48% | 52% | 1409 | -1.34 | -1.45 | 57% |
| SENSBAL improve:control:OPT | 1799 | 4% | 52% | 56% | 1573 | -1.10 | -1.22 | 55% |
| JDOPT join:signal:CONS | 1799 | 15% | 22% | 42% | 1101 | -1.50 | -1.36 | 58% |
| JDOPT join:signal:BASE | 1799 | 16% | 23% | 45% | 1259 | -0.96 | -0.74 | 55% |
| JDOPT join:signal:OPT | 1799 | 18% | 26% | 49% | 1551 | -0.61 | -0.48 | 53% |
| JDOPT join:control:CONS | 1799 | 21% | 29% | 53% | 1502 | -2.23 | -2.35 | 61% |
| JDOPT join:control:BASE | 1799 | 22% | 30% | 55% | 1609 | -1.99 | -2.11 | 60% |
| JDOPT join:control:OPT | 1799 | 24% | 31% | 60% | 1946 | -1.39 | -1.44 | 56% |

## T9. Thresholds 1.5 and 2.0 (core strategies, all development games)

| strategy @ thr : mode | initiated | complete | net/initiated (CI) |
|---|---|---|---|
| JDOPT · DYN · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 1% | -0.311 (-0.585, -0.032) |
| JDOPT · DYN · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 1% | -0.331 (-0.591, -0.070) |
| JDOPT · DYN · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 2% | -0.242 (-0.508, 0.034) |
| JDOPT · DYN · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 1% | -0.349 (-0.759, 0.052) |
| JDOPT · DYN · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 1% | -0.400 (-0.813, -0.005) |
| JDOPT · DYN · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 1% | -0.369 (-0.826, 0.102) |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 1% | -0.446 (-0.675, -0.214) |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 1% | -0.484 (-0.720, -0.242) |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 1% | -0.446 (-0.677, -0.208) |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 0% | -0.409 (-0.853, 0.032) |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 0% | -0.529 (-1.034, -0.052) |
| JDOPT · SIMUL · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 1% | -0.323 (-0.771, 0.128) |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 0% | 0.012 (-0.013, 0.041) |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 0% | 0.012 (-0.015, 0.044) |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 0% | 0.012 (-0.015, 0.044) |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 0% | 0.019 (0.000, 0.060) |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 0% | 0.019 (0.000, 0.059) |
| SENSBAL · SEQ_P · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 0% | 0.018 (-0.002, 0.058) |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER@1.5:BASE | 757 | 0% | 0.005 (-0.012, 0.029) |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER@1.5:CONS | 757 | 0% | 0.005 (-0.012, 0.028) |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER@1.5:OPT | 757 | 0% | 0.005 (-0.011, 0.028) |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER@2.0:BASE | 356 | 0% | 0.016 (0.000, 0.051) |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER@2.0:CONS | 356 | 0% | 0.016 (0.000, 0.054) |
| SENSBAL · SEQ_P · TAKER_HEDGE · PASSIVE_TAKER@2.0:OPT | 356 | 0% | 0.015 (-0.002, 0.050) |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 6% | -0.106 (-0.298, 0.093) |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 6% | -0.114 (-0.320, 0.082) |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 7% | -0.099 (-0.294, 0.102) |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 4% | 0.051 (-0.180, 0.351) |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 4% | 0.056 (-0.170, 0.351) |
| SENSBAL · SIMUL_HOLD · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 4% | 0.008 (-0.237, 0.299) |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER@1.5:BASE | 757 | 6% | -0.246 (-0.350, -0.115) |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER@1.5:CONS | 757 | 6% | -0.254 (-0.368, -0.129) |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER@1.5:OPT | 757 | 7% | -0.219 (-0.328, -0.081) |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER@2.0:BASE | 356 | 4% | -0.059 (-0.249, 0.207) |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER@2.0:CONS | 356 | 4% | -0.059 (-0.240, 0.204) |
| SENSBAL · SIMUL_HOLD · TAKER_HEDGE · PASSIVE_TAKER@2.0:OPT | 356 | 4% | -0.044 (-0.238, 0.218) |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER@1.5:BASE | 757 | 0% | -0.099 (-0.127, -0.072) |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER@1.5:CONS | 757 | 0% | -0.097 (-0.127, -0.068) |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER@1.5:OPT | 757 | 0% | -0.100 (-0.131, -0.072) |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER@2.0:BASE | 356 | 0% | -0.061 (-0.109, -0.023) |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER@2.0:CONS | 356 | 0% | -0.063 (-0.112, -0.024) |
| SENSBAL · SIMUL_IMP · TAKER_HEDGE · PASSIVE_TAKER@2.0:OPT | 356 | 0% | -0.061 (-0.112, -0.022) |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 0% | -0.046 (-0.120, 0.031) |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 0% | -0.042 (-0.116, 0.030) |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 0% | -0.068 (-0.147, 0.007) |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 0% | 0.036 (-0.055, 0.133) |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 0% | 0.031 (-0.060, 0.123) |
| SENSBAL · SIMUL · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 0% | 0.052 (-0.042, 0.152) |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER@1.5:BASE | 757 | 0% | -0.087 (-0.114, -0.062) |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER@1.5:CONS | 757 | 0% | -0.085 (-0.113, -0.060) |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER@1.5:OPT | 757 | 0% | -0.088 (-0.115, -0.064) |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER@2.0:BASE | 356 | 0% | -0.043 (-0.085, -0.012) |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER@2.0:CONS | 356 | 0% | -0.042 (-0.082, -0.011) |
| SENSBAL · SIMUL · TAKER_HEDGE · PASSIVE_TAKER@2.0:OPT | 356 | 0% | -0.045 (-0.085, -0.013) |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 5% | -0.033 (-0.183, 0.118) |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 5% | -0.025 (-0.177, 0.129) |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 6% | -0.060 (-0.206, 0.093) |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 4% | 0.091 (-0.074, 0.257) |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 3% | 0.096 (-0.069, 0.253) |
| SENSBAL · TAKER_P · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 4% | 0.098 (-0.071, 0.258) |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@1.5:BASE | 757 | 5% | -0.262 (-0.334, -0.182) |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@1.5:CONS | 757 | 5% | -0.267 (-0.344, -0.185) |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@1.5:OPT | 757 | 6% | -0.240 (-0.311, -0.166) |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@2.0:BASE | 356 | 4% | -0.171 (-0.258, -0.096) |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@2.0:CONS | 356 | 3% | -0.173 (-0.259, -0.098) |
| SENSBAL · TAKER_P · TAKER_HEDGE · PASSIVE_TAKER@2.0:OPT | 356 | 4% | -0.162 (-0.243, -0.088) |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@1.5:BASE | 757 | 5% | -0.038 (-0.215, 0.143) |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@1.5:CONS | 757 | 5% | -0.048 (-0.226, 0.137) |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@1.5:OPT | 757 | 6% | -0.029 (-0.207, 0.156) |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@2.0:BASE | 356 | 4% | 0.138 (-0.093, 0.421) |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@2.0:CONS | 356 | 3% | 0.135 (-0.102, 0.401) |
| SENSBAL · TAKER_P · TAKER_HEDGE · SETTLE@2.0:OPT | 356 | 4% | 0.140 (-0.097, 0.412) |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 30% | -0.157 (-0.338, 0.013) |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 30% | -0.156 (-0.329, 0.020) |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 30% | -0.182 (-0.359, -0.002) |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 21% | -0.061 (-0.237, 0.099) |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 21% | -0.051 (-0.255, 0.123) |
| SENSBAL · TAKER · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 21% | -0.061 (-0.227, 0.109) |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER@1.5:BASE | 757 | 30% | -0.309 (-0.398, -0.226) |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER@1.5:CONS | 757 | 30% | -0.312 (-0.399, -0.221) |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER@1.5:OPT | 757 | 30% | -0.292 (-0.382, -0.213) |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER@2.0:BASE | 356 | 21% | -0.204 (-0.306, -0.112) |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER@2.0:CONS | 356 | 21% | -0.203 (-0.312, -0.106) |
| SENSBAL · TAKER · NONE · PASSIVE_TAKER@2.0:OPT | 356 | 21% | -0.197 (-0.297, -0.111) |
| SENSBAL · TAKER · NONE · TAKER_EXIT@1.5:BASE | 757 | 30% | -0.390 (-0.476, -0.310) |
| SENSBAL · TAKER · NONE · TAKER_EXIT@2.0:BASE | 356 | 21% | -0.214 (-0.315, -0.123) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 13% | -0.101 (-0.206, 0.001) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 13% | -0.104 (-0.210, 0.006) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 13% | -0.090 (-0.201, 0.010) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 10% | -0.022 (-0.115, 0.081) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 10% | -0.022 (-0.121, 0.084) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 10% | -0.013 (-0.110, 0.093) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER@1.5:BASE | 757 | 13% | -0.114 (-0.164, -0.073) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER@1.5:CONS | 757 | 13% | -0.118 (-0.163, -0.075) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER@1.5:OPT | 757 | 13% | -0.107 (-0.154, -0.063) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER@2.0:BASE | 356 | 10% | -0.050 (-0.101, 0.002) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER@2.0:CONS | 356 | 10% | -0.050 (-0.100, 0.005) |
| SINGLE · SIMUL_HOLD · NONE · PASSIVE_TAKER@2.0:OPT | 356 | 10% | -0.042 (-0.095, 0.021) |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER@1.5:BASE | 757 | 2% | -0.012 (-0.029, 0.001) |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER@1.5:CONS | 757 | 2% | -0.012 (-0.030, 0.001) |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER@1.5:OPT | 757 | 2% | -0.012 (-0.029, 0.002) |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER@2.0:BASE | 356 | 2% | -0.015 (-0.037, 0.003) |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER@2.0:CONS | 356 | 1% | -0.016 (-0.038, 0.001) |
| SINGLE · SIMUL_IMP · NONE · PASSIVE_TAKER@2.0:OPT | 356 | 2% | -0.015 (-0.036, 0.003) |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 1% | 0.000 (-0.036, 0.037) |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 1% | 0.000 (-0.034, 0.035) |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 1% | 0.000 (-0.034, 0.037) |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 1% | 0.005 (-0.029, 0.051) |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 1% | 0.005 (-0.029, 0.054) |
| SINGLE · SIMUL · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 1% | 0.005 (-0.027, 0.051) |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@1.5:BASE | 757 | 38% | 0.007 (-0.175, 0.182) |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@1.5:CONS | 757 | 38% | 0.012 (-0.156, 0.191) |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@1.5:OPT | 757 | 38% | 0.002 (-0.177, 0.181) |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@2.0:BASE | 356 | 28% | 0.068 (-0.124, 0.258) |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@2.0:CONS | 356 | 28% | 0.079 (-0.112, 0.278) |
| SINGLE · TAKER · NONE · PASSIVE_SETTLE@2.0:OPT | 356 | 28% | 0.060 (-0.129, 0.265) |
| SINGLE · TAKER · NONE · PASSIVE_TAKER@1.5:BASE | 757 | 38% | -0.086 (-0.159, -0.006) |
| SINGLE · TAKER · NONE · PASSIVE_TAKER@1.5:CONS | 757 | 38% | -0.083 (-0.159, -0.008) |
| SINGLE · TAKER · NONE · PASSIVE_TAKER@1.5:OPT | 757 | 38% | -0.090 (-0.168, -0.014) |
| SINGLE · TAKER · NONE · PASSIVE_TAKER@2.0:BASE | 356 | 28% | -0.049 (-0.126, 0.028) |
| SINGLE · TAKER · NONE · PASSIVE_TAKER@2.0:CONS | 356 | 28% | -0.041 (-0.118, 0.035) |
| SINGLE · TAKER · NONE · PASSIVE_TAKER@2.0:OPT | 356 | 28% | -0.057 (-0.135, 0.017) |
