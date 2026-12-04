# Chronological calibration checks, M5-M8 (EVAL 2026-11-18..11-30, finished games, PIT)

Code `backend/ncaab_machine/mm/calcheck.py`, run `bin/mm-python tools/v1/mm_calibration.py` -> `evidence/calibration.json`. Every forecast was made from games dated before its ET date;
the outcome is joined afterwards. Two chronological blocks (7 and 6 ET dates). Slope = logistic recalibration slope of logit(p) (1 = calibrated; CI = game bootstrap, 1,000).
The same functions run on stored supervisor forecasts (join `forecasts.p_home` to finals), so the check can be repeated weekly on live data.

## M5 saturation (the supervisor's report: p = 1.00, margin 37-40)
* The large margins are the ratings working as designed: 22% of EVAL games have |margin| > 25 (D1 vs non-D1 `NONE` conference, and buy games). Max forecast margin 53.6.
* **Under 1.0.0 the saturation was empirically right on EVAL:** 110 games had p > 0.99 and the favourite won all 110; 169 games had p >= 0.95 and all 169 were won; of 150 games with |margin| > 25 the
  favourite won 150. Residual sd for those games was 16.9 against the constant sigma 12.6, so the *shape* (probability near 1 but too sharp for a Gaussian with one sigma) was off even though the
  outcomes did not show it. Overall M5 1.0.0: slope 1.09 [0.92, 1.33], ECE 0.041, calibration-in-the-large -0.03; margin PIT z-sd 0.97, 90% interval coverage 0.908.
* **Cause:** one sigma for all matchups; no heavy tails (DEV excess kurtosis 0.16, t df ~73). **Not** a ratings-scale or shrinkage problem: DEV chose lam_r 5 / lam_c 2, and the conference level halved margin MSE.
* **Fix (1.1.0, DEV-fitted):** heteroscedastic sigma (see M5.md). EVAL: p > 0.99 share 16.3% -> 5.2%; slope 1.11 [0.95, 1.32]; ECE 0.046; PIT z-sd 0.946, 90% coverage 0.908; log loss +0.0032 [+0.0021, +0.0043] (Brier +0.0003, CI includes 0).
  Blocks (slope / ECE): 1.1.0 block 1 1.11 / 0.050, block 2 1.12 / 0.065 (stable). The 0.0032 is the cost of insurance, not an improvement; adopted because the constant-sigma tail is statistically unsupported (upper 95% bound on the upset rate of the top bin is 2.4%, so probabilities above ~0.98 cannot be justified from 158 wins).

## M6, M7, M8 (win probability, n = 585)
| | slope [95% CI] | CITL | ECE | block 1 / block 2 slope | note |
|---|---|---|---|---|---|
| M6 (stack, Platt) | 0.69 [0.46, 0.96] | +0.04 | 0.034 | 0.50 / 1.14 | over-confident, mostly in week 1 (221-450 training rows) |
| M7 calibrated (headline) | 0.59 [0.36, 0.84] | +0.11 | 0.058 | 0.52 / 0.96 | |
| M7 raw | 1.12 [0.79, 1.47] | -0.22 | 0.051 | 1.22 / 1.17 | raw is better calibrated: Platt on 100-300 rows hurts (TK-CAL-1) |
| M8 headline (Platt + floor) | 0.62 [0.36, 0.92] | +0.04 | 0.062 | 0.56 / 0.87 | |
| M8 raw logit | 0.84 [0.59, 1.12] | -0.22 | 0.060 | 0.92 / 0.76 | |
| M6 raw meta output | 0.62 [0.43, 0.82] | +0.16 | 0.063 | 0.49 / 1.02 | |
All three are noisy (ECE 0.03-0.06) and their probabilities stay in the middle (M6 and M7 almost never exceed 0.95; M6 11 wins in 16 games with p >= 0.95). They improve in the second block as training rows grow, consistent with
a data-starved fit. No recalibration was applied on EVAL results; TK-CAL-1 (identity calibrator below 400 OOF rows) is the pre-set v1.1 rule for them.
