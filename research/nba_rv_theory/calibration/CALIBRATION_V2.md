# NBA RV Theory sigma calibration V2 (chronological)

Hash `498b5486aa9a7cfe`. Splits: {"DEV": {"season": ["2024-25"], "rows": 275485, "games": 1315}, "VAL": {"season": ["2025-26"], "rows": 74300, "games": 766}, "HOLDOUT": {"season": ["2025-26"], "rows": 56842, "games": 586}}

## Headline (VAL / HOLDOUT): sd ratio empirical/predicted and 90%/99% coverage

| split | model | n | games | sd ratio | cov90 | cov99 | mean z |
|---|---|---|---|---|---|---|---|
| VAL | V1_margin | 73534 | 766 | 1.257 | 0.811 | 0.961 | 0.089 |
| VAL | V2_margin | 73534 | 766 | 0.988 | 0.908 | 0.989 | 0.07 |
| VAL | V1_total | 73534 | 766 | 1.213 | 0.892 | 0.977 | 0.194 |
| VAL | V2_total | 73534 | 766 | 1.057 | 0.907 | 0.981 | 0.176 |
| HOLDOUT | V1_margin | 56256 | 586 | 1.292 | 0.799 | 0.953 | 0.076 |
| HOLDOUT | V2_margin | 56256 | 586 | 1.018 | 0.896 | 0.988 | 0.061 |
| HOLDOUT | V1_total | 56256 | 586 | 1.114 | 0.892 | 0.979 | 0.075 |
| HOLDOUT | V2_total | 56256 | 586 | 1.008 | 0.908 | 0.983 | 0.071 |

## V2 functional form (fit on DEV only): sigma_M = 16.01 * f^0.467; sigma_T = 18.55 * f^0.350 (V1: 13*f^0.5, 20*f^0.5)

### DEV margin: V1 (sqrt) vs V2 by time bin

| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |
|---|---|---|---|---|---|---|---|---|---|
| Q1 | 69722 | 1315 | 15.082 | 12.103 | 1.246 | 14.977 | 1.007 | 0.896 | 0.28 |
| Q2 | 70248 | 1315 | 12.923 | 10.216 | 1.265 | 12.784 | 1.011 | 0.894 | 0.14 |
| Q3 | 68623 | 1315 | 9.937 | 7.852 | 1.266 | 9.998 | 0.994 | 0.901 | 0.27 |
| Q4_early | 20823 | 1315 | 7.529 | 5.887 | 1.279 | 7.643 | 0.985 | 0.906 | 0.22 |
| Q4_mid | 22149 | 1315 | 5.971 | 4.587 | 1.302 | 6.054 | 0.986 | 0.905 | 0.43 |
| Q4_late | 23918 | 1315 | 3.509 | 2.441 | 1.437 | 3.221 | 1.089 | 0.896 | 1.49 |

### DEV total: V1 (sqrt) vs V2 by time bin

| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |
|---|---|---|---|---|---|---|---|---|---|
| Q1 | 69722 | 1315 | 18.657 | 18.62 | 1.002 | 17.643 | 1.058 | 0.882 | 0.02 |
| Q2 | 70248 | 1315 | 15.843 | 15.716 | 1.008 | 15.664 | 1.011 | 0.902 | 0.29 |
| Q3 | 68623 | 1315 | 12.446 | 12.08 | 1.03 | 13.019 | 0.956 | 0.922 | 1.12 |
| Q4_early | 20823 | 1315 | 9.682 | 9.057 | 1.069 | 10.648 | 0.909 | 0.933 | 1.94 |
| Q4_mid | 22149 | 1315 | 8.355 | 7.057 | 1.184 | 8.934 | 0.935 | 0.936 | 3.14 |
| Q4_late | 23918 | 1315 | 6.824 | 3.684 | 1.852 | 5.458 | 1.25 | 0.905 | 7.32 |

### VAL margin: V1 (sqrt) vs V2 by time bin

| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |
|---|---|---|---|---|---|---|---|---|---|
| pregame | 766 | 766 | 15.382 | 13.0 | 1.183 | 16.011 | 0.961 | 0.907 | 0.4 |
| Q1 | 18384 | 766 | 14.617 | 12.128 | 1.205 | 15.006 | 0.974 | 0.91 | 0.14 |
| Q2 | 18383 | 766 | 12.463 | 10.235 | 1.218 | 12.807 | 0.973 | 0.911 | 0.07 |
| Q3 | 18384 | 766 | 10.027 | 7.891 | 1.271 | 10.044 | 0.998 | 0.905 | 0.31 |
| Q4_early | 6044 | 766 | 7.722 | 5.891 | 1.311 | 7.648 | 1.01 | 0.905 | -0.01 |
| Q4_mid | 6212 | 766 | 6.092 | 4.533 | 1.344 | 5.987 | 1.018 | 0.9 | 0.01 |
| Q4_late | 6127 | 766 | 3.571 | 2.504 | 1.426 | 3.342 | 1.069 | 0.909 | 1.72 |

### VAL total: V1 (sqrt) vs V2 by time bin

| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |
|---|---|---|---|---|---|---|---|---|---|
| pregame | 766 | 766 | 19.675 | 20.0 | 0.984 | 18.552 | 1.061 | 0.867 | -0.04 |
| Q1 | 18384 | 766 | 18.602 | 18.659 | 0.997 | 17.669 | 1.053 | 0.878 | 0.05 |
| Q2 | 18383 | 766 | 15.798 | 15.746 | 1.003 | 15.685 | 1.007 | 0.894 | 0.44 |
| Q3 | 18384 | 766 | 12.698 | 12.139 | 1.046 | 13.064 | 0.972 | 0.925 | 1.4 |
| Q4_early | 6044 | 766 | 10.223 | 9.063 | 1.128 | 10.653 | 0.96 | 0.941 | 4.28 |
| Q4_mid | 6212 | 766 | 9.022 | 6.973 | 1.294 | 8.86 | 1.018 | 0.932 | 6.9 |
| Q4_late | 6127 | 766 | 7.63 | 3.801 | 2.007 | 5.633 | 1.354 | 0.927 | 14.02 |

### HOLDOUT margin: V1 (sqrt) vs V2 by time bin

| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |
|---|---|---|---|---|---|---|---|---|---|
| pregame | 586 | 586 | 17.779 | None | None | 16.011 | 1.11 | 0.855 | -0.11 |
| Q1 | 14064 | 586 | 16.138 | None | None | 15.007 | 1.075 | 0.88 | 0.05 |
| Q2 | 14064 | 586 | 13.155 | None | None | 12.807 | 1.027 | 0.897 | 0.1 |
| Q3 | 14064 | 586 | 10.154 | None | None | 10.045 | 1.011 | 0.894 | 0.12 |
| Q4_early | 4641 | 586 | 7.417 | None | None | 7.645 | 0.97 | 0.915 | 0.21 |
| Q4_mid | 4735 | 586 | 5.801 | None | None | 5.984 | 0.97 | 0.914 | 0.48 |
| Q4_late | 4688 | 586 | 3.451 | None | None | 3.342 | 1.033 | 0.911 | 1.45 |

### HOLDOUT total: V1 (sqrt) vs V2 by time bin

| bin | n | games | emp sd | V1 pred | V1 ratio | V2 pred | V2 ratio | V2 cov90 | kurt |
|---|---|---|---|---|---|---|---|---|---|
| pregame | 586 | 586 | 20.402 | None | None | 18.552 | 1.1 | 0.863 | 0.19 |
| Q1 | 14064 | 586 | 18.968 | None | None | 17.669 | 1.074 | 0.875 | 0.38 |
| Q2 | 14064 | 586 | 15.946 | None | None | 15.686 | 1.017 | 0.901 | 0.67 |
| Q3 | 14064 | 586 | 12.496 | None | None | 13.064 | 0.957 | 0.914 | 0.43 |
| Q4_early | 4641 | 586 | 9.353 | None | None | 10.65 | 0.878 | 0.939 | 0.69 |
| Q4_mid | 4735 | 586 | 7.824 | None | None | 8.856 | 0.883 | 0.942 | 2.91 |
| Q4_late | 4688 | 586 | 6.136 | None | None | 5.633 | 1.089 | 0.943 | 10.78 |

### VAL margin WITH the Kalshi pregame line (mu0 = 13*Phi^-1(p_home)), 766 games: V2 (no-line level) vs V1

