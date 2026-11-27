# NBA quant engine: validation (2026-11-27)

Models: `momento-ncaab/house.py` (regression + margin-kernel residual resampling) and `dists.py` (kernel-weighted historical comparable), generalized so game length (48) comes from `hist/games.json`
(`MOMENTO_HIST`), plus the pregame-line anchor (normal around score + closing total × minutes-left/48). Script: `validate_nba.py` → `hist/validation.json`, shown on the desk's Quant → Validation page.

Data: 2,627 regular-season games (2024-25, 2025-26, 2026-27 to 11-11) from the NBA liveData play-by-play; score/margin per game minute 0..48, as-of; closing total (ESPN pickcenter) for 976 games of 2025-26 only.

Split (no tuning on the holdout): DEV = 2025-26 games with a total, first 40% initial training, last 60% (586 games) in 5 expanding-window folds. HOLDOUT = 2026-27 regular season (168 games, no totals), scored once, trained on all earlier games.

## Result (CRPS of the OT-inclusive final-total distribution, lower is better)
| minute | margin only | margin+total (hist) | house (with total) | **pregame-line anchor** |
|---|---|---|---|---|
| 12 | 9.51 | 8.98 | 8.81 | **8.80** |
| 24 | 8.23 | 7.91 | 7.88 | **7.79** |
| 36 | 5.69 | 5.57 | 5.56 | **5.54** |

* **No model beat the market-anchored baseline.** The pregame-line anchor has the lowest CRPS at all three minutes; house is within 0.005–0.09 of it (CI at minutes 24 and 36 includes 0 vs the historical comparable; the anchor beats the comparable at 12 and 24).
* The closing total is the useful information: adding it improves the margin-only comparable by 0.12–0.54 CRPS. Extra features (score vs pace, last-5-min scoring, volatility, lead changes) do not help and "all features" is worse (overfit), same finding as NCAAB.
* Coverage is near nominal (68% ≈ 0.67–0.73, 90% ≈ 0.88–0.93); no sign of miscalibrated width.
* Holdout (no totals): margin-only / house-without-total beat a straight-line pace normal by 2–7 CRPS early, ≈0.3 late; they are about equal to each other.

## What this does not show
* No NBA in-play market prices exist in this history, so "beats the live Kalshi ladder" and market-implied calibration are NOT tested; the only market baseline is the pregame line.
* Edges on the desk (house/hist vs ask) are model-vs-market statements, not fills; treat them as context, not a signal. Nothing here trades.
