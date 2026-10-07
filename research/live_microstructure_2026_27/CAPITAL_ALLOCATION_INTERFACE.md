# Data interface for the future 2026-27 capital-allocation study

Research only. This is a scaffold: it fixes what the future study (robust Kelly, Monte Carlo, drawdown-constrained
optimization) will read. **Nothing here changes production sizing, and no sizing policy is deployed or proposed.**

Entry point: `momento_archive.allocation_feed.load_candidates(archive_root, thresholds=None, definitions=None,
certain_only=False)` (read-only; integers only). One row per latched, ESPN-verified first touch x virtual-maker latency:

| Need | Columns |
|---|---|
| Historical FIRST80/81/82 hold outcomes | `threshold`, `definition`, `settle_result`, `pnl_nominal_cc` (a fill at T assumed), `fee_nominal_cc`, `touch_lane`, `touch_in_lane` |
| Lane filters | `touch_lane` (`NBA_Q2`, `NBA_Q3`, `NCAAB_H1_SECOND_TEN`, `NCAAB_H2_FIRST_TEN`, `OUTSIDE`) |
| Exact live shadow fills | `fill_class` (`CERTAIN_FILL`, `HIGH_CONFIDENCE_FILL`, `POSSIBLY_FILLED`, `DEFINITELY_NOT_FILLED`, `UNDETERMINED`, `WOULD_CROSS`), `fill_qty_{conservative,central,optimistic}_h`, `pnl_{conservative,central,optimistic}_cc`, `queue_ahead_h`, `ms_to_possibly_fillable` |
| Execution haircut scenarios | `latency_ms` (0, 50, 250, 1000) and the three bounds above; apply your own fill-probability haircut on top |
| Temporal blocks | `schedule_date`, `touch_wall_ns` (rows are returned in that order) |
| Drawdown distributions | build from `schedule_date`-ordered `pnl_*_cc`; `ran_away`, `min_bid_after_touch_e4` give path context |
| Data quality filters | `touch_first_touch_certainty`, `book_class`, `manifest_classification`, `settlement_present` |

Units: prices `*_e4` (USD x 10,000), quantities `*_h` (hundredths of a contract), money `*_cc` (centicents).
Candle-only games (everything played before live capture) have no shadow tables and contribute no rows; their candle-path
outcomes remain available from `games/.../venue/venue_candles_1m.parquet` and the 2025 retention index, labelled
`PROXY_NOT_EXACT`.