| bin | n | emp sd | V2 pred | V2 ratio | V1 ratio |
|---|---|---|---|---|---|
| pregame | 766 | 13.77 | 16.011 | 0.86 | 1.059 |
| Q1 | 18384 | 13.492 | 15.006 | 0.899 | 1.112 |
| Q2 | 18383 | 11.843 | 12.807 | 0.925 | 1.157 |
| Q3 | 18384 | 9.775 | 10.044 | 0.973 | 1.239 |
| Q4_early | 6044 | 7.69 | 7.648 | 1.006 | 1.305 |
| Q4_mid | 6212 | 6.117 | 5.987 | 1.022 | 1.35 |
| Q4_late | 6127 | 3.577 | 3.342 | 1.07 | 1.428 |

### HOLDOUT margin WITH the Kalshi pregame line (mu0 = 13*Phi^-1(p_home)), 586 games: V2 (no-line level) vs V1

| bin | n | emp sd | V2 pred | V2 ratio | V1 ratio |
|---|---|---|---|---|---|
| pregame | 586 | 14.305 | 16.011 | 0.893 | 1.1 |
| Q1 | 14064 | 13.62 | 15.007 | 0.908 | 1.123 |
| Q2 | 14064 | 11.808 | 12.807 | 0.922 | 1.154 |
| Q3 | 14064 | 9.792 | 10.045 | 0.975 | 1.241 |
| Q4_early | 4641 | 7.485 | 7.645 | 0.979 | 1.271 |
| Q4_mid | 4735 | 5.911 | 5.984 | 0.988 | 1.305 |
| Q4_late | 4688 | 3.5 | 3.342 | 1.047 | 1.398 |

With-line level factor (VAL): 0.9519; HOLDOUT check: {'sd_ratio': 0.9923, 'coverage_90': 0.902, 'coverage_99': 0.988, 'games': 586}

### Total residual vs pace projection (RT_pace) by time bin

DEV: [{"bin": "Q1", "n": 69722, "empirical_sd": 40.367, "predicted_sd": 30.066, "ratio_emp_over_pred": 1.343, "coverage_90": 0.804}, {"bin": "Q2", "n": 70248, "empirical_sd": 22.98, "predicted_sd": 24.501, "ratio_emp_over_pred": 0.938, "coverage_90": 0.922}, {"bin": "Q3", "n": 68623, "empirical_sd": 14.527, "predicted_sd": 17.842, "ratio_emp_over_pred": 0.814, "coverage_90": 0.962}, {"bin": "Q4_early", "n": 20823, "empirical_sd": 10.259, "predicted_sd": 12.587, "ratio_emp_over_pred": 0.815, "coverage_90": 0.956}, {"bin": "Q4_mid", "n": 22149, "empirical_sd": 8.613, "predicted_sd": 9.317, "ratio_emp_over_pred": 0.924, "coverage_90": 0.938}, {"bin": "Q4_late", "n": 23918, "empirical_sd": 6.89, "predicted_sd": 4.303, "ratio_emp_over_pred": 1.601, "coverage_90": 0.853}]

VAL: [{"bin": "pregame", "n": 766, "empirical_sd": 19.675, "predicted_sd": 32.771, "ratio_emp_over_pred": 0.6, "coverage_90": 0.991}, {"bin": "Q1", "n": 18384, "empirical_sd": 40.129, "predicted_sd": 30.142, "ratio_emp_over_pred": 1.331, "coverage_90": 0.81}, {"bin": "Q2", "n": 18383, "empirical_sd": 22.856, "predicted_sd": 24.557, "ratio_emp_over_pred": 0.931, "coverage_90": 0.928}, {"bin": "Q3", "n": 18384, "empirical_sd": 14.834, "predicted_sd": 17.947, "ratio_emp_over_pred": 0.827, "coverage_90": 0.96}, {"bin": "Q4_early", "n": 6044, "empirical_sd": 10.884, "predicted_sd": 12.597, "ratio_emp_over_pred": 0.864, "coverage_90": 0.957}, {"bin": "Q4_mid", "n": 6212, "empirical_sd": 9.278, "predicted_sd": 9.184, "ratio_emp_over_pred": 1.01, "coverage_90": 0.925}, {"bin": "Q4_late", "n": 6127, "empirical_sd": 7.675, "predicted_sd": 4.461, "ratio_emp_over_pred": 1.72, "coverage_90": 0.887}]

