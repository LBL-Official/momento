# STRYKE architecture

## Layers (section 19.10 of the brief)

1. **Raw event store** — `~/MomentoArchive/stryke/raw/<season>/<gid>_{box,pbp}.json.gz`, plus read-only access to
   the identical layout under `~/MomentoArchive/rotations/data/raw` (collected by `research/nba_rotations`).
   Every derived table carries the source path / fetch time of the raw file it came from.
2. **Reconstructed basketball state** — `stryke/reconstruct/game.py` turns one game's actions into:
   `events` (every action with elapsed time, both five-man lineups, segment id, possession id), `segments`
   (intervals with both lineups constant, with points and possessions per side), `possessions` (offense, defense,
   outcome, ending actor, points incl. defensive technicals, counts), `shots` (coordinates, primary zone,
   11-zone, mechanics flags, context), `ft_trips`, `player_game` (box line, play-by-play counts, minutes from
   stints, on-court team/opponent counts and possessions), `team_game`, `games` (+ reconciliation summary).
   Stored in DuckDB (`stryke.duckdb`); a game is replaced atomically, so corrections and formula changes re-ingest
   cleanly (`ENGINE_VERSION` on every game row).
3. **Conditional feature generation** — `models/data.py`: shots and possessions with context, defensive
   per-player indices (rim / three suppression, shrunk), player usage baselines; all time-stamped by game date.
4. **Statistical models** — `models/usage.py` (conditional logit over the five), `models/selection.py`
   (Dirichlet-shrunk player-zone intercepts + penalized context slopes), `models/make.py` (penalized logistic
   league surface on distance/angle/zone/mechanics + empirical-Bayes player×family offsets + context slopes),
   `models/zones.py` (hot-zone rating). `models/calibration.py` scores a chronological holdout against baselines.
5. **Rolling live inference** — `live/poller.py` re-runs the same reconstruction on the partial play-by-play every
   few seconds, publishes current-game stats next to season-before-game stats (never double counted), streams
   changes over SSE, and stores the game through the normal ingest path when it goes final.
6. **Simulation feature service** — `GET /api/sim/context` and `POST /api/sim/context/batch` return, for a state
   (offensive five, defensive five, period, clock, score differential): P(use) per player (sums to 1), P(zone |
   player, context) (sums to 1), P(make | player, zone, context) with parameter-uncertainty sd, turnover and FT-trip
   rates per usage event, FT%, league offensive-rebound rate after a miss.

## Scope and look-ahead

`metrics/scope.py` — every query is (season, stype, as_of, last_n, …). `as_of` filters `games.tip < as_of`, so a
pregame query cannot see the game itself or anything later. Calibration splits by game date; defensive indices used
for holdout scoring are computed from training dates only.

## Methodology drift

`metrics/registry.py` lists every statistic with formula, numerator, denominator, source, inclusion rules,
normalization, weighting, minimum sample, limitations, missing-data behaviour, version, kind and the implementing
function. `tests/test_store_and_scope.py::test_registry_impls_exist` fails if an implementation goes missing. The
UI's tooltips and Settings → Statistical Methodology read the same list.
