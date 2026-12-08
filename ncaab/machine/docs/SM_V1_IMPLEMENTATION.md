# Stryke Machine V1 for NCAAB: implementation document

Status as of 2026-12-03 (evening). Launch target: public page `strykemachine.com/ncaab`, 2026-12-15. Everything below is LOCAL; nothing is deployed to hz-1 or
Vercel. Snapshot branch `ncaab-sm-v1` (pushed) holds an earlier copy of `ncaab/`; the working tree is ahead of it. This file is the index: the owner spec is
`SM_V1_SPEC.md`, owners per section are in `SM_V1_ASSIGNMENTS.md`, the NBA-to-NCAAB path map is `SM_V1_MIGRATION_MAP.md`, rule/parameter differences are in
`NCAAB_VS_NBA.md`. Labels used: BUILT (runs locally, tests pass), PARTIAL, IN PROGRESS (a session is on it now), NOT STARTED, N/A (does not transfer), BLOCKED (input missing).
BUILT is not VALIDATED; no edge is claimed anywhere.

## 1. Goal and parity rule
NCAAB SM V1 must do everything the NBA SM V1 does, on college rules and college data, so the two products are one platform with two leagues. Parity means the same
capabilities and the same honesty (point-in-time, labelled status, no fabricated data), not copied NBA parameters. Anything that cannot transfer is registered as
in_development with a ticket and shown as such.

## 2. Architecture (NCAAB)
```
ESPN college PBP/box + Kalshi archive (hz-1)
  -> ncaab/stryke  (raw-first store, DuckDB, identities, availability, export)         BUILT; ESPN polled daily, live poller IN PROGRESS (files only)
  -> ncaab/rules   (NCAA 2026-27 rules engine, season-versioned)                         BUILT
  -> ncaab/machine/backend/ncaab_machine  (kernel, estimation, releases, supervisor, registry, checkpoints, replay CLI, prediction store, evaluation, API :3111)   BUILT
  -> models M1..M8  (ncaab/machine/m*/, registered via registry)                         BUILT (labelled experimental), audits IN PROGRESS
  -> live methods L1..L8 (ncaab/machine/l*/, lcommon/)                                   BUILT, 64-cell replay IN PROGRESS
  -> publisher + site pages (momentosystems-web, branch ncaab-public-page)               BUILT on fixtures, real outputs wiring IN PROGRESS
```
Same plug-in contract for every model and live method: `registry.py` (`PregameModel.predict`, `LiveAdapter.start/update`, `Observation.received_ns` is the only clock).

