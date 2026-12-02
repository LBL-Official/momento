# Feature board vs ITM ladders (2026-12-01, exploratory)

Data: NBA 2026-27, 161 games with order books; halftime snapshot; NO-side total rungs with mid 60-80c (611 rungs); taker entry at the ask, fee included, settled. Features from the first half (`nba_states.parquet`): PPA (points per possession), 3PA rate, 3P%, turnover rate, pace (possessions), first-half points vs the market's half. Bootstrap by game (2000 resamples).

Baseline: ITM NO +3.4c per rung, 95% CI -3.1..+9.8 (not distinguishable from 0).

Slices (12 buckets, terciles): only two have a CI above 0: low turnover-rate third (+15.8c, CI 7.8..23.0, 54 games) and low-pace third (+13.6c, CI 3.9..22.0, 53 games). With 12 slices, one or two such hits are expected by chance, and the two overlap (slow, clean games). Per-game correlation of each feature with final-minus-implied total: all |r| <= 0.14. Verdict: no feature board effect that survives multiplicity; NOT added to the dashboard. Candidate for a pre-registered forward test only.

Not tested (no data in hand): possession-time distributions, good/bad shot quality, transition points, xPPA. They need play-by-play (STRYKE possessions), a larger sample, and NCAAB has no per-shot features here. Run `featboard_bt.py` (needs pandas, pyarrow).

## NCAAB (same day, `featboard_bt_ncaab.py`)

821 games, 2,176 ITM NO rungs (mid 60-80c), halftime snapshot, features from the first-half box: PPA, xPPA, luck (points above expected from shot quality), 3PA rate, 3P%, FT rate, pace, first-half points vs the market half.

Baseline ITM NO: +3.5c per rung, CI +0.5..+6.5 (weakly positive). Hot first halves (high PPA, xPPA, luck, 3P%) pay more on NO: luck high third +7.6c (CI 2.8..12.0, 303 games) vs low third +2.0c (CI -4.2..+7.8). Direction is the expected reversion, but the CIs of high and low overlap, the features are near-duplicates (one test, not four), 16 slices were run, and the per-game correlation of each feature with final-minus-implied total is |r| <= 0.05. Verdict: consistent with mild reversion, not confirmed; not added to the dashboard. Pre-registered forward test only.

## NCAAB chronological split (`featboard_split_ncaab.py`, 2026-12-01)

Tercile thresholds fixed on the early half of games (to 2026-11-13, 411 games), evaluated on the later half (410 games).
- ITM NO baseline: about +7c per rung in the early half, **+0.06c (CI -4.5..+4.5) in the later half**. The baseline did not persist.
- Luck-high third: early +6.6c, later +5.7c (CI -0.6..+12.1), same sign, not significant.
- xPPA-high third: early +13.2c, later -4.1c. PPA-high: +7.5c then +4.3c (CI -2.4..+10.9). 3P%-high: +9.2c then -0.2c.
Verdict: the early-half pattern is not replicated out of sample. No ITM feature-board rule is supported; nothing goes to the dashboard as a signal. Fills are assumed taker-at-ask throughout.
