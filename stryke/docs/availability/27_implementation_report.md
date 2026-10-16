# 27. Implementation Report and Acceptance Matrix (2026-10-16/17)

## 1. Repository discovery
Audited: `sources/livedata.py` (S3 mirror), ESPN normalizer, reconstruction engine (`recon-1.0.3` after the backfill session's bump), store schema, point-in-time Scope / pit modes, the Phase II lineup engine and rotation learning, the feature engine (Phase III), the live poller, the methodology registry, the History replay UI, test coverage. Probed: stats.nba.com endpoints (PlayByPlayV3, boxscoretraditionalv3 period filters, GameRotation, daily lineups) — all unreachable from this machine; official injury-report PDFs — reachable 2019-11 → present; liveData box fields — present.

## 2. Architecture changes
New packages `stryke/availability/` and `stryke/rotation/`, `stryke/live/archive.py`, `api/rotation.py` (one include line in `api/app.py`), frontend `components/advanced/Rotation.tsx` (+ PlayerDetail tab, `#/q2/<gid>` route, links from History and game pages), docs `docs/availability/`, tests `tests/test_rotation_leakage.py`. No existing table changed; nine additive tables (section 11).

## 3. Injury source adapters and actual coverage
Official NBA injury-report PDFs: 2025-26 backfilled end to end — **816 files over 204 dates (2025-10-21 → 2026-06-13), 84,171 rows, 1,309 games with rows, player match 99.4%, 5,477 NOT-YET-SUBMITTED team rows kept as such**, 17,756 event-sourced status changes. Historical seasons 2019-20 → 2024-25: files exist (probed per season) and backfill with the same job; not run in this session (time), so their tier stays C until run. 2015-16 → 2018-19: no reports exist (Tier C by construction).

## 4. Historical availability source matrix
Chapter 15.

## 5. Lineup ingestion
Projected / confirmed starter streams designed (chapter 4); no free permitted source with timestamps exists; live box `starter` flags are archived with receipt times in 2026-27; pregame projections come from the Phase II lineup engine; Q1 starters are observed at the Q2 cutoff.

## 6. Availability probability model
Group-C eligibility prior (prior appearances × report status), P(enter Q2 | X) logistic; separation of active / starts / plays / minutes (chapter 7). A dedicated pregame status × hours-to-tip calibration model is pending more backfilled seasons (listed as insufficiently validated).

## 7–8. Rotation and Q2-opening models
Chapter 9–11. Walk-forward backtest (2025-26 regular, train before 2026-02-21, 80 test games = 160 team-games, Tier B, game-clustered bootstrap):

| Metric | Model | Q1-rule baseline | Last-10 baseline | Verdict |
|---|---|---|---|---|
| P(enter Q2) Brier (whole candidate universe) | **0.049** | 0.070 | 0.128 | model best |
| P(enter Q2) log loss | **0.185** | 0.368 | 0.550 | model best |
| P(open Q2) individual Brier | **0.112** | 0.179 | 0.177 | model best |
| Joint opening five: −log P(actual five) | **4.64** | 5.66 | 6.19 | model best |
| Joint opening five: top-1 hit rate | 0.150 | **0.181** | 0.038 | the "five on the floor at the Q1 buzzer" rule is sharper on top-1; the model spreads mass (entropy ≈ 3 nats) and wins on proper scores |
| Mean P assigned to the actual five | 0.076 | 0.179 | 0.017 | as above |
| Q2 minutes MAE | **1.19** | 1.38 | 1.71 | model best |
| Q2 minutes 80% interval coverage | 0.887 | — | — | intervals slightly wide |
| P(on court at halftime) Brier | 0.141 | — | — | — |

Reading: the model earns its complexity on participation, minutes and probability calibration of the opening five; it is not yet sharper than the Q1-rule on the single most likely five. That gap (and the over-wide intervals) is the first roadmap item. Rows persisted in `rotation_validation` (`GET /api/rotation/backtest?season=2025-26`).

## 9. In-game injury intelligence
Chapter 12: states separated (observed exit vs official report); with NBA-native sources only, official in-game updates come from live box status changes archived with receipt times; no diagnosis is inferred.

## 10. Injury-adjusted feature integration
Chapter 13–14 through the feature engine's context filters and the Q2 context's per-player usage features.

## 11. Database tables (additive)
`injury_report_files`, `injury_source_observations`, `player_availability_history`, `live_box_snapshots`, `live_pbp_archive`, `rotation_forecasts_asof`, `rotation_labels`, `rotation_validation`, `replay_manifests` (`availability/store.py`).

## 12. APIs and contracts
`/api/availability/{status, injury-reports/backfill|day|stop, game/{gid}/history|status, player/{pid}/history, snapshot/{gid}}`, `/api/rotation/{train, models, forecast/{gid}, labels/{gid}?reveal, backtest (POST/GET), parity/{gid}, forecasts}`, `/api/live/archive/{start, status, once/{gid}, freeze/{gid}}`, `/api/machine/v2/q2context/{gid}` + `/validate` (chapter 20).

## 13. Historical replay integrity
Tiers A/B/C/oracle/D (chapter 17); every snapshot writes a manifest; every forecast is frozen with fingerprint, tier and training cutoff.

## 14. Live/replay parity
Chapter 19; `GET /api/rotation/parity/{gid}` on the acceptance games: feature rows identical, forecasts identical, admitted event sets identical (synthetic recorded stream with 45 s latency — labelled; real archives from 2026-27 live games replace it).

## 15. Dashboard
Player → Availability & Rotation; `#/q2/<gid>` readiness view; links from History and game pages (chapter 24).

## 16. Documentation
`docs/availability/` 26 chapters + this report; README section; engineering addendum.

## 17. Seasons ingested
Injury reports: 2025-26 complete. Rotation labels / forecasts: any stored season with wallclocks (liveData 2019-20 →; ESPN seasons carry ESPN wallclocks).

## 18. Real-game end-to-end demonstration
Two 2025-26 games after the training split (Tier B, cutoff = last Q1 wallclock + 45 s, model trained through 2026-02-21): snapshot → groups → forecast → frozen → labels revealed → parity → MACHINE context valid. Outputs recorded in the engineering addendum (game ids, predicted vs actual Q2-opening fives, parity and validation results).

## 19–21. Evaluation, leakage, quality
Section 8; `tests/test_rotation_leakage.py` A–K: 11 passed; full backend suite 80 passed. Source quality: 99.4% player match; 816/816 files parsed.

## 22. Known blockers and incomplete items
stats.nba.com unreachable (no GameRotation cross-check, no daily lineups); no free timestamped starter source; historical injury backfill run only for 2025-26 in this session (job exists for 2019-20 → 2024-25); pregame status × time-to-tip calibration pending; hazard model coarse; Tier A parity demonstrated on recorded-equivalent streams until 2026-27 archives exist; in-game official updates limited to live box status changes.

## Acceptance matrix

| Subsystem | Status |
|---|---|
| Official injury-report ingestion (bitemporal, versioned, archived) | **Implemented and verified** (2025-26 complete) |
| Injury status history / as-of queries | **Implemented and verified** |
| Historical backfill 2019-20 → 2024-25 | Implemented, not yet run (job + coverage probes exist) |
| Pregame availability probability (status × time-to-tip calibration) | Partially implemented (eligibility prior + logistic participation; dedicated calibration model pending) |
| Projected / confirmed starting lineups ingestion | Blocked (no free timestamped source; stats.nba.com unreachable); live box starters archived in 2026-27 |
| Roster eligibility from prior games (time-versioned) | **Implemented and verified** (test G) |
| KnowledgeSnapshot groups A–E, tiers | **Implemented and verified** (tests A, C, D, I) |
| Q2 participation / opener / minutes models | **Implemented and verified** (beats baselines on proper scores) |
| Joint Q2-opening five distribution | Implemented and verified on log loss; **insufficiently sharp on top-1** vs Q1-rule |
| Substitution hazards + trajectories (occupancy, halftime) | Implemented but insufficiently validated (halftime Brier reported; no transition-matrix benchmark yet) |
| Walk-forward backtest per tier with baselines | **Implemented and verified** |
| Labels segregation | **Implemented and verified** (tests B, K) |
| Live archive with receipt times + Q1 freeze | Implemented, awaiting live games (2026-27 regular season) |
| Live/replay parity harness | Implemented and verified on recorded-equivalent streams (test J); real-archive parity pending |
| Q2PredictionContext + validator | **Implemented and verified** |
| In-game injury state system | Partially implemented (states and hazards; official in-game updates only from live box status) |
| Injury-adjusted feature integration | Implemented (feature-engine context filters + context usage features) |
| Dashboard (player tab, Q2 readiness, links) | **Implemented and verified** |
| Documentation (26 chapters) | **Implemented** |
| Automated retraining integration | Partially implemented (train/backtest endpoints, cutoff-eligible registry, prior-season fallback; nightly supervisor hook pending) |