## 3. The three checkpoints (owner spec section 2)
Pregame (cutoff before tip, every input's latest timestamp recorded), Halftime (first reliable halftime state, no second-half information), First observed
second-half media timeout (documented same-clock convention, unavailable if not identifiable, observed vs inferred stoppage distinguished). Code:
`ncaab_machine/checkpoints.py`, `replay_cli.py`, `prediction_store.py` (originals immutable). Event-time replay and receipt-time replay are labelled separately; a
corrected archive does not establish what the live application knew. Status: BUILT and working on one real game; coverage table across all games IN PROGRESS.

## 4. Models and live methods
| Component | NCAAB status | Notes |
|---|---|---|
| M1 MACHINE core (release `ncaab-machine-mcs1/1.4.0` = 1.1.0 home/away + schedule context + trailing league scoring level; adopted 2026-12-04, see models/M1_MODEL_CARD.md) | BUILT | refit per game, train_through enforced; NCAAB-vs-NBA audit IN PROGRESS |
| M2 / M3 / M4 | BUILT (partial-history rule, `live_prior` hand-off) | cold start excludes many early-season games; M3 needs >=5 prior games |
| M5 strength model | BUILT | best Brier in the Nov comparison, not distinguishable from M1 |
| M6 / M7 / M8 | BUILT | worse than M1/M2/M4/M5 on the mature set; M8 flagged overconfident |
| L1..L8 live methods | BUILT, 64-cell replay IN PROGRESS | L1 fallback for M2..M8 and L6 on-court five (college substitution plays) pending |
| Pairing matrix M x L (64 cells) | IN PROGRESS | harness `tools/matrix_run.py`, `GET /api/matrix`; owner wants all 64 runnable; labels stay honest |

Evidence so far (`V1_MODEL_COMPARISON.md`): 1 645 finished games (Nov 1-30), cutoff tip minus 12 h. Mature common set (Nov 20-30, 498 games) Brier: M5 .188, M1 .194, M4 .198,
M2 .201, M6 .220, M7 .223, M8 .223. Against Kalshi (728 games with a quote): Kalshi alone .130 vs M1 .180 overall; indistinguishable on the 116-game mature set. No edge is claimed.

## 5. Forecast layers and research (owner spec sections 3-5)
| Item | Owner | Status |
|---|---|---|
| 3A opponent-adjusted strength and tempo (partial pooling, carry-over, snapshots) | smv1-ncaab-model | IN PROGRESS |
| 3B matchup features (TO, OREB, 2P/3P mix, foul drawing, FT trips) | smv1-ncaab-m234 | IN PROGRESS |
| 3C roster / minutes / starter-history experiment | smv1-ncaab-roster | IN PROGRESS |
| 3D context and endgame | smv1-ncaab-model | NOT STARTED |
| 4.1 pregame joint (home, away) baseline | smv1-ncaab-model | NOT STARTED |
| 4.2 direct remaining-score model | smv1-ncaab-live | PARTIAL (code added; fit/eval running) |
| 4.3 possession simulator | smv1-ncaab-possim | IN PROGRESS |
| settlement ladder (one joint path set, OT from the same paths, 31-29 fixture) | smv1-ncaab-live | BUILT (checks and fixture test pass) |
| 5 halftime totals study (slow vs cold half, FT uplift) | research session | IN PROGRESS (results JSON exists) |
| execution evaluation (63c buy / 69c sell, separate from forecasts) | smv1-ncaab-exec-live | IN PROGRESS |
| live ESPN poller (unit file only, not installed) | smv1-ncaab-exec-live | IN PROGRESS |

## 6. Validation (owner spec section 6)
Chronological train / dev / untouched test with all snapshots of a game together; baselines: simple opponent-adjusted, independent SM (no market input), Kalshi midpoint, a
separately identified SM-market blend; metrics: MAE (score/margin/total), total CRPS, Brier and log loss, interval coverage and width, game-balanced weights, game-level
resampling; breakdowns by checkpoint, season stage, roster continuity, conference, D-I/non-D-I, venue, mismatch, slow/cold half, close/blowout, bonus state, coverage and
market freshness; ablation order strength+pace -> matchup -> roster/minutes -> live pace/efficiency -> foul/FT -> endgame; protocol frozen before forward evaluation.
Status: pregame validation harness BUILT and protocol frozen (smv1-ncaab-m5678); later checkpoints wait for checkpoint snapshots and the simulator. Independent
edge-case verification (overtime, low-scoring half, foul-heavy, neutral site, missing lineups, same-clock ordering, unidentifiable timeout) is IN PROGRESS (smv1-ncaab-qa).

## 7. Application (owner spec section 7)
Full Game and Results pages for NCAAB, three checkpoints, college filters, drill-down from aggregate to replay: BUILT against synthetic fixtures (site session); wiring real
outputs IN PROGRESS. Kalshi snapshot per checkpoint where the archive has it (partial, 728 of 1 645 games in November). Injuries panel shows source and coverage
(about 4 percent of rotation absences get a pre-tip listing; shown plainly).

## 8. Parity matrix: what the NBA SM V1 has and where NCAAB stands
NBA components are the directories under `Momento-machine-v1/machine/` and `docs/v1` (read-only reference).

| NBA SM V1 capability | NBA path | NCAAB status | Gap to close |
|---|---|---|---|
| 8 models + 8 live frameworks + 64 pairings, status table | `machine/m1v1..m8`, `l5..l8`, `mcs`, `mcs2`, `docs/v1/release/COMPONENT_STATUS.md` | BUILT: `SM_V1_COMPONENT_STATUS.md/.json` generated by `backend/tools/component_status.py` from evidence files; matrix on 40 real games (2026-11-24): 52 cells RUN, 4 PARTIAL (L6 on 6 games without lineup), 8 NO_PREGAME (M3 cold start that date); max live update 2.58 s vs 105 s; 3 409 s wall, 447 MB | rerun the matrix on a later date once M3 is eligible; IMPLEMENTED != VERIFIED stays in the table |
| Pregame supervisor T-12 h + lineup reruns + publish | `machine/backend/machine/supervisor.py` | BUILT (local) | not installed on hz-1 (needs owner approval) |
| Prospective shadow collector, immutable predictions | `machine/shadow` | BUILT (local): `shadow.py` freezes pregame forecasts per (game, model) after tip, writes the hash-chained immutable `prediction_store.py` (original never overwritten, `verify()`), `python -m ncaab_machine.shadow daily`; plist `deploy/com.momento.ncaab.shadow.daily.plist` written, NOT installed | owner approval to install; the supervisor loop (runtime plist) must also run so forecasts exist |
| Market evaluation (opening / forecast time / closing, calibration, vs spread) | `machine/marketeval`, `market_eval.py` | BUILT for Kalshi: opening / at-forecast / closing benchmarks, calibration, paired day-clustered CIs, freshness (`market_quality`: missing opening/forecast/closing counts, quote ages), history 728 games (711 at-forecast, 698 closing; median age 0 min, p90 59 min) | sportsbook lines (no NCAAB feed), Kalshi for Nov 15-27 (registry gap), spreads/totals |
| In-game chain (live timeouts, per-timeout forecasts, 105 s deadline) | `machine/ingame_chain`, `ingame_replay`, `timeoutflow` | PARTIAL (live replay on reconstructed plays) | true receipt-time capture (poller IN PROGRESS), timeout-flow store |
| Ensemble / blend of models | `machine/ensemble`, `blend` | NOT STARTED | only after chronological comparison; keep raw + calibrated; pick simpler if no gain |
| Calibration + serving patch | `docs/v1/release/CALIBRATION_SERVING_PATCH.md` | PARTIAL (L8 Platt, model calibrations) | one chronological calibration layer, raw and calibrated both shown |
| Injury layer (L1-L4 roster, probabilistic output, p_plays v1-v3, recency) | `docs/v1/release/INJURY_*`, `machine/availability` | PARTIAL (participation p_plays, listing source ~4 percent) | listing coverage is the binding limit; label it |
| Lineup / rotation / starter models | `machine/lineup*`, `rotv1` | IN PROGRESS (roster session) | on-court five from college subs (L6), starter experiment |
| Path / trajectory kernels and totals ladders | `machine/pathfn`, `pathkernel`, `mktforecast*` | IN PROGRESS (ladder BUILT, simulator IN PROGRESS) | direct model + simulator + ladder in one coherent path set |
| Trade rules / signal package / demo bot | `machine/traderules`, `signal`, `demobot` | OUT OF SCOPE (research/shadow only; no live orders) | none for SM V1 |
| Props / player-level outputs | `machine/props`, `props_ens` | N/A for V1 (college feed has no player props; `not_modelled` declared) | declare; revisit if the feed supports it |
| Validation suite + audits (audit_s1, crosswalk, acceptance) | `machine/validation`, `docs/v1/release/ACCEPTANCE*.md` | PARTIAL (qa session, tests) | acceptance record and verification report |
| Results contract / API routes / UI pages | `machine/backend/machine/api.py`, `frontend/src/pages` | BUILT (API :3111, fixtures UI) | wire real outputs |
| Public site (strykemachine.com NBA pages, banner protocol) | `site/strykemachine` | BUILT (`/ncaab`, branch `ncaab-public-page`) | apply to the site after owner approval |
| Hosting on hz-1 (supervisor, publisher, feed) | `machine/ops`, hz-1 units | NOT STARTED (files only) | each hz-1 step needs owner approval |

## 9. Known limits (honest list)
- No NCAAB model has shown an edge over Kalshi; the page says experimental, no edge claimed.
- ESPN is polled daily: receipt-time replay is only possible where receipt times were recorded; historical plays carry reconstructed wallclocks.
- Cold start (fewer than 3 or 5 earlier 2026-27 games) leaves many early games without M2-M8 forecasts.
- Pre-tip college injury information is thin (about 4 percent of absences); no model gains from it yet.
- Kalshi coverage in the comparison is 44 percent of games; the hz-1 top-of-book archive holds only recent days.
- 2026-27 has about 6 weeks of games; train / dev / test windows are short, so confidence intervals are wide.

## 10. How to run (local)
Env: `NCAAB_STRYKE_DATA=~/MomentoArchive/ncaab/machine/v1`, Python via
`uv run --python 3.12 --with numpy --with pandas --with pyarrow --with scikit-learn --with duckdb --with fastapi --with httpx --with pyyaml`.
- Real slate through the supervisor: `ncaab/machine/backend/tools/e2e_slate.py --store $NCAAB_STRYKE_DATA --date 2026-12-01 --data <scratch> --n-sims 1000`
- Matrix: `ncaab/machine/backend/tools/matrix_run.py`
- Model comparison: see `V1_MODEL_COMPARISON.md` header
- Replay one game (three checkpoints): `ncaab_machine/replay_cli.py` (exact command in the completion report when the supervisor finishes it)

## 11. Open decisions for the owner
1. Apply the NCAAB page patch to the `Momento-machine-v1` working tree (it applies cleanly, `git apply --check`).
2. hz-1: NCAAB API + supervisor + publisher install, then Vercel deploy; one step at a time.
3. Daily shadow collection start date (recommended now, for a forward record).
4. Whether to install the live ESPN poller on hz-1 (files written, not installed).
