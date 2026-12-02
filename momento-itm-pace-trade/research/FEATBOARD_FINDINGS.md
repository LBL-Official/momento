# Feature board vs ITM ladders (2026-12-01, exploratory)

Data: NBA 2026-27, 161 games with order books; halftime snapshot; NO-side total rungs with mid 60-80c (611 rungs); taker entry at the ask, fee included, settled. Features from the first half (`nba_states.parquet`): PPA (points per possession), 3PA rate, 3P%, turnover rate, pace (possessions), first-half points vs the market's half. Bootstrap by game (2000 resamples).

Baseline: ITM NO +3.4c per rung, 95% CI -3.1..+9.8 (not distinguishable from 0).

Slices (12 buckets, terciles): only two have a CI above 0: low turnover-rate third (+15.8c, CI 7.8..23.0, 54 games) and low-pace third (+13.6c, CI 3.9..22.0, 53 games). With 12 slices, one or two such hits are expected by chance, and the two overlap (slow, clean games). Per-game correlation of each feature with final-minus-implied total: all |r| <= 0.14. Verdict: no feature board effect that survives multiplicity; NOT added to the dashboard. Candidate for a pre-registered forward test only.

Not tested (no data in hand): possession-time distributions, good/bad shot quality, transition points, xPPA. They need play-by-play (STRYKE possessions), a larger sample, and NCAAB has no per-shot features here. Run `featboard_bt.py` (needs pandas, pyarrow).