HOLDOUT: [{"bin": "pregame", "n": 586, "empirical_sd": 20.402, "predicted_sd": 32.771, "ratio_emp_over_pred": 0.623, "coverage_90": 0.988}, {"bin": "Q1", "n": 14064, "empirical_sd": 40.202, "predicted_sd": 30.144, "ratio_emp_over_pred": 1.334, "coverage_90": 0.808}, {"bin": "Q2", "n": 14064, "empirical_sd": 23.021, "predicted_sd": 24.558, "ratio_emp_over_pred": 0.937, "coverage_90": 0.924}, {"bin": "Q3", "n": 14064, "empirical_sd": 14.646, "predicted_sd": 17.948, "ratio_emp_over_pred": 0.816, "coverage_90": 0.952}, {"bin": "Q4_early", "n": 4641, "empirical_sd": 9.832, "predicted_sd": 12.592, "ratio_emp_over_pred": 0.781, "coverage_90": 0.962}, {"bin": "Q4_mid", "n": 4735, "empirical_sd": 8.051, "predicted_sd": 9.178, "ratio_emp_over_pred": 0.877, "coverage_90": 0.941}, {"bin": "Q4_late", "n": 4688, "empirical_sd": 6.225, "predicted_sd": 4.461, "ratio_emp_over_pred": 1.395, "coverage_90": 0.907}]

## Margin heteroskedasticity (DEV): sd ratio of V2-standardised residual by time x |margin| bucket

| time | 0-3 | 4-7 | 8-12 | 13-20 | 21+ |
|---|---|---|---|---|---|
| Q1 | 0.985 | 1.006 | 1.049 | 1.05 | 1.145 |
| Q2 | 0.972 | 0.99 | 1.039 | 1.04 | 1.034 |
| Q3 | 0.945 | 0.969 | 0.982 | 1.013 | 1.041 |
| Q4_early | 0.938 | 1.004 | 0.958 | 1.019 | 0.987 |
| Q4_mid | 0.985 | 0.998 | 0.974 | 0.981 | 0.96 |
| Q4_late | 1.471 | 1.07 | 0.871 | 0.889 | 0.927 |

## Total vs pace (DEV)

{"pace_q1": {"n": 61930, "sd_ratio": 0.993, "mean_z": -0.015, "pace_mean": 187.5}, "pace_q2": {"n": 61931, "sd_ratio": 0.992, "mean_z": 0.053, "pace_mean": 217.2}, "pace_q3": {"n": 61931, "sd_ratio": 0.965, "mean_z": 0.127, "pace_mean": 234.4}, "pace_q4": {"n": 61925, "sd_ratio": 1.0, "mean_z": 0.178, "pace_mean": 263.0}}

## rho(R_M, R_T | state) (DEV)

{
 "Q1": {
  "all": -0.018,
  "n": 69722,
  "0-3": -0.032,
  "4-7": -0.022,
  "8-12": 0.011,
  "13-20": 0.044,
  "home_leading": 0.003,
  "home_trailing": -0.041
 },
 "Q2": {
  "all": -0.019,
  "n": 70248,
  "0-3": 0.001,
  "4-7": -0.001,
  "8-12": -0.035,
  "13-20": -0.074,
  "21+": 0.099,
  "home_leading": -0.054,
  "home_trailing": 0.014
 },
 "Q3": {
  "all": -0.038,
  "n": 68623,
  "0-3": 0.002,
  "4-7": -0.01,
  "8-12": 0.008,
  "13-20": -0.081,
  "21+": -0.153,
  "home_leading": -0.087,
  "home_trailing": 0.013
 },
 "Q4_early": {
  "all": -0.047,
  "n": 20823,
  "0-3": 0.025,
  "4-7": -0.08,
  "8-12": -0.035,
  "13-20": -0.089,
  "21+": -0.065,
  "home_leading": -0.166,
  "home_trailing": 0.096
 },
 "Q4_mid": {
  "all": -0.076,
  "n": 22149,
  "0-3": 0.014,
  "4-7": -0.07,
  "8-12": -0.083,
  "13-20": -0.166,
  "21+": -0.143,
  "home_leading": -0.246,
  "home_trailing": 0.14
 },
 "Q4_late": {
  "all": -0.015,
  "n": 23918,
  "0-3": 0.017,
  "4-7": 0.0,
  "8-12": -0.128,
  "13-20": -0.056,
  "21+": -0.095,
  "home_leading": -0.215,
  "home_trailing": 0.19
 }
}

## Pregame unconditional sd (DEV, no line): margin 4.243, total 0.111
