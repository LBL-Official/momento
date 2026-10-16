# 3. Event and Possession Reconstruction

The canonical event processor is `reconstruct/game.py` (`build()`), engine `recon-1.0.2`. It consumes liveData-shaped actions (ESPN plays are normalized to that shape first) and produces, per game: events, 5v5 segments, possessions, shots (taxonomy), free-throw trips, player and team lines, and reconciliation checks.

## Possession state machine

- A possession starts at the period start or when the feed's `possession` field changes (ESPN: when the acting team of an offensive event changes, a defensive rebound, steal or turnover hands it over).
- Terminal events: made FG (`made_fg`, including and-ones: the trip is part of the same possession), missed FG rebounded by the defence (`missed_fg`), turnover, free-throw trip (`ft_trip`), period end.
- Offensive rebounds **continue** the possession (`oreb` count, segments inside the possession); they never create a new possession.
- Free throws are grouped into trips (`ft_trips`: type, attempts, made, possession-ending flag); technical and flagrant trips are labelled and excluded from foul-generation rates.
- Points come from the feed's running score deltas, so corrections in the feed are honoured; player points are credited from events.
- Lineups: five-man units per segment from starters + substitutions; period-opening fives are inferred from first appearances when the feed omits them (`inferred_gaps` counted); segments with ≠ 5 on a side are flagged (`segments_not_5v5`) and excluded from lineup-conditioned statistics. No fifth player is ever guessed.
- Stints: entry/exit intervals per player (`player_game.stints`) give stint age for every possession and shot.

## Possession origin (feature frames)

`features/frames.py` labels each possession by how it began from the previous possession in the same period: `after_made_fg`, `def_rebound`, `live_tov` (previous turnover had a steal), `dead_tov`, `after_ft`, `period_start`, `other`. A transition proxy marks attempts within 8 s of a live-ball change.

## Reconciliation

Per game: minutes vs box (`max_min_diff`), player points vs box (`max_pts_diff`), FGA vs shots (`shots_eq_fga`), team points vs running score, possession counts vs the formula estimate, 5v5 integrity. Per season: `GET /api/historical/coverage` and `/api/historical/quality`. Games with an empty play feed are recorded `pbp_unavailable` and never stored; all-zero boxes are `BOX_UNAVAILABLE` (null box columns, starters kept).

## Known edge cases

And-one plays (one possession, `made_fg`), missed final free throws (rebound decides), technical free throws (not possession-ending), simultaneous substitutions (grouped by instant), identical clock stamps (feed order preserved by `order_number`), out-of-order events (sorted by period/clock/order), revisions (`edited` kept; re-ingest replaces the game atomically).
