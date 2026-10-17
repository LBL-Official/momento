# Historical Data Coverage

Source: `state/readiness/coverage.json` (`stryke.readiness.coverage.report`, `GET /api/readiness/coverage`, dashboard **Data** tab). Regenerate with `POST /api/readiness/run/coverage`.

## Definitions

| column | meaning |
|---|---|
| expected_completed | league-published completed games: regular 1230 (2019-20: 1059 = 971 pre-suspension + 88 seeding; 2020-21: 1080), play-in 6 from 2020-21, NBA Cup final 1 from 2023-24, playoffs = realised series lengths |
| stored / final | distinct game ids in the store / final ones |
| coverage_gap | expected − final (2015-16 regular: 1, a game served by neither ESPN nor the mirror) |
| pbp_complete | ≥ 300 events and ≥ 4 periods |
| box_complete | every team row has box points and FGA (ESPN 2015-18 rows with missing box stats are NULL, never zero: 320 / 326 / 326 team rows in 2015-16 / 2016-17 / 2017-18) |
| possessions_reconstructed | ≥ 150 possessions |
| lineups_valid / unresolved | `segments_not_5v5 = 0` / > 0 |
| score_reconciled | play-by-play running score equals the box final |
| eligible_strict / eligible_reconstructed / quarantined | from `game_quality` (see Reconstruction Quality) |
| excluded_from_evaluation | final − eligible_reconstructed |

## Coverage is not correctness

A stored game counts as covered even when its reconstruction is quarantined. The evaluation set (benchmarks, rotation evaluation, acceptance) is `eligible_reconstructed` only; strict replay additionally needs a finalization wallclock and a liveData source.

## Known areas (verified against code and database)

- **2015-16 ESPN box gaps** — team rows with NULL box stats are kept NULL; `team_stats_consistent` tolerances for ESPN are 3 per counting stat and 8 for FGM (the feed omits some made shots; team scores stay exact through the running score).
- **2019-20** — 1059 regular games exact; 345 regular + 10 playoff games are ESPN-filled (`source_pbp` labelled per game) because the mirror answers 403 or serves a legacy play-by-play variant (`livedata.feed_variant` refuses it).
- **Legacy mirror PBP formats** — the one-action substitution form (`subsInPersonId`) is supported; the `shotResult ': Made'` variant is refused and ESPN-filled.
- **Incomplete 2019-20 playoff feeds** — two mirror feeds are incomplete; the audit records them under `unresolved_events` / minutes tolerance rather than repairing them.
- **NBA Cup final ids** — `006YY00001`, stored under `stype = cup` (2023-24, 2024-25); never pooled with regular-season evidence.
- **West-coast date normalisation** — ESPN lists some late games under the next UTC date; the fill dedupes same-team pairs within one day.
- **No cross-season prior** — the first supported season (2015-16) and the first liveData season for a model family are scored in the `cold_start` tier (benchmarks: within-season expanding fits after a 30 % warm-up; rotation: in-season model only).

## Reproduction

```bash
cd stryke/backend && STRYKE_DATA=~/MomentoArchive/stryke .venv/bin/python -c "from stryke.readiness import coverage; print(coverage.report()['rows'][0])"
```
(or `POST /api/readiness/run/coverage` while the API runs — the API holds the single DuckDB writer lock).
