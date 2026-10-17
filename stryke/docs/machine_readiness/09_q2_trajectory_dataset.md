# Q2 Historical Trajectory Dataset

Source: tables `q2_path_events`, `q2_path_summary`, `q2_path_labels` (`stryke.q2.paths`, `stryke.q2.labels`); `GET /api/q2/dataset` (counts), `GET /api/q2/path/{gid}?reveal=true`, `GET /api/q2/labels/{gid}?reveal=true`.

## Rows

`q2_path_events` — one row per Q2 event of every eligible final game (1,969,741 rows over 14,153 games in the dev build): sequence id, action number, clock, elapsed Q2 seconds, seconds since the previous event, team, player, action type / subtype / descriptor / shot result, score before and after, margin after, possession, both five-man lineups and their sizes, segment and possession ids, substitution flag, lineup-changed flag, feed wallclock, quality flag. Full order preserved; nothing bucketed.

`q2_path_summary` — per game: Q1-ending score (last Q1 event in elapsed/order — the ESPN feeds log several end-of-Q1 events at the same second, which is why dataset 1.0.1 fixed the selection), Q2 and halftime scores, counts, invariant checks (`clock_monotonic`, `score_steps_valid`, `q2_pts_vs_box`), quality.

`q2_path_labels` — the section-11 labels (page 11 of the mandate): Q2 points by team, total, margin change, max favourable / adverse excursion, max lead / deficit, lead changes (count, times, durations, ties), largest runs, longest droughts, time to each ±3/5/8/10/12/15 threshold, **first-passage ordering**, scoring interarrival times, possession counts and duration quantiles (from the possession grain), shooting lines, substitution counts, five-man occupancy, team-foul progression per minute, individual Q2 points, the complete margin trajectory, halftime outcome.

## Separation from predictive features

The three label tables are read only through `q2.store.q_labels(access, …)` with an `EvaluationAccess` token created by `labels_access(reason)`. `q2.features`, `q2.assimilation.apply_*`, `q2.transitions`, `q2.context`, `availability.*`, `rotation.features/model/training` never import the label readers (`tests/test_machine_readiness.py::test_label_tables_never_imported_by_predictive_code`). The API exposes labels only with `reveal=true`.

## Win-probability boundary

No halftime or final-game win probability is fabricated. Each label row carries `wp_boundary` stating that a calibrated dynamic final-game win-probability model does not exist in STRYKE and listing what one needs (halftime score, margin, remaining time, possession, a final-outcome model trained on prior seasons). The final-outcome label is available in `games` for that future work.
