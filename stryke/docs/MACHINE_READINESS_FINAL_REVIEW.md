# STRYKE pre-MACHINE readiness — final report and independent review (2026-10-17)

This is the final report requested after the interim checkpoint (`MACHINE_READINESS_CHECKPOINT.md`), in the same seven
sections. The canonical engineering report is `MACHINE_READINESS_REPORT.md` (written by the readiness session from
`~/MomentoArchive/stryke/state/readiness/`). This document restates its results with sources, then adds an independent
review: claims re-checked against the raw evidence files, a fresh run of the test suite, and an independent
re-implementation of several analyses on a read-only copy of the store (`state/pre_machine/`, never used by any gate).

Vocabulary: **implemented** = runs on real data · **tested** = covered by a passing test · **validated** = beats a
stated baseline on later held-out data with a game-clustered CI · **calibrated** = per-bucket reliability within
sampling error. Nothing below is estimated; unfinished items are marked as such.

## Readiness decision

| category | status | what blocks it |
|---|---|---|
| A. Offline basketball simulation research | **READY WITH DOCUMENTED LIMITATIONS** | no hard gate fails; limitations listed in section 7 |
| B. Live 2026-27 basketball-state inference | **NOT READY** | gate `live_adapters`: 0 archived live play-by-play responses, 0 Tier-A snapshots; regular season starts 2026-10-20 |
| C. Downstream trade-price optimisation | **NOT READY (out of scope)** | needs a calibrated final-game win-probability model, Kalshi price-response and order-book history, fees / slippage / fill models, trading-path latency, first-passage optimisation, out-of-sample net profitability |

Gate counts (`status.json`, 2026-10-17T06:08Z): 19 READY, 19 READY WITH DOCUMENTED LIMITATIONS, 1 NOT READY, 0 BLOCKED.

## 1. Implementation and integration

- Branch `nba-rv-theory/v1`. STRYKE commits since the checkpoint: `202ae11` (Q2 research layer, joint event kernel,
  readiness gates, dashboard, docs) and `d5054ea` (benchmarks 1.2.0 coverage guard, kernel gates, final report).
  Not pushed. This review adds only `docs/MACHINE_READINESS_CHECKPOINT.md` and this file.
- Implemented: `q2/` (store with label guard, paths, labels 1.1, features, enrich, assimilation, transitions, kernel,
  latent, state, benchmarks M1–M7, context 1.1, wp), `readiness/` (coverage, reconstruction, contamination, feature
  audit, ablation, rotation evaluation and openers, dependence, early season, inq2, live, parity, enrichment probe,
  acceptance, criteria, status, manifest, report), `availability/targets.py`, `metrics/scope.py` quality levels,
  frontend Readiness pages, 33 docs pages in `docs/machine_readiness/`.
- Tests: readiness session `101 passed, 0 failed` (`tests_latest.json`, 06:06Z). Independent rerun on a fresh temp
  store: see the line at the end of this section.
- Parallel sessions: the readiness session and this session both received the mandate. This session's overlapping
  code (events, paths, research, winprob packages) was withdrawn from the checkout before the commit; its results are
  kept only as cross-check evidence in `state/pre_machine/`. No conflicting implementation remains in the repository.

Independent rerun of the full suite at `d5054ea` on a fresh temp store (this session, 2026-10-17): `101 passed,
1 warning in 593.91s` — matches the persisted result. The warning is an empty-slice mean in a benchmark
standardisation test fixture, not a failure.

## 2. Historical data

| quantity | value | source |
|---|---|---|
| final games audited | 14,153 (2015-16 → 2025-26) | `reconstruction_quality.json` |
| quarantined | 1,330 (five_per_side 246, oreb 397, final_score_match 685, clock 125, inactive 3) | same |
| eligible reconstructed / strict (regular 2025-26) | 1,226 / 1,225 of 1,229 | `coverage.json` |
| Q2 trajectories, quality ok | 12,179 of 14,153 | `q2_path_summary` |
| Q2 path events | 1,969,741 | `q2_path_events` |
| Q2 benchmark games scored (1.2.0) | 10,372 | `q2b-walkforward-20261017-052840-4dcb2.json` |
| injury-report PDFs / observations | 5,227 / 488,883 (2019-10 → 2026-06), player match ≥ 99.0 % | `/api/availability/status` |

ESPN seasons 2015-16 → 2018-19 are reconstructed-tier only (integer minutes, field-goal gaps, no publication times);
2015-16 regular has 658 of 1,229 games quarantined. Replay tiers: A (live receipt times, none yet), B (2019-20 on:
injury slots by publication time, events by wallclock + 45 s), C (2015-19). No tier is certified zero-leakage.

