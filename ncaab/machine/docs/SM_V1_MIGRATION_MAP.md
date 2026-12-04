# SM V1 migration map: NBA Stryke Machine -> NCAAB (spec §1, 2026-12-03)

Reference worktree: `/Users/user/Desktop/Momento-machine-v1` (branch `machine-stryke-v1-impl`; NBA paths below are relative to it). NCAAB paths are relative to
`/Users/user/Desktop/Momento` (branch `momento`, `ncaab/` untracked until the snapshot branch `ncaab-sm-v1`). Verification column = the command or test that
checks the claim; "NOT VERIFIED" is stated where it is.

## 0. One NBA game traced end to end (actual code path)
1. **Ingest**: `stryke/backend/stryke/ingest/{auto,backfill,historical,raw,xref}.py` (NBA liveData + ESPN; raw-first), live capture `stryke/backend/stryke/live/{poller,archive}.py`.
2. **Reconstruct**: `stryke/backend/stryke/reconstruct/{game,clock,shots}.py` (possessions, segments, clock), lineups `stryke/backend/stryke/lineup/`, rotation `stryke/backend/stryke/{rotation,game_rotation}/`.
3. **STRYKE features**: `stryke/backend/stryke/features/{service,possession,priors,usage,lineups,shots,temporal,...}.py`, served by `stryke/backend/stryke/api/{app,features,machine_rotation}.py`; readiness gates `stryke/backend/stryke/readiness/*`.
4. **MACHINE inputs -> forecast**: `machine/backend/machine/stryke_client.py` -> `inputs.py` (PIT guard `machine_eligible`) -> `runner.py` -> `engine.py` (possession kernel) -> `summary.py` (results contract) ; pace `pace.py`; home court `home_court.py`; profile `mcs1nba.py`; families `v1_family_hook.py`.
5. **Automation**: `machine/backend/machine/supervisor.py` (T-12 h, lineup reruns, publish), jobs `jobs.py`, store `store.py` (DuckDB).
6. **Calibration / evaluation**: calibrators + gates in `machine/backend/machine/{config,metrics,diagnostics,backtest,replay}.py`; market comparison `market_eval.py`, `market_eval_data.py`, `market_lines.py`; in-game `live_eval.py`, `live_eval_data.py`, `live_routes.py`.
7. **Application routes** (`machine/backend/machine/api.py`): `/api/games`, `/api/runs`, `/api/runs/{id}` (+`/sims`, `/trajectory`, `/wp`, `/quarters`, `/possessions`, `/rotation`, `/tails`), `/api/results/summary`, `/api/evaluation/market`, `/api/evaluation/live`, `/api/supervisor/*`, `/api/backtests/*`.
8. **UI**: `machine/frontend/src/pages/{GameDetail,Games,Live,Replay,Results,Models,Today,Backtests}.tsx` (Full Game = GameDetail/Replay, Results = Results.tsx).
9. **Tests**: `machine/backend/tests/test_{kernel,pace,supervisor,market_eval,live_eval,fullgame,rotation,home_court,backtest_replay,state_filters}.py`; STRYKE `stryke/backend/tests/`.

League-independent in the NBA stack: run storage and API shape, supervisor scheduling, PIT guard idea, results contract shape, market-evaluation statistics, Monte Carlo
RNG/blocks/determinism. NBA assumptions enter at: 4x12 / 5-min OT period arithmetic, 24 s shot clock, per-quarter bonus, six-foul disqualification, 20 s/full
timeouts, ~100 possessions, 30-team strength spread, lineup/stint tables (NBA liveData), starters (`starter history`), `2880 s` / quarter literals in pace and trajectory code.
The NCAAB build enforces the opposite by test (`ncaab/machine/live_tests/test_no_nba.py`, `ncaab/machine/backend/tests/test_rules.py::test_rules_swap`).

