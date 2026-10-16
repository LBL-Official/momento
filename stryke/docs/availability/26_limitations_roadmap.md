# 26. Known Limitations and Research Roadmap

- stats.nba.com (PlayByPlayV3, period-filtered box scores, GameRotation, daily lineups) is unreachable from this machine; the event source is the liveData mirror; rotation labels come from STRYKE's own reconstructed stints (exact, but not an independent GameRotation cross-check).
- Official injury reports exist only from 2019-20; 2015-16 → 2018-19 are Tier C; preseason days have no reports.
- No free, permitted source of projected or confirmed starting lineups with timestamps was identified; confirmed starters are available only through the live box archive in 2026-27.
- In-game official injury updates are limited to live box status changes; no verified news feed is an input.
- Pregame availability calibration by status × hours-to-tip needs more backfilled seasons to be stable.
- The substitution hazard model is coarse (stint-age × fouls × margin; rest × role) and substitutes at 30-s boundaries rather than true dead-ball stoppages.
- Tier A equivalence with live operation is demonstrated on recorded-equivalent streams until real 2026-27 archives accumulate.
Roadmap: coach-specific rotation priors (partial pooling by coach), survival models for stint length, sequence models for substitution patterns, a status × time-to-tip availability model with reliability diagrams per source, real-archive parity reports every game night.