Contamination repair (features-1.1.0, `contamination.json`): excluding quarantined games changes player features by
0.4–1.3 % in 2024-25 but by up to 55 % (shot-diet FGA counts) and 18 % (ORRP) in 2015-16. 50 cutoff bundles fitted
before the repair keep their training data (median 1.0 %, max 75.6 % of their games now quarantined); new fits
exclude quarantined games per feature-specific requirement levels.

## 3. Q2 rotation model

`rotation_evaluation.json`, 200 team-games per season after each split date; baselines Q1-rule and last-10.

| season | participation Brier | top-1 model / Q1-rule | top-3 / top-5 | joint log loss model / Q1-rule | minutes MAE | minutes cov80 |
|---|---|---|---|---|---|---|
| 2023-24 | 0.0496 | 0.365 / 0.330 | 0.480 / 0.525 | 3.513 / 4.632 | 1.24 | 0.880 |
| 2024-25 | 0.0496 | 0.200 / 0.155 | 0.360 / 0.475 | 4.034 / 5.835 | 1.23 | 0.875 |
| 2025-26 | 0.0489 | 0.165 / 0.205 | 0.300 / 0.380 | 4.573 / 5.491 | 1.24 | 0.878 |
| pooled 11 seasons | 0.0494 | 0.377 / 0.316 | — | 3.254 / 4.727 | 1.27 | 0.877 |

- 2025-26 top-1 below the Q1-rule is explained by measured structure, not model ranking alone: the share of Q2
  openers equal to the Q1-buzzer five fell from 36.0 % (2019-20) to 16.5 % (2025-26). A Q1-rule mixture tuned on
  season S and applied to S+1 changed log loss by at most ±0.013 nats with mixed sign, so it was not adopted; the
  model keeps the better proper score in every season. Validated (proper scores); top-1 not improved.
- Opening-five outputs now expose `remaining_probability_mass` with a documented sampler (no silent renormalisation).
- Group-C eligibility uses fitted `P(active | not in Q1, status, played rate)` instead of fixed multipliers
  (`availability_targets.json`); for 2025-26 the Brier of `enters Q2 | not Q1` is 0.0505 vs 0.2132 with the old
  multipliers. Target definitions are kept separate (active, appears game, appears Q1, enters Q2 given not Q1, active
  given not Q1). The fitted targets are worse than the old multipliers in 2019-20 (first report season, trained on
  seasons without reports) and slightly worse on `appears_game` in 2016-19.

## 4. STRYKE feature validation

26 registry entries; 24 compute; 13 validated on a held-out task; 13 descriptive only (UEF, USS, SDD-drift, SGP, SSS,
TACR, LIE, SCE, PSA, ORE, CPS, decayed rates, change-points); 6 expose an explicit interval, 19 an effective n.
Event-level tasks vs league prior A (`ablation_events-*.json`, 2025-26): make −0.0497 [−0.0556, −0.0450], zone
−0.1274, shooter −0.0413, OREB −0.0066, foul trip −0.0022 — validated; turnover −0.0008 [−0.0019, 0.0003] — not
better than the league rate; possession duration median +0.034 s worse than the simple median — underperforms.
Family ablation of M7 on 277 games (`ablation-M7_full-20261017-055550.json`): removing all advanced families IMPROVES
margin CRPS by 0.040 [0.013, 0.067]; no advanced family shows a credible gain.

## 5. Q2 basketball prediction

Walk-forward 1.2.0 (train seasons < test season, 11 test seasons, n = 10,372):

| model | MAE margin | MAE total | CRPS margin | CRPS total | cov80 margin | Δ CRPS margin vs M5 [CI] |
|---|---|---|---|---|---|---|
| M1 league | 6.607 | 6.765 | 4.667 | 4.787 | 79.5 % | +0.102 [0.084, 0.123] |
| M4 strength | 6.514 | 6.757 | 4.600 | 4.774 | 78.8 % | +0.035 [0.023, 0.048] |
| M5 strength + Q1 | 6.461 | 6.705 | 4.565 | 4.741 | 78.2 % | — |
| M6 + lineups / injuries | 6.467 | 6.773 | 4.573 | 4.798 | 78.3 % | +0.008 [0.003, 0.014] |
| M7 + all advanced | 6.472 | 6.798 | 4.578 | 4.814 | 78.0 % | +0.013 [0.005, 0.022] |

