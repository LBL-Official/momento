# 27. Implementation Report and Acceptance Matrix (2026-10-16/17)

## 1. Repository discovery
Audited: `sources/livedata.py` (S3 mirror), ESPN normalizer, reconstruction engine (`recon-1.0.3` after the backfill session's bump), store schema, point-in-time Scope / pit modes, the Phase II lineup engine and rotation learning, the feature engine (Phase III), the live poller, the methodology registry, the History replay UI, test coverage. Probed: stats.nba.com endpoints (PlayByPlayV3, boxscoretraditionalv3 period filters, GameRotation, daily lineups) — all unreachable from this machine; official injury-report PDFs — reachable 2019-11 → present; liveData box fields — present.

## 2. Architecture changes
New packages `stryke/availability/` and `stryke/rotation/`, `stryke/live/archive.py`, `api/rotation.py` (one include line in `api/app.py`), frontend `components/advanced/Rotation.tsx` (+ PlayerDetail tab, `#/q2/<gid>` route, links from History and game pages), docs `docs/availability/`, tests `tests/test_rotation_leakage.py`. No existing table changed; nine additive tables (section 11).

## 3. Injury source adapters and actual coverage
Official NBA injury-report PDFs: 2025-26 backfilled end to end — **816 files over 204 dates (2025-10-21 → 2026-06-13), 84,171 rows, 1,309 games with rows, player match 99.4%, 5,477 NOT-YET-SUBMITTED team rows kept as such**, 17,756 event-sourced status changes. Historical seasons 2019-20 → 2024-25: backfilled by the follow-up session — 5227 files and 488883 rows in total across 2019-20 → 2025-26, player match 99.0–100% per season (chapter 15 table). 2015-16 → 2018-19: no reports exist (Tier C by construction).

## 4. Historical availability source matrix
Chapter 15.

## 5. Lineup ingestion
Projected / confirmed starter streams designed (chapter 4); no free permitted source with timestamps exists; live box `starter` flags are archived with receipt times in 2026-27; pregame projections come from the Phase II lineup engine; Q1 starters are observed at the Q2 cutoff.

## 6. Availability probability model
Group-C eligibility prior (prior appearances × report status), P(enter Q2 | X) logistic; separation of active / starts / plays / minutes (chapter 7). The dedicated pregame calibration (chapter 22) — **P(appears in Q1 | latest official report status, hours to tip)** — was fitted and scored walk-forward on the backfilled Tier B seasons (`rotation_validation` rows `avail_q1_brier` / `avail_q1_logloss`, `GET /api/rotation/calibration/pregame?season=…`):

| Test season | Fit seasons | Observations / games | Brier status × hours | Brier status only | Log loss status × hours | Log loss status only |
|---|---|---|---|---|---|---|
| 2023-24 | 2019-20 → 2022-23 | 60,056 / 1,221 | 0.0588 [0.0570, 0.0607] | 0.0592 [0.0573, 0.0611] | 0.1722 [0.1668, 0.1776] | 0.1734 [0.1678, 0.1789] |
| 2024-25 | 2019-20 → 2023-24 | 65,381 / 1,221 | 0.0539 [0.0516, 0.0557] | 0.0538 [0.0515, 0.0557] | 0.1601 [0.1537, 0.1650] | 0.1606 [0.1542, 0.1657] |
| 2025-26 | 2019-20 → 2024-25 | 65,888 / 1,228 | 0.0536 [0.0516, 0.0556] | 0.0539 [0.0518, 0.0558] | 0.1579 [0.1517, 0.1636] | 0.1590 [0.1527, 0.1649] |

Reliability by status (n · mean predicted / observed Q1 appearance rate; status × hours model):

| Test season | OUT | DOUBTFUL | QUESTIONABLE | PROBABLE | AVAILABLE |
|---|---|---|---|---|---|
| 2023-24 | 43,170 · 0.003 / 0.001 | 1,134 · 0.053 / 0.017 | 9,494 · 0.470 / 0.437 | 2,969 · 0.834 / 0.849 | 3,289 · 0.634 / 0.627 |
| 2024-25 | 47,747 · 0.002 / 0.001 | 1,274 · 0.044 / 0.024 | 9,341 · 0.460 / 0.427 | 3,611 · 0.837 / 0.857 | 3,408 · 0.632 / 0.744 |
| 2025-26 | 47,585 · 0.002 / 0.000 | 1,945 · 0.041 / 0.015 | 8,815 · 0.454 / 0.458 | 2,873 · 0.843 / 0.837 | 4,670 · 0.676 / 0.748 |

Reading: the official status carries essentially all of the information — the status × hours table improves on status-only by at most 0.0004 Brier and the 90% game-clustered intervals overlap completely in every season (in 2024-25 status-only is nominally better on Brier). OUT is near-deterministic (0.05–0.1% of OUT listings appear in Q1), DOUBTFUL is over-predicted (≈4–5% predicted, 1.5–2.4% observed), QUESTIONABLE sits at 0.43–0.46 in every season and bucket, PROBABLE at 0.84–0.86, and AVAILABLE is under-predicted in 2024-25 and 2025-26 (0.63–0.68 predicted vs 0.74–0.75 observed) because the 2019-23 fit seasons listed more "available" players who then did not dress. Hours to tip therefore stays a reported dimension (it is still needed to know *which* slot is the latest before the cutoff), not a predictive one. The snapshot's group-C eligibility prior (`availability/snapshot.py: _eligibility_prior`) still scales the prior-appearance rate by fixed multipliers (questionable 0.55, doubtful 0.20, probable 0.90); the fitted status-only rates above (questionable ≈ 0.45, doubtful ≈ 0.04, probable ≈ 0.84 appearance in Q1) are the measured replacement candidates and have not been wired in. The 2015-16 → 2018-19 seasons have no official PDFs and are not calibrated (Tier C).

## 7–8. Rotation and Q2-opening models
Chapter 9–11. Walk-forward backtests, one per season (train on games before the split date, 80 later games = 160 team-games each, game-clustered bootstrap intervals in `rotation_validation`), reported by replay tier — Tier B where official injury reports exist (2019-20 →), Tier C for the ESPN-era seasons:

| Season | Tier | Split | P(enter) Brier model / Q1-rule / last-10 | Opener Brier model / Q1 / L10 | −log P(actual five) model / Q1 / L10 | Top-1 five model / Q1 / L10 | Q2 minutes MAE model / Q1 / L10 | 80% cov | Halftime Brier |
|---|---|---|---|---|---|---|---|---|---|
| 2015-16 | C | 2016-02-24 | **0.059** / 0.102 / 0.143 | **0.066** / 0.132 / 0.146 | **2.76** / 4.84 / 5.33 | 0.469 / 0.300 / 0.150 | **1.44** / 2.30 / 1.96 | 0.872 | 0.152 |
| 2016-17 | C | 2017-02-23 | **0.063** / 0.123 / 0.172 | **0.063** / 0.111 / 0.167 | **2.76** / 4.41 / 5.72 | 0.444 / 0.362 / 0.075 | **1.45** / 2.09 / 2.07 | 0.867 | 0.151 |
| 2017-18 | C | 2018-02-13 | **0.044** / 0.106 / 0.155 | **0.059** / 0.103 / 0.142 | **2.70** / 4.19 / 5.00 | 0.500 / 0.394 / 0.181 | **1.25** / 1.98 / 1.88 | 0.890 | 0.146 |
| 2018-19 | C | 2019-02-12 | **0.051** / 0.131 / 0.181 | **0.073** / 0.113 / 0.163 | **2.95** / 4.41 / 5.96 | 0.400 / 0.356 / 0.069 | **1.24** / 1.65 / 2.00 | 0.880 | 0.134 |
| 2019-20 | B | 2020-02-06 | **0.052** / 0.084 / 0.137 | **0.069** / 0.118 / 0.172 | **2.60** / 3.93 / 5.39 | 0.481 / 0.431 / 0.113 | **1.31** / 1.72 / 1.81 | 0.873 | 0.153 |
| 2020-21 | B | 2021-04-05 | **0.042** / 0.063 / 0.133 | **0.072** / 0.112 / 0.154 | **2.79** / 4.06 / 5.58 | 0.500 / 0.412 / 0.100 | **1.18** / 1.69 / 1.77 | 0.878 | 0.141 |
| 2021-22 | B | 2022-02-13 | **0.047** / 0.075 / 0.142 | **0.077** / 0.122 / 0.159 | **3.13** / 4.49 / 5.73 | 0.412 / 0.350 / 0.062 | **1.30** / 1.64 / 1.91 | 0.866 | 0.147 |
| 2022-23 | B | 2023-02-12 | **0.053** / 0.082 / 0.152 | **0.078** / 0.120 / 0.170 | **3.23** / 4.49 / 5.81 | 0.381 / 0.350 / 0.062 | **1.31** / 1.61 / 1.94 | 0.877 | 0.150 |
| 2023-24 | B | 2024-02-25 | **0.054** / 0.071 / 0.117 | **0.096** / 0.140 / 0.153 | **3.75** / 4.71 / 5.59 | 0.338 / 0.319 / 0.087 | **1.24** / 1.62 / 1.64 | 0.878 | 0.140 |
| 2024-25 | B | 2025-02-23 | **0.052** / 0.064 / 0.117 | **0.101** / 0.176 / 0.149 | **4.06** / 5.70 / 5.38 | 0.212 / 0.175 / 0.087 | **1.23** / 1.56 / 1.65 | 0.872 | 0.141 |
| 2025-26 | B | 2026-02-21 | **0.049** / 0.070 / 0.128 | **0.112** / 0.179 / 0.177 | **4.64** / 5.66 / 6.19 | 0.150 / 0.181 / 0.037 | **1.19** / 1.38 / 1.71 | 0.887 | 0.140 |

Reading: the model beats the Q1-rule and last-10 baselines on every proper score (participation Brier / log loss, opener Brier, joint opening-five log loss, minutes MAE) in all eleven seasons, and on top-1 opening five in ten of eleven; only 2025-26 has the Q1-rule slightly ahead on top-1 (0.181 vs 0.150). Q2 openers have become far less predictable league-wide: top-1 ≈ 0.45–0.50 in 2015–2021, 0.21 in 2024-25, 0.15 in 2025-26 — a league trend, visible in every method. 80% minutes intervals cover 0.87–0.89 (slightly wide). Rows: `GET /api/rotation/backtest?season=…`.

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
stats.nba.com unreachable (no GameRotation cross-check, no daily lineups); no free timestamped starter source; pregame status × hours calibration adds nothing measurable over status alone (section 6); hazard model coarse; Tier A parity demonstrated on recorded-equivalent streams until 2026-27 archives exist; in-game official updates limited to live box status changes.

## Acceptance matrix

| Subsystem | Status |
|---|---|
| Official injury-report ingestion (bitemporal, versioned, archived) | **Implemented and verified** (2025-26 complete) |
| Injury status history / as-of queries | **Implemented and verified** |
| Historical backfill 2019-20 → 2024-25 | **Implemented and verified** (chapter 15 table) |
| Pregame availability probability (status × time-to-tip calibration) | **Implemented and verified** on three held-out seasons (section 6); the hours dimension is not predictive beyond status |
| Projected / confirmed starting lineups ingestion | Blocked (no free timestamped source; stats.nba.com unreachable); live box starters archived in 2026-27 |
| Roster eligibility from prior games (time-versioned) | **Implemented and verified** (test G) |
| KnowledgeSnapshot groups A–E, tiers | **Implemented and verified** (tests A, C, D, I) |
| Q2 participation / opener / minutes models | **Implemented and verified** (beats baselines on proper scores in all 11 seasons) |
| Joint Q2-opening five distribution | **Implemented and verified** (log loss best in all seasons; top-1 best in 10 of 11, behind the Q1-rule only in 2025-26) |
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
