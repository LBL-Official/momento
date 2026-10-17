# STRYKE pre-MACHINE readiness — technical checkpoint (2026-10-17, interim)

Status of this document: **interim checkpoint**, written from persisted evidence only. The readiness implementation is running in a separate session (`stryke-machine-readiness`); nothing in it was paused to produce this. A final report with the same structure follows when that work completes. Every number below names its evidence file; anything not yet measured is marked **PENDING** with the exact job that establishes it.

Vocabulary used throughout (not interchangeable):

| term | meaning here |
|---|---|
| implemented | code exists and runs on real data |
| tested | covered by a pytest test that passed in the stated run |
| validated | beats a stated baseline on held-out, chronologically later data with a game-clustered CI |
| calibrated | per-bucket reliability checked (predicted vs observed within sampling error), not only the average |

---

## 1. Implementation and integration

### Git

- Branch `nba-rv-theory/v1`; HEAD `826617a` (pushed to `origin/nba-rv-theory/v1` by the forked session; 164 commits, no PR, `main` untouched).
- STRYKE commits in order: `b9ca682` Phase I · `690bda6` / `7b4f85b` Phase II (conditional models, audit, learning engine) · `aa15800` Phase II.c (2015-present archive, point-in-time replay) · `6ea3262` Phase II.d (backfill completion, six ingestion/engine defects) · `f4f6ca8` Phase III (24-feature engine, 80 tests) · `1813c71` Phase IV (availability, injury reports, predictive rotation, replay tiers, MACHINE Q2 context v1.0) · `5d9bf3e` / `826617a` (availability calibration, 11-season rotation backtest).
- **Uncommitted** (the readiness session's in-flight work in the shared checkout): new `backend/stryke/q2/` (assimilation, benchmarks, context, features, labels, paths, store, transitions) and `backend/stryke/readiness/` (ablation, acceptance, coverage, criteria, dependence, features_audit, live, manifest, parity, reconstruction, report, rotation_eval, status) — 3,940 lines; `api/readiness.py`; `frontend/src/components/Readiness.tsx`; `tests/test_machine_readiness.py`; `docs/machine_readiness/` (20 pages + README); small edits to `api/app.py`, `rotation/features.py` (`rotation-features-1.0.2`: rates rounded to 6 dp after a DuckDB parallel-sum non-determinism broke fingerprint equality), `App.tsx`, `Nav.tsx`, `PlayerDetail.tsx`, `README.md`.

### Components

| component | state |
|---|---|
| Historical archive 2015-16 → 2025-26 (liveData + ESPN), reconstruction `recon-1.0.3`, quality audit + quarantine | implemented, tested, committed |
| Point-in-time scope / cutoff bundles / Machine v1 cutoff enforcement | implemented, tested (8 leakage tests), committed |
| 24-feature engine + registry + per-feature held-out validation | implemented, tested (14), committed; 13 of 26 validated OOS |
| Injury-report archive (official PDFs 2019-10 → 2026-06) + availability snapshot (groups A–E) | implemented, tested (12 rotation-leakage tests), committed |
| Rotation engine (P(enter), joint opener, minutes, hazards, MC trajectories) + 11-season backtest | implemented, tested, backtested (committed) |
| Pregame availability calibration (status × hours) | implemented, validated on 3 held-out seasons (committed) |
| Q2 trajectory dataset + labels (`q2_path_*`, EvaluationAccess guard) | implemented, uncommitted; 14,153 summaries |
| Q2 features / benchmarks M1–M5 walk-forward (11 seasons) | implemented, run, uncommitted |
| Q2 event-transition models + evaluation | implemented, run (11 seasons), uncommitted |
| Q1 assimilation (team + player share) | implemented, uncommitted; evaluation file **PENDING** |
| Q2PredictionContext v1.1 + validator + schema endpoints | implemented, uncommitted; acceptance run **PENDING** |
| Readiness audits: coverage, reconstruction, feature audit, status, manifest | implemented and run, uncommitted |
| Rotation evaluation (readiness version), ablations (events + M7 families), dependence, parity harness, acceptance experiment, live audit | implemented, **not yet run** (evidence files absent) |
| Live 2026-27 archive (receipt-time snapshots) | implemented, exercised on synthetic streams only; 0 archived games (season starts 2026-10-20) |

### Tests

Defined in `stryke/backend/tests/`: 94 test functions — features 14, formulas 4, historical_ingest 6, leakage 8, learning 6, machine_readiness 13, models 1, phase2 7, reconstruct 11, rotation_leakage 12, shrink 5, store_and_scope 7.

Actual runs on the current tree (temp stores, 2026-10-17):

| run | tree state | result | cause of failures |
|---|---|---|---|
| full suite, 20 min 44 s | before the readiness session's `conftest.py` patch | **84 passed, 10 failed** — all ten in `test_rotation_leakage.py` (A, B, C, D, G, H, I, J, forecast_valid, L) | one cause: `Catalog Error: Table with name injury_source_observations does not exist` — the per-module store isolation (added at `aa15800`) gives each test module a fresh DuckDB file, but `availability.store` / `q2.store` / `features.store` cache a module-level "tables created" flag, so the second module to use them never re-created its tables. A fixture defect, not a model or leakage defect. |
| `test_rotation_leakage.py` + `test_machine_readiness.py`, 16 s | after the patch (fixture resets `_ready` on those modules; +6 lines, unstaged) | **25 passed** (12 + 13) | — |

Earlier persisted results: 49 passed at `aa15800`; 15 passed (leakage + store) after the completed-game rule change; the Phase III report states 80 tests at `f4f6ca8`. A full-suite run with the patched fixture is in progress in the readiness session (`/tmp/stryke-test-full2`); the readiness gate `no_leakage` stays NOT READY until a run is persisted via `POST /api/readiness/tests`. No test failure attributable to model code or leakage is known at this checkpoint.

### Parallel-session integration

Four sessions wrote the same checkout (this one, the backfill session, the forked session, the readiness session). Known effects: the forked session pushed the entire branch; the backfill session's engineering-report addendum was verified present exactly once; the readiness session owns the `:3001` API process (DuckDB single writer) and must not be restarted by others. No merge conflicts are recorded; the readiness tree is unstaged and will be committed by that session. One cross-session dependency: Phase III features filter by `Scope`, not by `game_quality`, so quarantined games can still enter descriptive player features (documented limitation, not fixed).

---

## 2. Historical data

Evidence: `~/MomentoArchive/stryke/state/readiness/coverage.json` (`coverage-1.0.0`, 2026-10-17T01:14Z), `reconstruction_quality.json` (`recon-audit-1.0.0`), `GET /api/q2/dataset`, `GET /api/availability/status`.

### Games by season (regular season; playoffs/play-in/cup rows in the file)

| season | source | expected | final | box complete | eligible reconstructed | eligible strict | quarantined |
|---|---|---|---|---|---|---|---|
| 2015-16 | ESPN | 1230 | 1229 | 1069 | 417 | 0 | 658 |
| 2016-17 | ESPN | 1230 | 1230 | 1067 | 907 | 0 | 175 |
| 2017-18 | ESPN | 1230 | 1230 | 1067 | 955 | 0 | 125 |
| 2018-19 | ESPN | 1230 | 1230 | 1230 | 1080 | 0 | 133 |
| 2019-20 | liveData (345 regular + 10 playoff from ESPN fill) | 1059 | 1059 | 1059 | 997 | 687 | 61 |
| 2020-21 | liveData | 1080 | 1080 | 1080 | 1052 | 1052 | 28 |
| 2021-22 | liveData | 1230 | 1230 | 1230 | 1174 | 1174 | 55 |
| 2022-23 | liveData | 1230 | 1230 | 1230 | 1224 | 1224 | 6 |
| 2023-24 | liveData | 1230 | 1230 | 1230 | 1222 | 1221 | 8 |
| 2024-25 | liveData | 1230 | 1230 | 1230 | 1224 | 1224 | 6 |
| 2025-26 | liveData | 1230 | 1229 | 1229 | 1226 | 1225 | 2 |

Totals audited: 14,153 final games (regular + playoffs + play-in + cup), 1,330 quarantined (five_per_side 246, oreb_not_double_counted 397, final_score_match 685, clock_monotonic 125, inactive_never_on_court 3). ESPN seasons carry 160 / 163 / 163 games (2015-16 / 16-17 / 17-18) whose ESPN box is empty — stored as NULL, never 0. Preseason is excluded from the coverage report.

### Q1-ending snapshots and Q2 trajectories

`q2_path_summary` 14,153 rows, `q2_path_events` 1,969,741, `q2_path_labels` 14,153; **12,179 games with a usable Q2 trajectory** (`ok`); `q2_features` 28,306 team-rows; `q2_forecasts` 55,915 frozen rows. Label distribution over the 12,179: Q2 total mean 55.7 (sd 8.7), Q2 margin change mean +0.5 (sd 8.2), 55.8 % of Q2s have zero lead changes. The benchmark walk-forward scored 11,183 regular-season games (quarantined and cold-start-warm-up games excluded).

### Reconstruction quality

Per-season rows in `reconstruction_quality.json` (ok / tolerance-only / quarantined, non-5v5 seconds, clock violations, bad score steps, unresolved events, minutes and stat failures). Worst: 2015-16 regular — 6.2 % fully ok, 33.9 % eligible-reconstructed, 53.5 % quarantined, mean FGM gap 6.8 per team. liveData seasons 2020-21 onward: ≥ 97 % eligible-reconstructed and strict. Tolerances: liveData minutes ≤ 0.6, stat gap ≤ 1; ESPN minutes ≤ 1.6, stat gap ≤ 3, FGM ≤ 8.

### Injury / availability coverage

Official injury-report PDFs: 5,227 files, 488,883 observations, 107,946 status changes, 2019-10-22 → 2026-06-13; games with report rows per season 1,136 / 1,171 / 1,323 / 1,320 / 1,318 / 1,321 / 1,309 (2019-20 → 2025-26), player match ≥ 99.0 %. 2015-16 → 2018-19: no official reports exist (Tier C by construction). Live box snapshots and live PBP archive: 0 (no 2026-27 game yet).

### Replay integrity tiers and exclusions

Tier A = live archive with receipt times (none yet); Tier B = official report slots by publication time + event wallclocks (2019-20 →); Tier C = no availability source (ESPN era); Oracle = diagnostic only, rejected by every validator. Excluded from every evaluation: quarantined games, games tipping at/after the cutoff, the first 30 % of a cold-start season, any artifact whose training horizon reaches the game (`summary.cutoff_violations`). No tier is called certified zero-leakage (`pit.describe().certified_zero_leakage` is False everywhere).

---

## 3. Q2 rotation model

Evidence (committed): `rotation_validation` table (311 rows), `GET /api/rotation/backtest?season=`, `docs/availability/27_implementation_report.md` §7–8. Protocol: per season, train on games before the split date, score the next 80 games (160 team-games), game-clustered bootstrap. Baselines: Q1-rule (the five on court at the Q1 buzzer; minutes ∝ Q1 minutes) and last-10 prior Q2 rates.

| season | tier | P(enter) Brier model / Q1-rule / L10 | opener Brier | −log P(actual five) model / Q1 / L10 | top-1 five model / Q1 / L10 | Q2 minutes MAE model / Q1 / L10 | 80 % cov |
|---|---|---|---|---|---|---|---|
| 2015-16 | C | 0.059 / 0.102 / 0.143 | 0.066 | 2.76 / 4.84 / 5.33 | 0.469 / 0.300 / 0.150 | 1.44 / 2.30 / 1.96 | 0.872 |
| 2017-18 | C | 0.044 / 0.106 / 0.155 | 0.059 | 2.70 / 4.19 / 5.00 | 0.500 / 0.394 / 0.181 | 1.25 / 1.98 / 1.88 | 0.890 |
| 2019-20 | B | 0.052 / 0.084 / 0.137 | 0.069 | 2.60 / 3.93 / 5.39 | 0.481 / 0.431 / 0.113 | 1.31 / 1.72 / 1.81 | 0.873 |
| 2021-22 | B | 0.047 / 0.075 / 0.142 | 0.077 | 3.13 / 4.49 / 5.73 | 0.412 / 0.350 / 0.062 | 1.30 / 1.64 / 1.91 | 0.866 |
| 2023-24 | B | 0.054 / 0.071 / 0.117 | 0.096 | 3.75 / 4.71 / 5.59 | 0.338 / 0.319 / 0.087 | 1.24 / 1.62 / 1.64 | 0.878 |
| 2024-25 | B | 0.052 / 0.064 / 0.117 | 0.101 | 4.06 / 5.70 / 5.38 | 0.212 / 0.175 / 0.087 | 1.23 / 1.56 / 1.65 | 0.872 |
| 2025-26 | B | 0.049 / 0.070 / 0.128 | 0.112 | 4.64 / 5.66 / 6.19 | 0.150 / 0.181 / 0.037 | 1.19 / 1.38 / 1.71 | 0.887 |

(All eleven seasons are in the source table.) Reading: the model beats both baselines on every proper score in all eleven seasons and on top-1 in ten of eleven (2025-26: Q1-rule 0.181 vs model 0.150). Exact-five predictability has fallen league-wide (top-1 ≈ 0.45–0.50 in 2015–2021 → 0.15 in 2025-26). Minutes 80 % intervals cover 0.87–0.89: slightly wide, i.e. not yet calibrated to nominal. Status: **implemented, tested, validated vs baselines; interval calibration not met; per-bucket participation reliability PENDING**.

PENDING (readiness version, `state/readiness/rotation_evaluation.json`, job `stryke.readiness.rotation_eval.run` / dashboard "run rotation evaluation"): top-3 / top-5 opener accuracy, participation reliability by bucket/role/report status, substitution hazard Σ predicted vs Σ realised exits per 30 s bucket, return-to-court Brier, minutes coverage by tier. Gates `rotation_chronological` and `intervals_checked` stay NOT READY until that file exists.

Pregame availability calibration (committed, `rotation_validation` rows `avail_q1_*`): P(appears in Q1 | status, hours to tip) Brier 0.0588 / 0.0539 / 0.0536 on 2023-24 / 2024-25 / 2025-26 (60,056 / 65,381 / 65,888 observations); status alone carries the information (Δ ≤ 0.0004 Brier). Reliability by status: OUT 0.1 % appear, QUESTIONABLE 0.43–0.46, PROBABLE 0.84–0.86, DOUBTFUL over-predicted (0.04 vs 0.02), AVAILABLE under-predicted in 2024-26 (0.63–0.68 vs 0.74–0.75). The snapshot's group-C prior still uses fixed multipliers (0.55 / 0.20 / 0.90), not these fitted rates — **implemented and validated, not wired in**.

---

## 4. STRYKE feature validation

Evidence: `state/readiness/feature_audit.json` (`feature-audit-1.0.0`, sample Tyrese Maxey 2025-26 as of 2026-02-01, bundle `2025-26_regular_at_2026-01-19-…`), `feature_validation` table, `docs/intelligence/17_implementation_report.md` §5, registry `backend/stryke/features/registry.py` (`GET /api/features/registry`).

Audit counts: 26 registered (24 families + 2 temporal), 24 computed on the sample (the two temporal entries have no sample task), 19 with effective-n, 17 with a quality flag, 6 with an explicit interval field, **13 validated out of sample**, 13 descriptive-only.

| family | validated OOS (task, held-out result on 2025-26, last 30 % of game dates) | descriptive / marginal / worse |
|---|---|---|
| A usage | CSS (next-shot player), URE (usage_redistribution), OEI (ending-class log loss 0.7906 vs league 0.8001, Δ −0.0095 CI [−0.0121, −0.0069], n 90,596), RSI (role_change) | UEF, USS descriptive; URE pre-period off-split did **not** beat pooled share (Δ log loss CI [−0.0005, 0.0004]) |
| B shots | xSV (make log loss 0.6355 vs surface 0.6392 training; conversion model validated in Phase II audit), CSMR, SDD (zone log loss 1.5112 vs 1.6241, Δ −0.113 CI [−0.138, −0.085], n 18,435) | SDD-drift, SGP, SSS descriptive |
| C possession | SCEV, ORRP, FGI (trip log loss 0.3353 vs 0.3420, Δ −0.0068 CI [−0.0091, −0.0044], n 20,572), TSM (0.3974 vs 0.3990, CI [−0.0029, −0.0004]), POE | ORRP marginal (Δ −0.0008, n 33,999); POE marginal (RMSE 1.1891 vs 1.1917; origin alone explains it); TACR descriptive |
| D lineups | TSMI | LIE, SCE, PSA, ORE (identities only), CPS descriptive |
| T temporal | — | decayed rates ≈ no gain for shot share at the 20-opportunity horizon (0.5282 vs 0.5284, n 4,132); change-points made next-5-game prediction worse (Δ −0.0029 CI [−0.0036, −0.0023]) and fired on 46 % of shuffled series |

Models underperforming a baseline (reported, not hidden): URE off-split, change-point flags, pregame team-PPP from starters' xPPP (RMSE 0.1269 vs league constant 0.1236, 40 games, `state/backtests/pregame-2025-26-2026-01-05-5210ee.json`), OREB logistic (EXPERIMENTAL in `docs/ACCEPTANCE_REPORT.md`), turnover likelihood (no model beats the league rate materially).

PENDING: feature-family ablations for Q2 prediction (`state/readiness/ablation-M7_full.json`, `ablation_events-<season>.json` with baselines A–E; job `stryke.readiness.ablation` / `POST /api/readiness/run/ablation`); gates `usage_chronological`, `shot_calibrated`, `duration_validated`, `ablations_done`.

Unresolved limitations: no tracking, defender distance, shot clock or touches anywhere (PBP-only forms); usage-vs-lineup within-game excess share variance not positive at n ≥ 6 shots per lineup; only 6 features expose a top-level interval.

---

## 5. Q2 basketball prediction

Evidence: `state/readiness/q2b-walkforward-20261017-012028-6514e.json` (`q2-benchmarks-1.0.0`, features `q2-features-1.0.0`, ridge λ = 1), `GET /api/readiness/benchmarks`, docs page 10. Models: M1 league mean as of date · M2 team priors · M3 last-10 · M4 strength (league + team + strength: Q2 for/against, full-game PPP, pace, previous season, home, rest) · M5 = M4 + 19 Q1 evidence variables. Protocol: train on every earlier season (2015-16 cold start: within-season expanding after a 30 % warm-up), freeze forecasts, reveal Q2, score. n = 11,183 games (regular season, eligible-reconstructed).

### Pooled, 11 seasons

| model | MAE margin | MAE total | CRPS margin | CRPS total | log score | cov80 margin | cov80 total |
|---|---|---|---|---|---|---|---|
| M1 league | 6.570 | 6.776 | 4.647 | 4.792 | −6.392 | 0.785 | 0.794 |
| M2 team | 6.505 | 6.644 | 4.596 | 4.694 | −6.361 | 0.785 | 0.790 |
| M3 last-10 | 6.547 | 6.728 | 4.626 | 4.767 | −6.384 | 0.787 | 0.789 |
| M4 strength | 6.470 | 6.714 | 4.574 | 4.741 | −6.368 | 0.785 | 0.786 |
| M5 + Q1 | 6.411 | 6.672 | 4.534 | 4.711 | −6.353 | 0.780 | 0.782 |

M5 − M1 (game-clustered CI): CRPS margin −0.113 [−0.128, −0.091]; CRPS total −0.081 [−0.103, −0.056]; MAE margin −0.159; log score +0.039; Brier P(home wins Q2) −0.0082 — all significant. By tier: CRPS margin 4.58 (Tier B, n 8,222) vs 4.40 (Tier C, n 2,961).

### Per season (M5 vs M1 CRPS margin / total; cov80 margin)

2015-16 cold start: 4.202 vs 4.169 (**not better**, n 415) / total −0.159 · 2016-17: −0.047 ns / total **+0.846 worse** (first cross-season fit) · 2017-18: −0.100 / −0.188 · 2018-19: −0.133 / −0.216 · 2019-20: −0.089 / −0.204 · 2020-21: −0.116 / −0.028 ns · 2021-22: −0.096 / −0.140 · 2022-23: −0.071 / −0.096 · 2023-24: −0.155 / −0.158 · 2024-25: −0.163 / −0.118 · 2025-26: −0.166 / −0.029 ns. cov80 margin 0.764–0.795 per season.

Status: **implemented, run, validated vs M1 pooled and in 9 of 11 seasons on margin; totals improve less and not significantly in 3 seasons; 80 % coverage inside [0.75, 0.85] (gate `q2_scoring_benchmarked` READY WITH DOCUMENTED LIMITATIONS)**. Improvements are small in absolute terms: Q2 scoring is noisy (margin-change sd 8.2).

Separate contributions: Q1 evidence = M5 − M4 (CRPS margin −0.040 pooled; per-variable carry-over weights in the assimilation file). Injuries, rotation forecasts, player usage and shot efficiency (M6 / M7) exist only on acceptance games — **PENDING** (`stryke.readiness.acceptance.run`, `POST /api/readiness/run/acceptance`; ablation-M7_full for the family deltas).

Joint distribution: ridge Gaussian per team with residual sd, joint home/away draws, PIT histograms and P(home wins Q2) reliability are in the benchmark file; dependence checks (`state/readiness/dependence.json`) **PENDING** (`stryke.readiness.dependence.run`).

Q2 event transitions (`state/readiness/transitions_evaluation.json`, `q2-transitions-1.0.0`): empirical mixes fitted on prior games, scored on 400 held-out games per season (≈ 19–20 k possessions): possession outcome by clock log loss 1.255–1.299 vs uniform 1.792 (previous-season fallback within ±0.003), rebound kind 0.968–1.033 vs 1.386, foul type 0.996–1.039 vs 1.609, turnover type 1.589–1.719 vs 1.946, every season; P(made_fg) reliability max |mean_p − obs| = 0.027. **Validated vs uniform and calibrated on the made-FG bucket; the bundle-based conditional chains are validated in the Phase II audit, not re-scored here.**

Q1 assimilation (team posterior = prior + ridge on 19 standardised Q1 surprises; player shot share): **PENDING** — `state/readiness/assimilation-*.json` absent; job `stryke.q2.assimilation.run` (`POST /api/readiness/run/assimilation`). The readiness session reports a casting defect fixed in that step and the run queued behind the benchmark.

---

## 6. Historical integrity and live parity

### Leakage tests (defined → result)

- `tests/test_leakage.py` (8): future-game mutation, future-lineup mutation, future-model rejection, season-average contamination, strict-mode exclusion, cross-season prior, lineup hindsight targets separate, same-day timestamp precision — **8 passed** (2026-10-16, after the completed-game rule change).
- `tests/test_rotation_leakage.py` (12, A–L): Q2-only participant not confirmed, future minutes only in labels, unknown bench eligibility probabilistic, future injury slot ignored, final box fields never read, future roster changes, own-game exclusion from prior Q2 history, oracle isolation, recorded-replay parity, forecast reconciled to 60, label table never joined in feature code, pregame calibration admits pre-tip slots only — **12 passed on the current tree with the patched fixture** (failed before the patch for the fixture reason in §1).
- `tests/test_machine_readiness.py` (13): no MACHINE/order code, label tables never imported by predictive code, label access requires token, Q2 features use prior dates only, benchmark standardisation fitted on training rows only, context valid + forbidden fields rejected, Q2 substitution injection never reaches the Q1 snapshot, transitions normalised, path-label consistency, corrupted game quarantined, parity attacks on a real game, correction before cutoff changes the fingerprint, status without evidence is NOT READY — **13 passed on the current tree**; gate `no_leakage` NOT READY until a run is persisted via `POST /api/readiness/tests`.

### Cutoff enforcement

Structural: `Scope(as_of, mode)` on every query; bundles keyed by cutoff with `bundle_eligible` (own cutoff ≤ T **and** last observation < T); `machine.infer` raises `CutoffViolation` (HTTP 409); rotation `eligible()` ignores later models; injury slots by publication time; `completed_game` = last event wallclock < T. Per-game proof on acceptance games (`metadata.actual_latest_observation ≤ cutoff`) **PENDING** (gate `cutoff_enforcement`).

### Future rotations as labels only

`rotation_labels` / `q2_path_labels` live in separate tables behind `EvaluationAccess`; feature code never joins them (tests K and `test_label_tables_never_imported_by_predictive_code`); forbidden-field validators on snapshot, rotation context and Q2 context (20+ keys incl. `q2_opener`, `halftime`, `first_passage_ordering`).

### Live vs replay determinism

Parity harness (`stryke.readiness.parity`): duplicates, out-of-order, late delivery, period boundary, missing box, restart determinism, re-ingestion, recorded-vs-historical — smoke on game 0022500500 passed (docs page 15); one defect found and fixed (`rotation-features-1.0.2`). Full harness file `state/readiness/parity.json` **PENDING** (`POST /api/readiness/run/parity`); cross-process restart determinism needs the next API process. Live Tier A parity cannot be exercised before 2026-10-20.

### Source timestamp limitations

Event wallclocks only (liveData `timeActual`, ESPN `wallclock`); no publication logs, no correction times; 45 s latency assumption; ESPN integer minutes and FGM gaps; injury PDFs give slot publication time (hourly, 15-min from Dec 2025); starting-lineup announcements have no archived receipt times.

### Retrospective / hindsight contamination

Oracle tier is diagnostic and rejected by validators; `retrospective=True` on the Machine is labelled. Known residual: Phase III descriptive features are scoped by cutoff but not by `game_quality`, so quarantined games can enter descriptive statistics (not predictive models). Possession entitlement at Q2 12:00 is inferred from the jump ball (p = 0.9), never read from the first Q2 event.

---

## 7. MACHINE-facing readiness

### Contract

`Q2PredictionContext` **q2-context/1.1.0**: `GET /api/q2/context/{gid}?cutoff=&features=&transitions=`, schema `GET /api/q2/context/schema`, validator `POST /api/q2/context/validate`; rotation-only v1.0 at `/api/machine/v2/q2context/{gid}`; per-player `GET /api/q2/player/{pid}/{gid}`; transitions `GET /api/q2/transitions/{gid}`; dataset `GET /api/q2/dataset`, paths/labels with `reveal=true` only. Metadata carries requested/actual cutoff, feature and model versions, training cutoffs, replay tier, limitations, `snapshot_hash`, `context_id`.

### Conditional distributions available

Rotation: P(enter Q2), joint Q2-opening five (exactly five, Σp ≤ 1), expected minutes + 80 % interval reconciled to 60, P(on court at half), exit/entry hazards per 30 s, lineup occupancy. Bundle (cutoff-eligible): P(shooter | five), terminal outcome fga/ft/tov, P(zone | player), P(make | player, zone) with sd, P(oreb | miss, zone), FT %, duration quantiles by outcome, xPPP, defensive indices. Empirical Q2: outcome mix by clock bucket, rebound kind, foul type, turnover type, possession origin. Benchmarks: frozen M1–M5 Q2 margin/total forecasts with residual sd. Assimilation: evidence vector and player share views (team posterior only when an in-process fitted model is supplied).

### Missing probability models (reported as absent, not fabricated)

Halftime-to-final win probability (prerequisite for MACHINE probability paths); OREB-conditional possession duration; player-level assimilation of minutes and efficiency (shot share only); full-population M6/M7 (rotation- and feature-augmented Q2 models); live Tier A snapshots.

### Uncalibrated or unreliable

Rotation minutes 80 % intervals (0.87–0.89 observed); group-C eligibility multipliers (fixed, fitted replacements measured but not wired); DOUBTFUL/AVAILABLE pregame statuses mis-calibrated as listed in §3; turnover likelihood; ORRP / POE marginal; change-point flags; ESPN-era inference EXPERIMENTAL (tiny early-season training windows, synthetic ids); 2015-16 cold start and 2016-17 totals worse than league baseline.

### Readiness status (from `state/readiness/status.json`, 2026-10-17T01:26Z; `readiness_manifest.json` `readiness-manifest-1.0.0`)

Overall **NOT READY** (gates: 6 READY, 3 READY WITH DOCUMENTED LIMITATIONS, 18 NOT READY, 0 BLOCKED).

| subsystem | status | what flips it |
|---|---|---|
| Data: coverage & reconstruction | READY WITH DOCUMENTED LIMITATIONS | — (ESPN era reconstructed-tier only) |
| Data: Q2 trajectory dataset & labels | READY WITH DOCUMENTED LIMITATIONS | — |
| Features: 24 families | READY WITH DOCUMENTED LIMITATIONS | more interval fields optional |
| Models: rotation engine | NOT READY | rotation_evaluation.json (participation Brier < baselines, opener top-1 ≥ Q1-rule, cov80 ∈ [0.75, 0.90]) |
| Models: usage / shot / possession bundle | NOT READY | ablation_events (E/D vs A with CI; make reliability ≤ 0.05 per bucket; duration MAE) |
| Models: Q2 event transitions | NOT READY (gate itself READY) | rolled up with the bundle gates |
| Models: Q2 benchmarks & assimilation | NOT READY | assimilation file; ablation-M7_full |
| Contract: Q2PredictionContext | NOT READY | acceptance experiment (validate on every sampled game, versioning, degraded states) |
| Integrity: leakage & replay tiers | NOT READY | persisted test run; acceptance cutoff proof |
| Integrity: live/replay parity | NOT READY | parity.json |
| Live 2026-27 | NOT READY | ≥ 1 archived game with receipt times (after 2026-10-20) |

### Remaining engineering blockers (in order)

1. Persist a full test run with the patched fixture (`POST /api/readiness/tests`) — unblocks `no_leakage`; the fixture patch itself must be committed.
2. Run rotation evaluation, event ablations, dependence, parity, acceptance experiment, live audit (each has a `POST /api/readiness/run/<name>` and a dashboard button) — unblocks 14 gates.
3. Commit the readiness tree (currently unstaged in the shared checkout).
4. Decide on the missing win-probability model and the M6/M7 full-population run (scope decisions, not defects).
5. 2026-10-20: archive the first live game and re-run parity in Tier A.

---

## Paths

| artefact | path |
|---|---|
| engineering reports | `stryke/docs/ENGINEERING_REPORT.md` (Phases I–II.d), `stryke/docs/intelligence/17_implementation_report.md` (Phase III), `stryke/docs/availability/27_implementation_report.md` (Phase IV), `stryke/docs/MACHINE_READINESS_REPORT.md` (final, to be written by the readiness session) |
| acceptance / audit | `stryke/docs/ACCEPTANCE_REPORT.md`, `stryke/docs/STATISTICAL_AUDIT.md`, `stryke/docs/HISTORICAL_REPORT.md`, `~/MomentoArchive/stryke/state/audit/*.json` |
| readiness evidence | `~/MomentoArchive/stryke/state/readiness/{status,coverage,reconstruction_quality,feature_audit,transitions_evaluation,readiness_manifest}.json`, `q2b-walkforward-20261017-012028-6514e.json`; PENDING: `rotation_evaluation.json`, `assimilation-*.json`, `ablation_events-*.json`, `ablation-M7_full.json`, `dependence.json`, `parity.json`, acceptance manifest + `evaluations.jsonl`, `tests_latest.json` |
| feature registry | `stryke/backend/stryke/features/registry.py`, `GET /api/features/registry`, `stryke/docs/intelligence/16_feature_registry.md`, methodology registry `stryke/backend/stryke/metrics/registry.py` |
| model artifacts | `~/MomentoArchive/stryke/models/bundles/<bundle_id>/`, `registry.json`, `published.json`, `registry_events.jsonl`; rotation models via `rotation.training` (`rotation_validation`, `rotation_forecasts_asof` tables in `~/MomentoArchive/stryke/stryke.duckdb`) |
| readiness manifest | `~/MomentoArchive/stryke/state/readiness/readiness_manifest.json`, `GET /api/readiness/manifest` |
| docs | `stryke/docs/machine_readiness/` (20 pages), `stryke/docs/availability/` (27), `stryke/docs/intelligence/` (17), `stryke/docs/ARCHITECTURE.md`, `stryke/README.md` |
| dashboard | `http://strike.localhost:3000/#/readiness`, `#/history/*`, `#/q2/<gid>` |
| tests | `stryke/backend/tests/` (94 functions) |