- M5 remains the production benchmark. M6 and M7 are significantly WORSE than M5 on margin CRPS, total CRPS (+0.057,
  +0.073) and log score (−0.018, −0.023): the advanced families do not merely fail to help, they hurt.
- Q1 assimilation (`assimilation-20261017-054623.json`, tests 2024-26, n = 4,900): team posterior MAE 4.726 vs prior
  4.758, Δ −0.032 [−0.052, −0.012]; naive "Q2 = Q1" 6.708. Player-share assimilation does not beat its references.
- Ten-game launch regime (`early_season.json`): in games 10–15 (n 701) M5 margin CRPS is 4.414 vs 4.413 for M4
  under the cross-season protocol (4.412 vs 4.411 frozen at launch) — no Q1 gain right after launch; monthly refits
  help slightly (M5 −0.0069 [−0.0110, −0.0027] vs cross-season only).
- Interval coverage near 78 % at nominal 80 % for margin, 77–78 % for totals: slightly narrow, not recalibrated.

## 6. Historical integrity and live parity

- Tests: leakage suites pass (section 1). Acceptance run `acc-20261017-054635-e7f8f`, 280 games: 0 cutoff violations,
  0 invalid transition sets, 0 invalid Q2PredictionContext, 0 contexts without version metadata.
- Future rotations are labels only (EvaluationAccess guard, forbidden-field validators, import-graph tests).
- Parity: 6 games, all tests pass, but recorded streams are synthetic (store wallclock + 45 s); 0 live games archived.
- In-Q2 states at Q2 10:00 … 0:30: 1,500 states, 0 with post-cutoff events (`inq2.json`).
- Latency: the 45 s is an assumption. At a 45 s lag the in-quarter score differs from the zero-lag state in 69.2 %
  of states and lineups in 23.3 % (`inq2.json`). Independent check (`state/pre_machine/latency_sensitivity.json`):
  the Q1→Q2 wall-clock gap has a 1st percentile of 166 s, so any lag ≤ 90 s leaves the Q2 12:00 snapshot unaffected.

## 7. MACHINE-facing readiness

Interfaces: `GET /api/q2/context/{gid}` (q2-context/1.1.0, typed schema, validator, forbidden future fields, exact
fives, minutes = 60, remaining lineup mass), `GET /api/q2/kernel/{gid}` (joint P(next event class, game-clock
elapsed | state) with structural zeros and censoring), `GET /api/q2/transitions/{gid}`, `GET /api/q2/state/{gid}`.
Event kernel vs league-phase table: −0.21 nats per event in 2025-26 [−0.210, −0.199]; timing miscalibrated in 2020-21
(PIT first decile 1,285 vs ~2,500 expected).

Missing for MACHINE: a calibrated final-game win-probability model (dataset and contract prepared, `wp_states` /
`wp_labels`); live receipt-time data; a distributional possession-duration score.

## Independent review findings (not reflected in the canonical report's statuses)

1. **M6/M7 understated.** The report says advanced families "do not significantly improve" Q2 scoring; the raw file
   shows they are significantly worse than M5 on margin CRPS, total CRPS and log score.
2. **Two post-hoc changes after test results were seen.** Benchmarks 1.2.0 (drop columns with < 30 % training
   coverage, clip at 6 sd) was introduced after M7's CRPS blew up in run 1.1.0 (margin 5.244, total 6.34). The kernel
   gates were re-scoped to start in 2021-22. Both are disclosed in commit `d5054ea`; the M5 conclusion survives the
   first change (M7 still loses after the fix), but out-of-sample claims for M6/M7 and the kernel gate now carry
   that caveat.
3. **Minutes intervals not recalibrated and miscalibrated by role.** Pooled cov80 0.877 hides 0.944–0.949 for unused
   bench players (too wide), 0.82–0.86 for Q1 starters and 0.78–0.80 for rotation players (2023-26). The gate passes
   because its accepted band is [0.75, 0.90].
4. **Substitution hazards under-predict exits.** Players with expected exits ≤ 0.25 realise 7.7–9.6 times the
   predicted exits (e.g. 81 vs 8 in 2025-26); total exits are under-predicted by 5–16 % in most seasons.
5. **AVAILABLE / DOUBTFUL reliability not reported for the new targets.** `availability_targets.json` reports
   reliability by probability bucket only; the status-level table exists only for the earlier pregame calibration.
