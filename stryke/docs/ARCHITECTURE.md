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

## Autonomous learning (Phase II.b)

```
NBA liveData ──► ingest (raw-first) ──► reconstruct (events, 5v5 segments, possessions, shots) ──► DuckDB store
                                                                                                    │
            ┌───────────────────────────────── learning supervisor (daily window, persisted state) ◄─┘
            │ 1 data arrival  2 verification  3 online feature update  4 drift  5 decision
            │ 6 challenger (service.fit: chronological holdout, prior-strength grid, serve levels, optional hp search)
            │ 7 forward backtest (champion vs challenger on games after the champion's cutoff, game-clustered bootstrap)
            │ 8 calibration  9 promotion rule  10 atomic publish  11 monitoring  12 rollback
            ▼
MODELS/bundles/<bundle_id>/  immutable  ──► published.json (pointer per scope) ──► service.load / Machine v1 (pin by bundle_id)
```

- **Bundles are immutable**; the champion is a pointer. Machine pins a `bundle_id` for a run; a promotion only moves
  the pointer, so an active simulation keeps its version.
- **Online layer**: after each verified game the supervisor refreshes player baselines and defensive indices for the
  champion (`online.json` next to the bundle); the heavy models retrain in the window. Live inference reads files; it
  is never blocked by training.
- **Promotion** needs evidence, not recency: ≥ 20 forward games, non-worse log loss for make, usage and zone with
  the 95% CI upper bound below +0.0005, holdout ECE ≤ 0.03. Otherwise the champion stays and the challenger is logged.
- **Rollback**: rolling champion log loss worse than its baselines (30 games, ≥ 20 monitored) restores the previous bundle.
- **Rotation learning** (`learning/rotation.py`): joint P(starting five) over position-feasible fives (softmax with a
  temperature calibrated to the exact-five hit rate), marginal start probabilities, minutes reconciled to 240 with
  per-player sd, substitution statistics, and a postgame evaluation record per game.
- **Audit** (`models/audit.py`): game-clustered bootstrap of loss differences, ECE, by-zone and rare-location checks,
  predictive-interval coverage, ablations by feature group, possession accounting identities, Machine interface
  checks. `learning/report.py` turns the audit files into `docs/ACCEPTANCE_REPORT.md`.

## Historical archive, point-in-time reconstruction and replay (Phase II.c)

- **Sources by era** (`sources/`): the NBA liveData mirror (`livedata.py`) serves every game from 2019-20 (regular,
  play-in, playoffs, the 2020 bubble, in-season tournament) and is 403 for earlier seasons; `espn.py` serves
  2015-16 → 2018-19 from the ESPN site API (scoreboard by date, summary per event) and normalizes plays into the same
  liveData-shaped `actions` + box the reconstruction engine consumes (shot coordinates in feet → tenths of a foot,
  basket at (25, 0); substitutions; period/clock; wallclocks). ESPN games carry a synthetic game id
  `E<yy><stype digit><espn id>` and ESPN players are cross-referenced to NBA personIds (`ingest/xref.py`: news-feed
  and name match; otherwise a stable synthetic id ≥ 9e9).
- **Ingestion** (`ingest/historical.py`): resumable season jobs (liveData id enumeration, ESPN by date), raw copies
  kept per game, checkpoints in `STATE/historical_progress.json`, per-season coverage report (games, source, events,
  possessions, timestamp quality, box-vs-play-by-play field-goal gap, limitations) and a per-team reconciliation list
  (`/api/historical/quality`). ESPN games are versioned by engine + normalizer (`espn-1.3`); empty play feeds are
  `pbp_unavailable`, all-zero boxes are `BOX_UNAVAILABLE` (null, never 0).
- **Temporal metadata**: every event keeps its feed wallclock (`time_actual`); every game stores `tip` and `final_at`
  (last event wallclock); every bundle stores `train_through`, `lineage.cutoff`, `lineage.max_eligible_observation`;
  every historical answer carries `prediction_timestamp`, `feature_data_cutoff`, `training_data_cutoff` and the
  replay-integrity block. Publication logs do not exist for archived feeds, so no mode is certified zero-leakage.
- **Knowledge modes** (`metrics/pit.py`, `Scope.mode`): `completed_game` (last event wallclock < T; a game in progress at T is excluded), `strict` (final_at + 30 min ≤ T,
  games without final_at excluded), `reconstructed_intragame` (strict + in-progress events with wallclock + 45 s ≤ T),
  `retrospective` (diagnostic, labelled). Every metric query goes through `Scope.game_where`, so the same rule governs
  boards, player pages, lineup projection, features and training.
- **Cutoff bundles** (`models/service.py`): `Scope(as_of=T)` fits are keyed `season_stype@date`, immutable and
  registered like any other bundle; `bundle_eligible` is timestamp-precise (own knowledge cutoff ≤ T, or last eligible
  observation < T); `eligible_bundle` resolves the newest eligible one. The Machine (`models/machine.py`) rejects a
  pinned bundle that fails the check (`CutoffViolation`, HTTP 409) unless `retrospective=True`, which is labelled.
- **Replay** (`historical/replay.py`): `state_at(gid, elapsed)` rebuilds score, clock, fives, fouls, bonus, minutes
  and stats-so-far from stored events; `infer_at` runs the Machine on that state with `cutoff = event wallclock +
  latency` and an eligible bundle; `timeline` feeds the scrubber. `historical/demo.py` writes the demonstration records.
- **Walk-forward and backtests** (`historical/walkforward.py`, `historical/backtest.py`): per-window cutoff bundles
  (prior = previous season's bundle, strength validated on the window's own holdout), pregame backtests with projected
  starters, in-game backtests at several elapsed points, every prediction persisted with its audit record.
- **UI**: History → Historical Replay / Data Coverage / Model Comparison / Backtesting; the toolbar's point-in-time
  control adds `as_of` + `mode` to every statistical page.
