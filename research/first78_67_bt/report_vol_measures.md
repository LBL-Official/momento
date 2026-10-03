# Game-level volatility measures: terciles (cut on RESEARCH), net_obs cents/contract

n=695 (RESEARCH 378, OOS 317); baseline research 0.84c, OOS 1.07c. All measures are game-to-date (tip-off to signal bar, bar excluded) = causal, except the HINDSIGHT row, which uses the whole game and cannot be traded.

| measure | IC_res | IC_oos | T1_res | T1_oos | T2_res | T2_oos | T3_res | T3_oos |
|---|---|---|---|---|---|---|---|---|
| P1_mad | 0.045 | -0.07 | -1.24 | 2.47 | 1.57 | -0.15 | 2.2 | 0.3 |
| P2_sd | 0.007 | -0.124 | 0.4 | 2.57 | -0.63 | 1.83 | 2.76 | -1.41 |
| P3_range | 0.037 | -0.111 | -1.77 | 1.45 | 2.14 | 2.7 | 2.46 | -1.05 |
| P4_range_sqrt | 0.054 | -0.069 | -1.6 | 2.16 | 0.44 | 3.21 | 3.69 | -1.36 |
| P5_level_sd | 0.041 | -0.097 | -1.14 | 1.98 | 0.63 | 0.75 | 3.04 | 0.69 |
| P6_mid_mad | 0.037 | -0.069 | -0.28 | 2.63 | 0.85 | 0.08 | 1.95 | -0.26 |
| P7_bigmove | -0.001 | -0.026 | 1.16 | 1.02 | -0.01 | 0.48 | 1.37 | 2.17 |
| P9_max5 | -0.012 | -0.104 | -0.42 | 2.35 | 3.01 | 0.77 | -0.09 | -0.04 |
| P8_mad_incl_pre | 0.011 | -0.033 | -0.32 | -1.34 | 2.59 | 1.81 | 0.25 | 1.6 |
| G1_lead_changes | -0.07 | -0.118 | 2.56 | 3.3 | 0.66 | 0.9 | -1.23 | -3.17 |
| G2_lc_per_min | -0.057 | -0.088 | 2.94 | 2.52 | 1.54 | 2.97 | -1.95 | -3.37 |
| G3_diff_sd | 0.059 | -0.058 | -1.4 | 2.71 | 2.12 | -2.73 | 1.81 | 3.18 |
| G4_pace | 0.025 | 0.012 | 1.73 | 2.98 | -1.02 | -2.3 | 1.81 | 0.67 |
| H_fullgame_mad_HINDSIGHT | -0.677 | -0.712 | 16.75 | 16.23 | 0.54 | -3.75 | -14.77 | -16.4 |

## Every measure x rule: gain vs baseline (cents/contract), fit on RESEARCH, scored on OOS (rule kept n>=40 in research)