## 1. Capability map
| NBA capability (path) | Existing NCAAB asset (path) | Required change | Verification |
|---|---|---|---|
| Raw-first ingest, revisions, poll log (`stryke/.../ingest/raw.py`) | `ncaab/stryke/store/raw.py`, `ncaab/stryke/ingest/{espn,season,load}.py`, `ncaab/stryke/http.py` | none (recorded fork; ESPN primary, ~2.2 req/s). Gap: ESPN polled daily, no live poller; `live_poller` spec in `ncaab/machine/docs/live/LIVE_POLLER_SPEC.md` | `ncaab/tests/` (store, normalize); coverage numbers below |
| Possession/segment reconstruction (`stryke/.../reconstruct/game.py`) | `ncaab/machine/lcommon/events.py` (`Builder`, `state_at`, `triggers`) + `ncaab/machine/backend/ncaab_machine/checkpoints.py` | NCAA halves, 30 s clock, bonus per half, 5-foul DQ, arrow; unknown preserved | `backend/tests/test_checkpoints.py`; `tools/checkpoint_coverage.py` (reconciliation vs box) |
| Rules (inline NBA constants in `engine.py`) | `ncaab/rules/` (season-versioned YAML + engine), `ncaab/machine/backend/ncaab_machine/rules.py` adapter | NCAA 2026-27 values with citations; kernel takes everything from the interface | `backend/tests/test_rules.py`, `test_rules_adapter.py` |
| Team strength / tempo priors (`stryke/.../features/priors.py`) | `featurestore/sets/ncaab_team_strength`, `ncaab_possession_profile`, `ncaab_rotation_profile`, `ncaab_schedule_context`; `ncaab/machine/backend/ncaab_machine/estimation.py` (hierarchical, `train_through`) | 2026-27 only; PIT as-of; non-D-I pooled | `featurestore/tests/test_ncaab_sets.py` (future scramble + determinism); `backend/tests/test_estimation.py` (PIT refusals). **momento-gap / graphento tempo priors NOT VERIFIED PIT; not used in SM training.** |
| Availability / starters (`stryke/.../availability`, `lineup`) | `ncaab/stryke/availability/feed.py`, `ncaab/machine/availability/`, `ncaab/machine/docs/models/AVAILABILITY_COVERAGE.md` | ESPN injuries + box DNP only; absence of a report is not availability; starter experiment on college data (model session) | `backend/tests/test_availability.py` |
| MACHINE inputs + PIT guard (`machine/.../inputs.py`) | `ncaab_machine/estimation.py::check_eligible`, `releases.py`, `supervisor.simulate_m1` | ET-date guard train_through < min(game ET, cutoff ET) | `test_runtime.py::test_pit_no_input_after_cutoff` |
| Possession kernel (`engine.py`) | `ncaab_machine/engine.py`, `pace.py`, `possessions.py` (kernel 0.1.0 + release 1.1.0 context) | college rates, OT jump ball, arrow, one-and-one | `test_engine.py`, `test_convergence.py` |
| Results contract (`summary.py`) | `ncaab_machine/summary.py` (`ncaab-machine-results/0.1`) | league-tagged, not_modelled declared | `test_summary.py` |
| Supervisor T-12 h, reruns, publish (`supervisor.py`) | `ncaab_machine/supervisor.py`, `multi.py`, `shadow.py` | sqlite store, multi-model registry, per-pair storage | `test_runtime.py`, `test_multi.py` |
| Eight models M1..M8, live L1..L8 (`v1_family_hook.py`, docs/v1) | `ncaab_machine/registry.py`, `ncaab/machine/m2..m8`, `l1..l8`, `lcommon/` | registry interface; matrix harness | `test_matrix_run.py`, `tools/matrix_run.py` (49/64 cells run on 6 real games) |
| Calibration (`metrics.py`, `mcs1nba.py` gates) | `ncaab/machine/docs/models/CALIBRATION.md`, L8 Platt overlay (`l8/fit.py`) | chronological fit only; raw + calibrated both kept | model session reports |
| Market comparison (`market_eval.py`, `market_lines.py`) | `ncaab_machine/evaluation.py`, `model_compare.py`, `kalshi_archive.py`, `tools/kalshi_hist_quotes.py` | Kalshi (not sportsbook-only): archive topbook + public candles; sportsbook feed missing | `test_runtime.py`, `test_model_compare.py`, `test_kalshi_archive.py`; `docs/V1_MODEL_COMPARISON.md` |
| Full Game / Results UI (`frontend/src/pages/{GameDetail,Results}.tsx`) | site session (`momentosystems-web` NCAAB pages) + `ncaab_machine/api.py` (`/api/games`, `/api/forecasts/{gid}`, `/api/matrix`, `/api/kalshi/{gid}`) | three-checkpoint replay via `replay_cli.replay_game` | `tools` + API tests; UI not mine |
| Replay at fixed moments (`replay.py`, `backtest.py`) | `ncaab_machine/{checkpoints,replay_cli,prediction_store}.py` | three checkpoints, event vs receipt basis, immutable store | `test_checkpoints.py`; worked game in `docs/SM_V1_COMPLETION_REPORT.md` |
| Totals ladder / halftime studies | `momento-gap/` (halftime explorer), `research/ncaab_h2_pace`, `research/ncaab_1h_pace_gap_notebook`, `graphento/` | study session (§5); not imported into models | study docs |
| Kalshi quote recorder | `research/kalshi_archive/` (hz-1 scratch cutover), registry `registry/games/<date>.json` carries `espn_game_id` | read-only reader | `test_kalshi_archive.py` |

## 2. Teams, opponents, seasons, usable games (verified in the store copy `~/MomentoArchive/ncaab/machine/v1/db/ncaab_stryke.duckdb`, 2026-12-03)
| season | games | completed | with plays | neutral | distinct teams appearing | with a D-I conference | without (non-D-I / unmapped) |
|---|---|---|---|---|---|---|---|
| 2024-25 | 6 299 | 6 292 | 6 135 | 747 | 702 | 364 | 338 |
| 2025-26 | 6 318 | 6 300 | 6 275 | 709 | 728 | 365 | 363 |
| 2026-27 (through 2026-11-30 completed) | 1 715 | 1 645 | 1 633 | 274 | 633 | 365 | 269 |
2026-27 completed games: **1 303 D-I vs D-I (79.2 %)**, 342 involve a team with no D-I conference (20.8 %). "Non-D-I" here = no conference in the store (`games.*_conf_id`
NULL); it can include a D-I team whose conference is missing, which has not been separated (flag). Policy: such games enter ratings only through one pooled "non-D-I"
prior and are reported separately (`game_class` in every checkpoint snapshot, coverage table by class). 2024-25 has 15 812 plays without `wallclock_ns`.
**Full-season rating check:** the SM estimator (`estimation.fit`) refuses rows after `train_through`; the featurestore NCAAB sets are as-of by construction with a
future-scramble test. Any rating file that does not state its as-of date (momento-gap tempo tables, graphento priors) is treated as full-season and is not used.
