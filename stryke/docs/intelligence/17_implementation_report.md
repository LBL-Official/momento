# 17. Implementation Report — Advanced Statistical Intelligence (2026-10-16/17)

## 1. Repository architecture inspected
`stryke/backend/stryke/{store,reconstruct,metrics,models,learning,historical,api}`, the DuckDB schema (games, team_game, player_game, segments, events, possessions, shots, ft_trips), the Phase II model bundles (usage conditional logit, selection, make, possession, defence, baselines), the learning registry, the point-in-time Scope / pit modes, the Vite frontend (PlayerDetail tabs, Court, Stat/Abbr, methodology page), and the MACHINE v1 interface. The STRYKE → MACHINE boundary is the backend contract only.

## 2. Files added or modified
Backend (new): `features/{__init__,registry,frames,stats,usage,shots,possession,lineups,temporal,discovery,validation,store,service,contract,docs}.py`, `api/features.py`, `tests/test_features.py`. Modified: `api/app.py` (one include line), `metrics/registry.py` (bridge block). Frontend (new): `components/advanced/{charts,FeatureInfo,AdvancedStats,ShotLab,AdvancedTabs2}.tsx`; modified: `components/PlayerDetail.tsx` (tab), `styles/app.css`. Docs: `docs/intelligence/` (this folder), `README.md` section.

## 3. Data ingestion adapters
No new remote adapter: `stats.nba.com` PlayByPlayV3 and every nba_api stats endpoint hang from this machine, so the authoritative event source stays the NBA liveData play-by-play (S3 mirror, 2019-20 →) with the ESPN site API normalizer for 2015-16 → 2018-19 (`espn-1.3`). Raw payloads, fetch times and engine versions are kept per game; events are keyed by `(gid, action_number)` inside the ordered reconstruction. The point-in-time frames (`features/frames.py`) add possession origin, stint age, context bands and precomputed lineup sets on top of the store.

## 4. Event, possession and lineup reconstruction
Unchanged engine `recon-1.0.2` (possession state machine, OREB continuations, free-throw trips, and-ones, 5v5 segments, inferred period openings, stints, reconciliation checks). Verified in this work: offensive-rebound continuations are not counted as possessions (test), rebound identities (live / team / dead-ball split), trips ≤ team trips, stint-age coverage ≥ 95% of possessions, origins exhaustive.

## 5. The 24 features — acceptance matrix (2025-26 regular season, production store; validation split: first 70% of game dates → last 30%)

| # | Feature | Status | Evidence |
|---|---|---|---|
| 1 | CSS | **Implemented and validated** | opportunity-exact share with beta-binomial κ from own dispersion; shot-location/ending-class validations below rely on the same shrinkage |
| 2 | URE | Implemented, awaiting validation | raw and model-adjusted deltas with bootstrap CIs computed; held-out test: pre-period off-split did **not** beat the pooled share (MAE 0.0251 vs 0.0246, Δ log loss CI [−0.0005, 0.0004]) → descriptive, never causal |
| 3 | UEF | Implemented, awaiting validation | P-spline curve, band, support flags; slope at mean usage (Maxey −0.016 xPTS per +0.10 share); no out-of-sample test of the curve yet |
| 4 | OEI | **Implemented and validated** | ending-class distribution sums to one; held-out multiclass log loss 0.7906 vs league 0.8001 (Δ −0.0095, 90% CI [−0.0121, −0.0069], n 90,596) |
| 5 | RSI | Implemented (descriptive) | JSD-based stability with bootstrap; by construction a descriptive index |
| 6 | USS | Implemented, awaiting validation | expectation from the cutoff-eligible usage model or shrunk pre-window share; calibration of the z-scores not yet measured |
| 7 | xSV | **Implemented and validated** (conversion spec via ACCEPTANCE_REPORT; quality spec by training log loss) | quality layer: ridge-IRLS on 60k training shots, log loss 0.6355 vs bare surface 0.6392; conversion model validated in the Phase II audit (make context −0.0006 [−0.0010, −0.0003] on 2024-25) |
| 8 | CSMR | Implemented, awaiting validation | expectations from the bundle trained before the cutoff; shrinkage κ = 150; no predictive test of residual persistence yet |
| 9 | SDD | **Implemented and validated** | shrunk zone mix predicts held-out zones: log loss 1.5112 vs league 1.6241 (Δ −0.113, CI [−0.138, −0.085], n 18,435) |
| 10 | SDD-Drift | Implemented (descriptive) | JSD with permutation p-values; descriptive by design |
| 11 | SGP | Implemented (observed) | kernel densities and 2-D grid; observed geometry |
| 12 | SSS | Implemented, awaiting validation | reference strata from in-scope league attempts; bootstrap CI |
| 13 | SCEV | Implemented, awaiting source coverage | points after the rebound by state; player-level n is small (credited rebounds), shrunk toward league |
| 14 | ORRP | Implemented, marginal | team shrunk rate vs league on held-out live rebounds: log loss 0.5708 vs 0.5716 (Δ −0.0008, n 33,999) → experimental |
| 15 | FGI | **Implemented and validated** | P(trip | credited ending): log loss 0.3353 vs league 0.3420 (Δ −0.0068, CI [−0.0091, −0.0044], n 20,572); bonus trips reconstructed |
| 16 | TSM | **Implemented and validated** (propensity) | P(turnover | credited ending): 0.3974 vs 0.3990 (Δ −0.0016, CI [−0.0029, −0.0004]); severity is a modelled league consequence |
| 17 | POE | Implemented, marginal | team×origin shrunk PPP RMSE 1.1891 vs team mean 1.1917 vs league 1.1920 (n 78,945); origin alone explains the gain → descriptive |
| 18 | TACR | Implemented, awaiting validation | built from validated xSV + FGI; no separate test |
| 19 | LIE | Implemented, awaiting validation | ridge with bootstrap intervals; no held-out possession-value test yet |
| 20 | TSMI | Implemented (descriptive) | on/off zone mixes with CIs |
| 21 | SCE | Implemented (descriptive) | stint-age bins and smoothed curve; observational proxy |
| 22 | PSA | Implemented (descriptive) | post-substitution windows, shrunk |
| 23 | ORE | **Implemented and validated** (identities) | synthetic tests: uniform → 1, single → 0; coverage reported |
| 24 | CPS | Implemented (descriptive) | standardized surprises with BH flags |
| 25 | Decayed rates | Implemented, horizon test run | next-20-opportunity log loss: decayed h=10 games 0.5282, season-to-date 0.5284, decayed h=5 0.5283, last-10 0.5286 (n 4,132) → recency weighting adds ≈ nothing for shot share at this horizon; season-to-date is a strong baseline |
| 26 | Change-points | Implemented, **not predictive as first configured** | BIC-penalized flags made next-5-game prediction slightly worse (Δ −0.0029, CI [−0.0036, −0.0023]) and fired on 46% of shuffled series; with the penalty raised to 2·ln N the false-positive rate fell to 12% but flagged changes still did not help (Δ −0.0036, CI [−0.0054, −0.0023], n 645) → flags are labelled hypotheses, not predictors |