| measure | rule | res_gain | oos_gain | res_n | oos_n |
|---|---|---|---|---|---|
| P9_max5 | midOnly(T2) | 2.17 | -0.29 | 129 | 91 |
| G2_lc_per_min | lowOnly(T1) | 2.1 | 1.45 | 126 | 129 |
| P8_mad_incl_pre | midOnly(T2) | 1.75 | 0.75 | 126 | 89 |
| G1_lead_changes | lowOnly(T1) | 1.72 | 2.23 | 155 | 165 |
| P3_range | skipBottom(T2+T3) | 1.45 | -0.17 | 243 | 218 |
| G2_lc_per_min | skipTop(T1+T2) | 1.4 | 1.65 | 252 | 231 |
| P3_range | midOnly(T2) | 1.3 | 1.63 | 124 | 113 |
| G3_diff_sd | midOnly(T2) | 1.27 | -3.8 | 126 | 104 |
| P4_range_sqrt | skipBottom(T2+T3) | 1.22 | -0.5 | 252 | 218 |
| G3_diff_sd | skipBottom(T2+T3) | 1.12 | -0.98 | 252 | 199 |
| P1_mad | skipBottom(T2+T3) | 1.04 | -1.01 | 252 | 184 |
| P5_level_sd | skipBottom(T2+T3) | 0.99 | -0.35 | 252 | 229 |
| G1_lead_changes | skipTop(T1+T2) | 0.96 | 1.53 | 258 | 233 |
| G4_pace | lowOnly(T1) | 0.89 | 1.91 | 126 | 156 |
| P9_max5 | skipBottom(T2+T3) | 0.76 | -0.74 | 236 | 201 |
| P1_mad | midOnly(T2) | 0.72 | -1.22 | 126 | 100 |
| G2_lc_per_min | midOnly(T2) | 0.69 | 1.9 | 126 | 102 |
| P8_mad_incl_pre | skipBottom(T2+T3) | 0.58 | 0.61 | 252 | 253 |
| P6_mid_mad | skipBottom(T2+T3) | 0.56 | -1.15 | 252 | 183 |
| P9_max5 | skipTop(T1+T2) | 0.37 | 0.59 | 271 | 207 |
| P7_bigmove | lowOnly(T1) | 0.32 | -0.04 | 126 | 112 |
| P8_mad_incl_pre | skipTop(T1+T2) | 0.3 | -0.57 | 252 | 153 |
| P2_sd | skipBottom(T2+T3) | 0.22 | -0.71 | 252 | 215 |
| P6_mid_mad | midOnly(T2) | 0.01 | -0.99 | 126 | 96 |
| P7_bigmove | skipBottom(T2+T3) | -0.16 | 0.02 | 252 | 205 |
| G1_lead_changes | midOnly(T2) | -0.18 | -0.17 | 103 | 68 |
| P5_level_sd | midOnly(T2) | -0.22 | -0.32 | 126 | 109 |
| P7_bigmove | skipTop(T1+T2) | -0.27 | -0.34 | 252 | 243 |
| P4_range_sqrt | midOnly(T2) | -0.4 | 2.15 | 126 | 92 |
| G4_pace | skipBottom(T2+T3) | -0.44 | -1.85 | 252 | 161 |
| P2_sd | lowOnly(T1) | -0.44 | 1.5 | 126 | 102 |
| G3_diff_sd | skipTop(T1+T2) | -0.48 | -0.9 | 252 | 222 |
| G4_pace | skipTop(T1+T2) | -0.49 | 0.14 | 252 | 235 |
| P6_mid_mad | skipTop(T1+T2) | -0.55 | 0.5 | 252 | 230 |
| P1_mad | skipTop(T1+T2) | -0.68 | 0.28 | 252 | 233 |
| P3_range | skipTop(T1+T2) | -0.74 | 1.05 | 259 | 212 |
| P7_bigmove | midOnly(T2) | -0.85 | -0.59 | 126 | 131 |
| P2_sd | skipTop(T1+T2) | -0.96 | 1.11 | 252 | 219 |
| G2_lc_per_min | skipBottom(T2+T3) | -1.05 | -1.0 | 252 | 188 |
| P5_level_sd | skipTop(T1+T2) | -1.1 | 0.23 | 252 | 197 |
| P6_mid_mad | lowOnly(T1) | -1.12 | 1.57 | 126 | 134 |
| P8_mad_incl_pre | lowOnly(T1) | -1.16 | -2.41 | 126 | 64 |
| G1_lead_changes | skipBottom(T2+T3) | -1.2 | -2.42 | 223 | 152 |
| P9_max5 | lowOnly(T1) | -1.26 | 1.28 | 142 | 116 |
| P4_range_sqrt | skipTop(T1+T2) | -1.43 | 1.6 | 252 | 191 |
| P2_sd | midOnly(T2) | -1.47 | 0.76 | 126 | 117 |
| G4_pace | midOnly(T2) | -1.86 | -3.37 | 126 | 79 |
| P5_level_sd | lowOnly(T1) | -1.98 | 0.91 | 126 | 88 |
| P1_mad | lowOnly(T1) | -2.08 | 1.4 | 126 | 133 |
| G3_diff_sd | lowOnly(T1) | -2.24 | 1.65 | 126 | 118 |
| P4_range_sqrt | lowOnly(T1) | -2.45 | 1.09 | 126 | 99 |
| P3_range | lowOnly(T1) | -2.62 | 0.38 | 135 | 99 |

**Selected on research only:** P9_max5 / midOnly(T2): research gain +2.17c (n=129), OOS gain -0.29c (n=91).

Permutation test of the *whole* pipeline (2000 shuffles of outcomes; picks best of 13 measures x 4 rules each time):
- research best gain: observed +2.17c vs shuffled mean +2.58c (95th pct +3.84c); selection-adjusted p = 0.705
- OOS gain of the selected rule: observed -0.29c vs shuffled mean +0.02c (95th pct +2.47c); p = 0.596
- of 24 measure-rules with positive research gain, 10 have positive OOS gain; shuffled expectation ~50%

## Detail for selected measure P9_max5 (research tercile cuts 14 / 18)

| seg | tercile | sample | n | win | net_asm | net_obs |
|---|---|---|---|---|---|---|
| ALL | T1 | RESEARCH | 142 | 43.0 | 2.66 | -0.42 |
| ALL | T1 | OOS | 116 | 49.1 | 4.72 | 2.35 |
| ALL | T2 | RESEARCH | 129 | 51.9 | 5.65 | 3.01 |
| ALL | T2 | OOS | 91 | 47.3 | 4.09 | 0.77 |
| ALL | T3 | RESEARCH | 107 | 45.8 | 3.6 | -0.09 |
| ALL | T3 | OOS | 110 | 45.5 | 3.49 | -0.04 |
| NBA | T1 | RESEARCH | 118 | 42.4 | 2.46 | -0.64 |
| NBA | T1 | OOS | 83 | 48.2 | 4.4 | 2.01 |
| NBA | T2 | RESEARCH | 94 | 50.0 | 5.01 | 2.36 |
| NBA | T2 | OOS | 52 | 46.2 | 3.72 | 0.23 |
| NBA | T3 | RESEARCH | 73 | 45.2 | 3.41 | -0.14 |
| NBA | T3 | OOS | 55 | 41.8 | 2.27 | -0.83 |
| NCAAB | T1 | RESEARCH | 24 | 45.8 | 3.62 | 0.66 |
| NCAAB | T1 | OOS | 33 | 51.5 | 5.51 | 3.19 |
| NCAAB | T2 | RESEARCH | 35 | 57.1 | 7.39 | 4.74 |
| NCAAB | T2 | OOS | 39 | 48.7 | 4.58 | 1.5 |
| NCAAB | T3 | RESEARCH | 34 | 47.1 | 4.02 | 0.0 |
| NCAAB | T3 | OOS | 55 | 49.1 | 4.7 | 0.75 |