6. **Uncertainty interface partial.** Still 6 of 26 features expose an interval; forecast spread of M5 barely changes
   across the season (independent check: predicted margin sd 7.76 → 7.72 from games 1–9 to 51+).
7. **Cold-start season.** Under 1.2.0, 2015-16 M5 margin CRPS is 4.871 vs M1 4.394 (it was 4.202 vs 4.169 under
   1.0.0); the cold-start tier is worse than the league constant.

Independent replications that agree with the canonical results (`state/pre_machine/`): no momentum beyond possession
origin (previous-outcome terms add −0.00001 [−0.00011, 0.00008] once origin is in the baseline); within-team possession
permutation shows only a slightly longer largest run (8.55 vs 8.34); home/away Q2 residual correlation 0.02;
pointwise 90 % M5 bands cover 29 % of whole paths, a max-statistic band covers 90.5 % of 2025-26 paths; NBA tracking /
hustle endpoints time out from this machine. A play-level parametric competing-risks timing model beats a stratified
context hazard table on the untouched 2024-25 and 2025-26 Q2 plays by 0.020 and 0.026 nats per play — a candidate
comparison for the canonical backoff kernel.

## Paths

| artefact | path |
|---|---|
| canonical report | `stryke/docs/MACHINE_READINESS_REPORT.md` |
| readiness evidence | `~/MomentoArchive/stryke/state/readiness/` (status, manifest, benchmarks, rotation, kernel, latent, inq2, early season, acceptance, tests_latest) |
| manifest | `~/MomentoArchive/stryke/state/readiness/readiness_manifest.json`, `GET /api/readiness/manifest` |
| feature registry | `stryke/backend/stryke/features/registry.py`, `GET /api/features/registry` |
| model artifacts | `~/MomentoArchive/stryke/models/` (bundles, rotation models, `availability/targets_<season>.json`) |
| docs | `stryke/docs/machine_readiness/` (33 pages) |
| independent cross-check | `~/MomentoArchive/stryke/state/pre_machine/` (README.json explains provenance) |

## Addendum (2026-10-20): resolution of the review findings

The findings above were taken up by the follow-up session "STRYKE: fix open readiness review findings"
(commits `6d4993c`, `0387bf2` on `claude/bold-aryabhata-fd9fb2`, both contained in the integration branch
`claude/stoic-chaplygin-203b16`). Checked against `docs/MACHINE_READINESS_REPORT.md` on that branch:

| finding | status | evidence |
|---|---|---|
| 1. M6/M7 understated | resolved | report and gate now state M6/M7 are significantly worse than M5 on margin CRPS, total CRPS and log score |
| 2. post-hoc changes | resolved (disclosed) | new "Post-hoc analysis decisions" section; under the original all-season criterion the joint-kernel and timing gates fail, and this is stated |
| 3. minutes intervals by role | resolved | rotation-1.1.0 hurdle intervals from Q1-role residual tables fitted on earlier seasons only; pooled 2016-26 PIT-80 0.811 starters, 0.805 rotation, 0.796 unused bench (before 0.841 / 0.785 / 0.711); unused-bench coverage 0.951 is judged against the model's own content 0.953 because the 0-minute atom lies inside the interval |
| 4. substitution exits | corrected and resolved | the 7.7–9.6x ratio quoted in this review came from a population selected on the outcome (players who realised a Q2 entry); over all candidate players the rotation-1.0.0 hazard was off by 0.86–1.15 by season, and hazard-2.0.0 (exact exposure, Q1-role / carry-over / clock cells) gives 0.92–1.00; residual issues: unused-bench ratios 0.64–1.33 in six seasons and a [0.90, 1.10] band set after the prototype was seen |
| 5. AVAILABLE / DOUBTFUL reliability | resolved (reported) | availability-targets-1.1.0 reports reliability by status for every target; P(active given not in Q1) for AVAILABLE is fitted 0.838 vs observed 0.899 with a material gap in 6 of 7 seasons, near zero from 2022-23 (+0.004 [−0.008, +0.016]); a candidate fix was tested and not adopted |

Independent test run (2026-10-20): the integration branch head `f640b9c` in a detached throwaway checkout, fresh temp
store: `226 passed, 4 warnings in 3568s` (deprecation and empty-slice warnings only).

Still open after the follow-up: only 6 of 26 features expose an explicit interval; live inference remains NOT READY until
2026-27 receipt-time games are archived; the evaluation protocol `machine-historical-eval-protocol-1.0.0` makes every
historical result exploratory and names 2026-27 games from 2026-10-20 (first read at >= 200 eligible finals) as the
first independent test.