Blocked (concrete reason): nothing in the 24 is blocked, but every feature that would need touches, defender distance, shot clock or tracking is implemented in its PBP-only form and says so.

## 6. Estimators and models
Beta-binomial, gamma–Poisson (population-estimated prior strength), Dirichlet, normal–normal, Jensen–Shannon, game-clustered bootstrap, closed-form exponential-decay exposure, ESS, penalized B-splines with hierarchical prior, ridge regression for lineup interactions, ridge-IRLS logistic shot-quality layer, BOCPD (gamma–Poisson), binary segmentation (binomial LR + penalty), Benjamini–Hochberg, PCA + k-means with silhouette and bootstrap ARI, kernel densities.

## 7. Historical coverage
2015-16 → 2026-27 supported; liveData from 2019-20, ESPN before. Backfill running at the time of writing (`GET /api/historical/coverage` is authoritative). Features work on any stored season; ESPN-era limitations apply (chapter 2).

## 8. Database schema
Additive tables: `feature_estimates`, `feature_validation`, `discovered_features`, `feature_bundles` (chapter 10 of ARCHITECTURE; `features/store.py`). No existing table changed.

## 9. Backend endpoints
`/api/features/definitions[/{id}]`, `/api/features/player/{pid}` (full payload, context filters), `/api/features/player/{pid}/{feature}`, `/api/features/compare`, `/api/features/team/{team}/{feature}`, `/api/features/league/{what}`, `/api/features/store`, `/api/features/validation[/run]`, `/api/features/discoveries`, `/api/features/materialize`, `/api/features/invalidate`; MACHINE v2: `/api/machine/v2/{schema,player/{pid}/{features,usage,shots,efficiency,temporal},lineup/features,team/{team}/possession,feature/{fid},provenance}`.

## 10. Player Advanced Stats UI
Nine tabs as specified (chapter 13), fourteen global controls that drive backend recomputation, insufficient-data states, info icons from the registry, JSON / CSV export, comparison player.

## 11. Automated research infrastructure
Materialize / validation / invalidate jobs; cached payloads keyed by version + scope + context; champion/challenger lifecycle reused from Phase II.

## 12. Documentation
This folder (16 chapters + report), README section, methodology page entries bridged from the registry.

## 13. MACHINE contracts
Chapter 14; contract tests in `tests/test_features.py`.

## 14. Tests
`tests/test_features.py` (14 tests) plus the existing suites — see the run log in the engineering report addendum.

## 15. Data quality
Reconciliation identities verified on real games; ESPN gaps reported, never filled.

## 16. Out-of-sample benchmarks
Section 5 table (all chronological, game-clustered bootstrap where shown).

## 17. Known limitations
No touches / passes / contests / shot clock / tracking; ESPN-era gaps; no mode certified zero-leakage; recency weighting does not beat season-to-date for shot share at a 20-opportunity horizon; change-point flags are hypotheses; URE raw splits do not predict future off-splits better than the pooled share; UEF, CSMR, SSS, TACR, LIE, USS, SCEV lack dedicated predictive tests yet.

## 18. Incomplete or blocked
Dedicated predictive tests for UEF / CSMR / SSS / TACR / LIE / USS; league UEF prior curve wiring in the payload (function exists, not called by default); materialization of all rotation players (job exists; not run for every season); PlayByPlayV3 direct adapter (blocked: endpoint unreachable from this machine).

## 19. Commit
See the engineering report addendum for the commit hash and file list.
