# NCAAB ensemble layer (parity with NBA `machine/ensemble`) - result: NOT adopted, keep the single model

Code `backend/tools/v1/mm_ensemble.py`; evidence `evidence/ensemble.json`, `evidence/ensemble_heldout_predictions.csv`. Independent SM only (M1, M5, M6, M7, M8: no market input). The SM-market blend is a separate, separately identified object (`validation/VALIDATION.md`: weights SM -0.07, Kalshi 1.07, i.e. no SM contribution); it is not mixed in here.

**Protocol.** Common games where all five models forecast (585, EXPOSED_TEST). Weights and calibrators are fit only on games dated before the scored ET date (expanding window); the first 6 ET dates are fit-only burn-in. Held-out: 7 ET dates, **321 games**. Candidates: EQ_MEAN of logits (5 models), EQ_MEAN of M5-M8, MEDIAN of probabilities, STACK (L2 logistic, C 0.5, on logits). Raw and Platt-calibrated (fit on eligible outputs, >= 80 rows) both shown. Reference: the strongest individual model chosen chronologically by eligible log loss (it was M5 on every date). Rule: adopt the ensemble only if held-out Brier is lower with a paired 95% CI entirely below 0.

| held-out (n=321) | raw log loss / Brier / slope | calibrated log loss / Brier / slope | Brier diff vs M5 (raw) [95% CI] |
|---|---|---|---|
| M5 (strongest individual) | 0.5322 / 0.1827 / 1.07 | | reference |
| M1 | 0.5500 / 0.1906 / 1.12 | | |
| M6 / M7 / M8 | 0.584 / 0.624 / 0.615 (Brier .2013 / .2181 / .2133) | | |
| EQ_MEAN (5) | 0.5533 / 0.1881 / 1.77 | 0.5499 / 0.1878 / 1.34 | +0.0054 [-0.0047, +0.0144] |
| EQ_MEAN (M5-M8) | 0.5624 / 0.1911 / 1.74 | 0.5638 / 0.1922 / 1.47 | +0.0084 [-0.0033, +0.0184] |
| MEDIAN (5) | 0.5704 / 0.1948 / 1.61 | 0.5701 / 0.1956 / 1.29 | +0.0121 [+0.0008, +0.0225] (worse) |
| STACK | 0.5361 / 0.1845 / 1.01 | 0.5362 / 0.1847 / 0.99 | +0.0019 [-0.0023, +0.0061] |

STACK weights on the logits (M1, M5, M6, M7, M8), last fit: 0.30, 0.76, 0.14, -0.06, 0.07: it re-discovers "mostly M5". Margin CRPS (n 321): M5 7.00; mean of M5 and M8 margins 7.21; mean of M1, M5, M8 7.05 (difference vs M5 +0.05 [-0.17, +0.27]).

**Decision: no ensemble.** No candidate improves held-out Brier, log loss or CRPS over M5; equal-weight means are under-confident-in-reverse (raw slope 1.7, they average away M5's sharpness), the median is clearly worse, the stack ties M5 with extra parameters. The simpler single model (M5 1.1.0) stays the independent SM headline; M6-M8 get no vote. Limits: 7 dates, 321 games, models' predictions exist only as walk-forward EVAL rows (no earlier saved predictions to fit on), and M6-M8 are data-starved; revisit with the pre-registered rule when >= ~2,000 qualifying games exist.
