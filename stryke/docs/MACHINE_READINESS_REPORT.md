# STRYKE pre-MACHINE readiness — final engineering report

Generated 2026-10-17T06:08+00:00 by `stryke.readiness.report` from `/Users/user/MomentoArchive/stryke/state/readiness`; branch `nba-rv-theory/v1`, HEAD `202ae11` at generation time (the commit that adds this report is reported by the session). Machine-readable twin: `state/readiness/readiness_manifest.json` (`GET /api/readiness/manifest`). Vocabulary, never collapsed: **Implemented** (code runs on real data) · **Validated** (beats a stated baseline on chronologically later held-out data with a game-clustered CI) · **Calibrated** (per-bucket reliability within sampling error) · **Experimentally promising** · **Incomplete** · **Blocked**.

## Readiness decision (summary)

| category | status | reason |
|---|---|---|
| Offline basketball simulation research | **READY WITH DOCUMENTED LIMITATIONS** | ESPN seasons 2015-19 are reconstructed-tier only (integer minutes, FGM gaps); 1330 quarantined games excluded; no replay mode is certified zero-leakage: historical feeds carry event wallclocks, not publication logs; recorded streams are synthetic (store wallclocks + 45 s) until 2026-27 live archives exist |
| Live 2026-27 basketball inference | **NOT READY** | live_adapters: 0 archived live PBP responses; 0 tier-A snapshots |
| Downstream market / trading modelling | **NOT READY** | outside STRYKE's scope by mandate; requires: calibrated dynamic final-game win-probability model (dataset prepared, model is a MACHINE prerequisite); Kalshi price-response model and executable quote / order-book history; fees, slippage and fill-probability models; latency model of the trading path; first-passage trade optimisation and risk constraints; out-of-sample net profitability evidence |

## A. Implementation inventory

- Branch `nba-rv-theory/v1`; STRYKE history: .
- Implemented in this phase (packages): `q2/` — store (EvaluationAccess label guard), paths, labels (1.1: first passage, multiscale), features (point-in-time Q2 12:00 frame), enrich (rotation + bundle families, offline read-only workers), assimilation, transitions, kernel (joint competing-risks event kernel with semi-Markov timing), latent (dependence tests), state (continuous in-Q2 state), benchmarks (M1–M7, Q1 ladder, ρ=0 variant, phases), context (Q2PredictionContext 1.1), wp (win-probability preparation); `readiness/` — coverage, reconstruction, contamination, features_audit, ablation, rotation_eval, rotation_openers, dependence, early_season, inq2, live, parity, enrichment_probe, acceptance, criteria, status, manifest, report; `availability/targets.py`; `metrics/scope.py` quality levels; `rotation/model.py` remaining probability mass + opener mixture hook; API `/api/readiness/*`, `/api/q2/*`; frontend `Readiness.tsx`, `ReadinessExtra.tsx`, player **Q2 12:00** tab; docs `docs/machine_readiness/` (33 files).
- Schema additions (DuckDB, additive): `game_quality`, `q2_path_events`, `q2_path_summary`, `q2_path_labels`, `q2_features`, `q2_forecasts`, `q2_evaluation`, `wp_states`, `wp_labels`. Model artifacts: retrained rotation models (11, same split dates; registry rebuilt), `models/availability/targets_<season>.json`.
- Tests: `101 passed, 1 warning in 624.65s (0:10:24)` (2026-10-17T06:06:45+00:00).

## B. Dataset quality

| season | comp | expected | final | gap | PBP ok | box ok | lineups ok | score ok | ESPN | strict | recon | quarantined |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2015-16 | playoffs | 86 | 86 | 0 | 86 | 86 | 86 | 82 | 86 | 0 | 70 | 16 |
| 2015-16 | regular | 1230 | 1229 | 1 | 1229 | 1069 | 1226 | 643 | 1229 | 0 | 417 | 658 |
| 2016-17 | playoffs | 79 | 79 | 0 | 79 | 74 | 78 | 76 | 79 | 0 | 65 | 9 |
| 2016-17 | regular | 1230 | 1230 | 0 | 1230 | 1067 | 1225 | 1196 | 1230 | 0 | 907 | 175 |
| 2017-18 | playoffs | 82 | 82 | 0 | 82 | 73 | 73 | 80 | 82 | 0 | 63 | 11 |
| 2017-18 | regular | 1230 | 1230 | 0 | 1229 | 1067 | 1168 | 1209 | 1230 | 0 | 955 | 125 |
| 2018-19 | playoffs | 82 | 82 | 0 | 82 | 82 | 70 | 81 | 82 | 0 | 69 | 13 |
| 2018-19 | regular | 1230 | 1230 | 0 | 1230 | 1230 | 1120 | 1201 | 1230 | 0 | 1080 | 133 |
| 2019-20 | playoffs | 83 | 83 | 0 | 83 | 83 | 73 | 81 | 10 | 59 | 69 | 14 |
| 2019-20 | regular | 1059 | 1059 | 0 | 1059 | 1059 | 1026 | 1056 | 345 | 687 | 997 | 61 |
| 2020-21 | playin | 6 | 6 | 0 | 6 | 6 | 6 | 6 | 0 | 5 | 5 | 1 |
| 2020-21 | playoffs | 85 | 85 | 0 | 85 | 85 | 85 | 85 | 0 | 83 | 83 | 2 |
| 2020-21 | regular | 1080 | 1080 | 0 | 1080 | 1080 | 1080 | 1080 | 0 | 1052 | 1052 | 28 |
| 2021-22 | playin | 6 | 6 | 0 | 6 | 6 | 6 | 6 | 0 | 5 | 5 | 1 |
| 2021-22 | playoffs | 87 | 87 | 0 | 87 | 87 | 87 | 87 | 0 | 84 | 84 | 3 |
| 2021-22 | regular | 1230 | 1230 | 0 | 1230 | 1230 | 1230 | 1230 | 0 | 1174 | 1174 | 55 |
| 2022-23 | playin | 6 | 6 | 0 | 6 | 6 | 6 | 6 | 0 | 5 | 5 | 1 |
| 2022-23 | playoffs | 84 | 84 | 0 | 84 | 84 | 84 | 84 | 0 | 84 | 84 | 0 |
| 2022-23 | regular | 1230 | 1230 | 0 | 1230 | 1230 | 1230 | 1230 | 0 | 1224 | 1224 | 6 |
| 2023-24 | cup | 1 | 1 | 0 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 |
| 2023-24 | playin | 6 | 6 | 0 | 6 | 6 | 6 | 6 | 0 | 5 | 5 | 1 |
| 2023-24 | playoffs | 82 | 82 | 0 | 82 | 82 | 82 | 82 | 0 | 82 | 82 | 0 |
| 2023-24 | regular | 1230 | 1230 | 0 | 1230 | 1230 | 1230 | 1230 | 1 | 1221 | 1222 | 8 |
| 2024-25 | cup | 1 | 1 | 0 | 1 | 1 | 1 | 1 | 0 | 1 | 1 | 0 |
| 2024-25 | playin | 6 | 6 | 0 | 6 | 6 | 6 | 6 | 0 | 6 | 6 | 0 |
| 2024-25 | playoffs | 84 | 84 | 0 | 84 | 84 | 84 | 84 | 0 | 83 | 83 | 1 |
| 2024-25 | regular | 1230 | 1230 | 0 | 1230 | 1230 | 1229 | 1230 | 0 | 1224 | 1224 | 6 |
| 2025-26 | playoffs | — | 80 | — | 80 | 80 | 80 | 80 | 0 | 80 | 80 | 0 |
| 2025-26 | regular | 1230 | 1229 | 1 | 1229 | 1229 | 1229 | 1229 | 0 | 1225 | 1226 | 2 |

Reconstruction audit: 14153 games, 1330 quarantined ({'five_per_side': 246, 'oreb_not_double_counted': 397, 'final_score_match': 685, 'clock_monotonic': 125, 'inactive_never_on_court': 3}); tolerances {'livedata': {'min': 0.6, 'stat': 1, 'fgm': 1}, 'espn': {'min': 1.6, 'stat': 3, 'fgm': 8}}.

Q2 research tables: {'q2_path_events': 1969741, 'q2_path_summary': 14153, 'q2_path_labels': 14153, 'q2_features': 28306, 'q2_forecasts': 268064, 'q2_evaluation': 630}.

Injury source: official NBA injury-report PDFs from 2019-11 (Tier B, slot publication time); 2015-16 → 2018-19 Tier C. Replay tiers per game in the acceptance records; no mode is certified zero-leakage.

Contamination repair (features-1.1.0) — relative change of player features when quarantined games are excluded (sample players with the most quarantined minutes):

| season | quarantined share | css | oei | fgi | orrp | csmr | sdd FGA |
|---|---|---|---|---|---|---|---|
| 2015-16 | 53.5% | 2.3% (max 4.4%) | 2.8% (max 7.9%) | 13.3% (max 27.1%) | 18.2% (max 49.0%) | — (max —) | 55.2% (max 64.8%) |
| 2018-19 | 10.8% | 2.3% (max 5.9%) | 2.5% (max 5.5%) | 4.3% (max 7.9%) | 5.1% (max 10.3%) | — (max —) | 14.4% (max 29.0%) |
| 2019-20 | 5.8% | 1.2% (max 3.5%) | 1.4% (max 2.6%) | 4.6% (max 18.1%) | 3.6% (max 9.8%) | — (max —) | 1.6% (max 3.9%) |
| 2024-25 | 0.5% | 0.4% (max 1.3%) | 0.5% (max 1.1%) | 0.6% (max 2.3%) | 1.3% (max 1.8%) | 0.0% (max 0.0%) | 0.0% (max 0.0%) |

50 cutoff bundles fitted before the repair: median 1.0% of their training games are now quarantined (max 75.6%); future fits exclude them, existing bundles keep their training data and carry this share.

## C. Advanced features (26-entry registry)

24/26 compute on the sample; 19 expose effective n / exposure; 6 expose an interval; 17 carry a quality flag; 13 have a held-out task; descriptive research only: uef, uss, sdd_drift, sgp, sss, tacr, lie, sce, psa, ore, cps, decayed_rate, changepoint.

| # | feature | family | computes | uncertainty | eff n | quality | held-out task | class |
|---|---|---|---|---|---|---|---|---|
| 1 | Conditional Shot Share (`css`) | A | ✓ | ✓ | ✓ | ✓ | horizon_selection / next_shot_player | Validated (task) |
| 2 | Usage Redistribution Elasticity (`ure`) | A | ✓ | — | — | ✓ | usage_redistribution | Validated (task) |
| 3 | Usage–Efficiency Frontier (`uef`) | A | ✓ | ✓ | ✓ | ✓ | descriptive (no held-out task) | Descriptive research |
| 4 | Offensive Event Intensity (`oei`) | A | ✓ | — | ✓ | ✓ | fga_distribution | Validated (task) |
| 5 | Role Stability Index (`rsi`) | A | ✓ | — | — | — | role_change | Validated (task) |
| 6 | Usage Surprise Score (`uss`) | A | ✓ | — | — | — | descriptive (surprise score) | Descriptive research |
| 7 | Expected Shot Value (`xsv`) | B | ✓ | — | ✓ | ✓ | shot_make (bundle make model) | Validated (task) |
| 8 | Contextual Shot-Making Residual (`csmr`) | B | ✓ | ✓ | ✓ | ✓ | shot_make residual | Validated (task) |
| 9 | Shot-Diet Distribution (`sdd`) | B | ✓ | — | ✓ | ✓ | shot_location | Validated (task) |
| 10 | Shot-Diet Drift (`sdd_drift`) | B | ✓ | — | ✓ | — | descriptive | Descriptive research |
| 11 | Shot Geometry Preference (`sgp`) | B | ✓ | — | ✓ | ✓ | descriptive (geometry) | Descriptive research |
| 12 | Shot Selection Surplus (`sss`) | B | ✓ | — | ✓ | ✓ | descriptive | Descriptive research |
| 13 | Second-Chance Expected Value (`scev`) | C | ✓ | — | ✓ | ✓ | team_possession (OREB continuation) | Validated (task) |
| 14 | Offensive Rebound Recovery Probability (`orrp`) | C | ✓ | — | — | ✓ | rebound_recovery | Validated (task) |
| 15 | Foul-Generation Intensity (`fgi`) | C | ✓ | — | ✓ | ✓ | foul_trip | Validated (task) |
| 16 | Turnover Severity Mix (`tsm`) | C | ✓ | — | — | ✓ | turnover | Validated (task) |
| 17 | Possession-Origin Efficiency (`poe`) | C | ✓ | — | ✓ | ✓ | team_possession | Validated (task) |
| 18 | Tempo-Adjusted Creation Rate (`tacr`) | C | ✓ | — | ✓ | ✓ | descriptive | Descriptive research |
| 19 | Lineup Interaction Effect (`lie`) | D | ✓ | ✓ | ✓ | — | descriptive (ridge on/off; no held-out task) | Descriptive research |
| 20 | Teammate Shot-Mix Influence (`tsmi`) | D | ✓ | — | ✓ | ✓ | usage_redistribution | Validated (task) |
| 21 | Stint-Conditioned Efficiency (`sce`) | D | ✓ | ✓ | ✓ | ✓ | descriptive | Descriptive research |
| 22 | Post-Substitution Adaptation (`psa`) | D | ✓ | ✓ | ✓ | — | descriptive | Descriptive research |
| 23 | Offensive Role Entropy (`ore`) | D | ✓ | — | ✓ | — | descriptive (entropy) | Descriptive research |
| 24 | Conditional Performance Surprise (`cps`) | D | ✓ | — | ✓ | — | descriptive | Descriptive research |
| 25 | Recency-weighted event intensity (`decayed_rate`) | T | ✗ | — | — | — | none | Incomplete |
| 26 | Role change-point detection (`changepoint`) | T | ✗ | — | — | — | none | Incomplete |

Whether a family improves forecasts is decided by section G (ablations), not by its presence in the registry.

## D. Rotation models

| season | team-games | participation Brier | top-1 model / Q1-rule / last-10 | top-3 / top-5 | joint log loss model / Q1-rule | minutes MAE | cov80 | occupancy err min | return-to-court Brier | exits pred / real |
|---|---|---|---|---|---|---|---|---|---|---|
| 2015-16 | 200 | 0.0584 | 0.475 / 0.300 / 0.155 | 0.580 / 0.625 | 2.682 / 4.838 | 1.43 | 0.871 | 13.5 | 0.055 | 1111 / 1150.0 |
| 2016-17 | 200 | 0.0557 | 0.450 / 0.350 / 0.080 | 0.565 / 0.610 | 2.861 / 4.493 | 1.36 | 0.870 | 13.8 | 0.053 | 1096 / 1202.0 |
| 2017-18 | 200 | 0.0432 | 0.450 / 0.370 / 0.150 | 0.595 / 0.660 | 2.716 / 4.356 | 1.18 | 0.893 | 13.3 | 0.037 | 1302 / 1175.0 |
| 2018-19 | 200 | 0.0494 | 0.360 / 0.295 / 0.065 | 0.505 / 0.575 | 3.313 / 4.863 | 1.18 | 0.882 | 13.7 | 0.042 | 1292 / 1195.0 |
| 2019-20 | 200 | 0.0491 | 0.465 / 0.435 / 0.115 | 0.615 / 0.670 | 2.714 / 3.907 | 1.26 | 0.874 | 13.7 | 0.047 | 1229 / 1257.0 |
| 2020-21 | 200 | 0.0420 | 0.470 / 0.380 / 0.095 | 0.565 / 0.605 | 2.975 / 4.287 | 1.17 | 0.877 | 13.8 | 0.030 | 1108 / 1294.0 |
| 2021-22 | 200 | 0.0453 | 0.380 / 0.320 / 0.070 | 0.505 / 0.595 | 3.169 / 4.697 | 1.29 | 0.870 | 13.8 | 0.035 | 1114 / 1311.0 |
| 2022-23 | 200 | 0.0523 | 0.365 / 0.335 / 0.075 | 0.540 / 0.590 | 3.240 / 4.597 | 1.35 | 0.874 | 13.8 | 0.033 | 1094 / 1296.0 |
| 2023-24 | 200 | 0.0496 | 0.365 / 0.330 / 0.090 | 0.480 / 0.525 | 3.513 / 4.632 | 1.24 | 0.880 | 14.0 | 0.043 | 1090 / 1296.0 |
| 2024-25 | 200 | 0.0496 | 0.200 / 0.155 / 0.080 | 0.360 / 0.475 | 4.034 / 5.835 | 1.23 | 0.875 | 14.4 | 0.039 | 1130 / 1370.0 |
| 2025-26 | 200 | 0.0489 | 0.165 / 0.205 / 0.050 | 0.300 / 0.380 | 4.573 / 5.491 | 1.24 | 0.878 | 14.2 | 0.043 | 1242 / 1438.0 |

Pooled: {"participation_brier": 0.0493964384614557, "minutes_mae": 1.2679387704524827, "minutes_cov80": 0.8768087977088054, "opener_top1_model": 0.3768181818181819, "opener_top1_q1_rule": 0.3159090909090909, "opener_logloss_model": 3.2536330228663517, "opener_logloss_q1_rule": 4.72701307433844, "return_to_court_brier": 0.04150373048254322}

Opening-five investigation — continuity (share of Q2 openers equal to the Q1-buzzer five, all games): 2015-16 21.0%, 2016-17 25.2%, 2017-18 27.8%, 2018-19 30.2%, 2019-20 36.0%, 2020-21 34.2%, 2021-22 33.1%, 2022-23 28.3%, 2023-24 25.4%, 2024-25 18.9%, 2025-26 16.5%. Decision on the Q1-rule mixture: out-of-sample log-loss gains of the Q1-rule mixture are within ±0.013 nats and of mixed sign (2017-18 −0.013, 2020-21 −0.012, 2025-26 +0.009); the pure rotation model stays in production. Joint opening-five outputs now expose `remaining_probability_mass` and a documented sampler for it.

Target-specific availability (Brier fitted vs legacy fixed multipliers, held-out season):

| season | active | appears game | appears Q1 | enters Q2 \| not Q1 | active \| not Q1 |
|---|---|---|---|---|---|
| 2016-17 | 0.1063 / 0.1078 | 0.1501 / 0.1477 | 0.1592 / 0.1817 | 0.1144 / 0.3152 | 0.2361 / 0.2700 |
| 2017-18 | 0.0967 / 0.0994 | 0.1605 / 0.1585 | 0.1647 / 0.1893 | 0.1040 / 0.3307 | 0.2355 / 0.2631 |
| 2018-19 | 0.0973 / 0.1006 | 0.1694 / 0.1686 | 0.1641 / 0.1919 | 0.0925 / 0.3520 | 0.2442 / 0.2793 |
| 2019-20 | 0.1771 / 0.1350 | 0.2492 / 0.1468 | 0.2526 / 0.1545 | 0.0615 / 0.2284 | 0.2463 / 0.2416 |
| 2020-21 | 0.0502 / 0.1670 | 0.1087 / 0.1585 | 0.1191 / 0.1649 | 0.0534 / 0.2243 | 0.1171 / 0.2677 |
| 2021-22 | 0.0299 / 0.1611 | 0.1049 / 0.1596 | 0.1143 / 0.1662 | 0.0451 / 0.2223 | 0.0621 / 0.2475 |
| 2022-23 | 0.0274 / 0.1649 | 0.0995 / 0.1535 | 0.1099 / 0.1573 | 0.0555 / 0.2168 | 0.0579 / 0.2635 |
| 2023-24 | 0.0461 / 0.1620 | 0.1006 / 0.1493 | 0.1057 / 0.1511 | 0.0478 / 0.1971 | 0.0892 / 0.2494 |
| 2024-25 | 0.0426 / 0.1663 | 0.0959 / 0.1548 | 0.1091 / 0.1599 | 0.0475 / 0.2069 | 0.0851 / 0.2503 |
| 2025-26 | 0.0457 / 0.1573 | 0.0961 / 0.1539 | 0.1136 / 0.1634 | 0.0505 / 0.2132 | 0.0916 / 0.2339 |
| 2026-27 | — | — | — | — | — |

The fitted `P(active | not in Q1, status, played rate)` replaced the fixed multipliers as the group-C eligibility prior (snapshot-1.1.0); rotation models were retrained with it.

## E. Event models

| season | test events | anomalies | selection (depth, α) | joint log score indep. / league phase / selected | Δ selected vs league [CI] | class log loss | timing CRPS s | timing MAE s | PIT deciles |
|---|---|---|---|---|---|---|---|---|---|
| 2018-19 | 25661 | 0.41% | {'depth': 4, 'alpha': 100.0} | 2.978 / 3.081 / 2.759 | -0.3220 [-0.3293, -0.3150] | 1.281 | 1.81 | 3.18 | 2567 2402 2467 2430 2382 2348 2383 2735 2772 2821 |
| 2019-20 | 25882 | 4.19% | {'depth': 4, 'alpha': 100.0} | 3.107 / 3.054 / 2.898 | -0.1562 [-0.1711, -0.1401] | 1.394 | 1.88 | 3.06 | 2229 2414 2519 2471 2522 2398 2468 2471 2477 2578 |
| 2020-21 | 25035 | 0.10% | {'depth': 2, 'alpha': 100.0} | 2.955 / 2.876 / 2.698 | -0.1772 [-0.1825, -0.1717] | 1.307 | 1.72 | 2.79 | 1285 2324 2639 2647 2711 2584 2625 2657 2584 2704 |
| 2021-22 | 25210 | 0.14% | {'depth': 4, 'alpha': 100.0} | 2.948 / 2.858 / 2.656 | -0.2016 [-0.2081, -0.1935] | 1.281 | 1.75 | 2.84 | 2386 2369 2385 2395 2542 2370 2462 2546 2554 2915 |
| 2022-23 | 25175 | 0.16% | {'depth': 4, 'alpha': 100.0} | 2.946 / 2.857 / 2.641 | -0.2158 [-0.2216, -0.2109] | 1.282 | 1.73 | 2.81 | 2525 2376 2400 2406 2515 2458 2414 2527 2582 2682 |
| 2023-24 | 25103 | 0.10% | {'depth': 4, 'alpha': 100.0} | 2.930 / 2.845 / 2.617 | -0.2279 [-0.2331, -0.2221] | 1.280 | 1.69 | 2.75 | 2329 2445 2564 2465 2485 2473 2564 2496 2512 2496 |
| 2024-25 | 25210 | 0.15% | {'depth': 4, 'alpha': 100.0} | 2.937 / 2.863 / 2.648 | -0.2146 [-0.2214, -0.2074] | 1.278 | 1.75 | 2.86 | 2573 2486 2466 2541 2515 2495 2421 2356 2530 2538 |
| 2025-26 | 25694 | 0.39% | {'depth': 4, 'alpha': 100.0} | 2.930 / 2.849 / 2.643 | -0.2057 [-0.2104, -0.1990] | 1.289 | 1.72 | 2.78 | 2582 2483 2502 2503 2535 2470 2541 2562 2582 2584 |

Team effect (online, shrunk): Δ vs no team effect = 0.00042 nats (latest season). Possession duration (life table): pooled log loss 2.330, MAE 8.38 s; origin log loss 2.188, MAE 7.71 s; origin_clock_margin log loss 2.183, MAE 7.70 s. Time between a team's scores: pooled log loss 2.025; clock log loss 2.033.

Conditional event models vs baselines A–E (held-out games after a chronological split; Δ log loss vs league prior A, CI excluding 0 marked ✓):

| season | task | n | A | D (player+lineup) | E (STRYKE) | Δ E vs A |
|---|---|---|---|---|---|---|
| 2023-24 | make | 10675 | 0.691 | 0.682 | 0.640 | -0.0504 [-0.0557, -0.0440] ✓ |
| 2023-24 | zone | 10675 | 1.609 | 1.477 | 1.475 | -0.1334 [-0.1459, -0.1217] ✓ |
| 2023-24 | shooter | 11704 | 1.609 | 1.566 | 1.561 | -0.0487 [-0.0548, -0.0443] ✓ |
| 2023-24 | turnover | 11704 | 0.393 | 0.393 | 0.392 | -0.0008 [-0.0017, 0.0003] |
| 2023-24 | foul_trip | 11704 | 0.293 | 0.293 | 0.291 | -0.0026 [-0.0043, -0.0010] ✓ |
| 2023-24 | oreb | 5069 | 0.591 | 0.590 | 0.583 | -0.0075 [-0.0090, -0.0060] ✓ |
| 2023-24 | duration | 10869 | 7.882 | 7.882 | 7.923 | 0.0411 [0.0314, 0.0498] |
| 2024-25 | make | 10789 | 0.691 | 0.679 | 0.637 | -0.0537 [-0.0581, -0.0477] ✓ |
| 2024-25 | zone | 10789 | 1.593 | 1.463 | 1.462 | -0.1318 [-0.1450, -0.1228] ✓ |
| 2024-25 | shooter | 11844 | 1.609 | 1.574 | 1.574 | -0.0355 [-0.0426, -0.0296] ✓ |
| 2024-25 | turnover | 11844 | 0.405 | 0.406 | 0.405 | -0.0002 [-0.0014, 0.0010] |
| 2024-25 | foul_trip | 11844 | 0.305 | 0.307 | 0.304 | -0.0013 [-0.0033, 0.0006] |
| 2024-25 | duration | 10946 | 7.912 | 7.915 | 7.951 | 0.0396 [0.0332, 0.0468] |
| 2024-25 | oreb | 4988 | 0.607 | 0.607 | 0.598 | -0.0094 [-0.0112, -0.0073] ✓ |
| 2025-26 | make | 10757 | 0.690 | 0.680 | 0.641 | -0.0497 [-0.0556, -0.0450] ✓ |
| 2025-26 | zone | 10757 | 1.597 | 1.473 | 1.469 | -0.1274 [-0.1364, -0.1172] ✓ |
| 2025-26 | shooter | 11826 | 1.609 | 1.572 | 1.568 | -0.0413 [-0.0467, -0.0365] ✓ |
| 2025-26 | turnover | 11826 | 0.407 | 0.407 | 0.406 | -0.0008 [-0.0019, 0.0003] |
| 2025-26 | foul_trip | 11826 | 0.315 | 0.314 | 0.313 | -0.0022 [-0.0031, -0.0011] ✓ |
| 2025-26 | oreb | 5007 | 0.611 | 0.610 | 0.604 | -0.0066 [-0.0080, -0.0051] ✓ |
| 2025-26 | duration | 10930 | 7.746 | 7.741 | 7.780 | 0.0343 [0.0265, 0.0415] |

Q2 empirical mixes (held-out log loss model / uniform / previous season): 2015-16: possession_outcome_by_clock 1.290/1.792/0.000, rebound_kind_after_miss 0.996/1.386/0.000, foul_type 0.997/1.609/0.000, turnover_type 1.640/1.946/0.000; 2016-17: possession_outcome_by_clock 1.273/1.792/1.277, rebound_kind_after_miss 0.989/1.386/0.989, foul_type 1.008/1.609/1.009, turnover_type 1.642/1.946/1.660; 2017-18: possession_outcome_by_clock 1.257/1.792/1.257, rebound_kind_after_miss 0.981/1.386/0.981, foul_type 1.010/1.609/1.012, turnover_type 1.662/1.946/1.660; 2018-19: possession_outcome_by_clock 1.255/1.792/1.256, rebound_kind_after_miss 0.977/1.386/0.977, foul_type 1.015/1.609/1.014, turnover_type 1.632/1.946/1.634; 2019-20: possession_outcome_by_clock 1.282/1.792/1.280, rebound_kind_after_miss 1.001/1.386/1.001, foul_type 1.039/1.609/1.039, turnover_type 1.719/1.946/1.666; 2020-21: possession_outcome_by_clock 1.274/1.792/1.277, rebound_kind_after_miss 0.969/1.386/0.969, foul_type 1.026/1.609/1.029, turnover_type 1.629/1.946/1.657; 2021-22: possession_outcome_by_clock 1.281/1.792/1.281, rebound_kind_after_miss 0.983/1.386/0.983, foul_type 1.027/1.609/1.025, turnover_type 1.650/1.946/1.650; 2022-23: possession_outcome_by_clock 1.273/1.792/1.273, rebound_kind_after_miss 0.984/1.386/0.984, foul_type 1.023/1.609/1.029, turnover_type 1.685/1.946/1.688; 2023-24: possession_outcome_by_clock 1.258/1.792/1.258, rebound_kind_after_miss 0.968/1.386/0.968, foul_type 1.035/1.609/1.034, turnover_type 1.629/1.946/1.632; 2024-25: possession_outcome_by_clock 1.272/1.792/1.272, rebound_kind_after_miss 1.001/1.386/1.001, foul_type 0.997/1.609/0.999, turnover_type 1.614/1.946/1.621; 2025-26: possession_outcome_by_clock 1.299/1.792/1.301, rebound_kind_after_miss 1.033/1.386/1.034, foul_type 0.996/1.609/0.996, turnover_type 1.589/1.946/1.588.

## F. Q2 scoring models (M1–M7)

Walk-forward run `q2b-walkforward-20261017-052840-4dcb2` (q2-benchmarks-1.2.0): every model trained on earlier seasons only, λ fixed; test seasons 2015-16, 2016-17, 2017-18, 2018-19, 2019-20, 2020-21, 2021-22, 2022-23, 2023-24, 2024-25, 2025-26.

| model | n | MAE margin | MAE total | CRPS margin | CRPS total | log score | cov80 margin | cov80 total | Brier P(home wins Q2) | Δ CRPS margin vs M1 | Δ CRPS margin vs M5 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M1_league | 10372 | 6.607 | 6.765 | 4.667 | 4.787 | -6.396 | 79.5% | 79.8% | 0.2504 | — | 0.1020 [0.0837, 0.1233] |
| M2_team | 10372 | 6.546 | 6.634 | 4.621 | 4.690 | -6.366 | 78.8% | 79.2% | 0.2471 | -0.0459 [-0.0612, -0.0336] | 0.0561 [0.0417, 0.0698] |
| M3_last10 | 10372 | 6.588 | 6.692 | 4.649 | 4.746 | -6.385 | 79.1% | 79.1% | 0.2492 | -0.0178 [-0.0320, -0.0080] | 0.0842 [0.0661, 0.0984] |
| M4_strength | 10372 | 6.514 | 6.757 | 4.600 | 4.774 | -6.381 | 78.8% | 78.4% | 0.2455 | -0.0674 [-0.0846, -0.0524] | 0.0346 [0.0226, 0.0475] |
| M4b_score | 10372 | 6.475 | 6.723 | 4.574 | 4.750 | -6.371 | 78.8% | 78.4% | 0.2438 | -0.0930 [-0.1100, -0.0789] | 0.0090 [0.0000, 0.0188] |
| M4c_box | 10372 | 6.487 | 6.689 | 4.585 | 4.730 | -6.369 | 78.5% | 78.2% | 0.2445 | -0.0824 [-0.1010, -0.0671] | 0.0196 [0.0120, 0.0283] |
| M5_q1 | 10372 | 6.461 | 6.705 | 4.565 | 4.741 | -6.368 | 78.2% | 77.8% | 0.2430 | -0.1020 [-0.1233, -0.0837] | — |
| M6_lineup_injury | 10372 | 6.467 | 6.773 | 4.573 | 4.798 | -6.386 | 78.3% | 77.0% | 0.2431 | -0.0940 [-0.1159, -0.0731] | 0.0080 [0.0033, 0.0144] |
| M7_full | 10372 | 6.472 | 6.798 | 4.578 | 4.814 | -6.391 | 78.0% | 76.8% | 0.2436 | -0.0895 [-0.1126, -0.0685] | 0.0125 [0.0052, 0.0215] |
| M5_q1_rho0 | 10372 | 6.461 | 6.705 | 4.564 | 4.742 | -6.369 | 78.7% | 77.4% | 0.2429 | -0.1027 [-0.1241, -0.0845] | -0.0007 [-0.0011, -0.0004] |

Per season (CRPS margin): 2015-16: M1_league 4.394, M5_q1 4.871, M6_lineup_injury 5.030, M7_full 5.091; 2016-17: M1_league 4.456, M5_q1 4.556, M6_lineup_injury 4.628, M7_full 4.641; 2017-18: M1_league 4.416, M5_q1 4.324, M6_lineup_injury 4.339, M7_full 4.342; 2018-19: M1_league 4.666, M5_q1 4.534, M6_lineup_injury 4.530, M7_full 4.527; 2019-20: M1_league 4.492, M5_q1 4.409, M6_lineup_injury 4.408, M7_full 4.408; 2020-21: M1_league 4.757, M5_q1 4.630, M6_lineup_injury 4.622, M7_full 4.639; 2021-22: M1_league 4.592, M5_q1 4.495, M6_lineup_injury 4.503, M7_full 4.517; 2022-23: M1_league 4.585, M5_q1 4.514, M6_lineup_injury 4.509, M7_full 4.508; 2023-24: M1_league 4.879, M5_q1 4.719, M6_lineup_injury 4.727, M7_full 4.731; 2024-25: M1_league 4.685, M5_q1 4.530, M6_lineup_injury 4.533, M7_full 4.524; 2025-26: M1_league 4.928, M5_q1 4.764, M6_lineup_injury 4.771, M7_full 4.773.

By season phase (CRPS margin; n): M5_q1: 0_9 4.546 (1303), 10_15 4.431 (778), 16_30 4.591 (1957), 31_50 4.550 (2604), 51_plus 4.597 (3730); M7_full: 0_9 4.572 (1303), 10_15 4.454 (778), 16_30 4.607 (1957), 31_50 4.554 (2604), 51_plus 4.606 (3730).

Production Q2 scoring benchmark: advanced families do not significantly improve Q2 scoring over M5; M5 stays the production benchmark and advanced features remain research inputs.

Ten-game launch regime (games on or after the date every team has 10 games):

| protocol / model | CRPS margin | CRPS total | cov80 margin | cov80 total | 10-15 | 16-30 | 31-50 | 51+ |
|---|---|---|---|---|---|---|---|---|
| cross_season_only|M4_strength | 4.603 | 4.771 | 79.1% | 78.5% | 4.413 (701) | 4.615 (1957) | 4.573 (2571) | 4.657 (3573) |
| cross_season_only|M5_q1 | 4.567 | 4.733 | 78.6% | 78.4% | 4.414 (701) | 4.601 (1957) | 4.543 (2571) | 4.597 (3573) |
| cross_season_only|M7_full | 4.571 | 4.812 | 78.4% | 77.2% | 4.423 (701) | 4.618 (1957) | 4.549 (2571) | 4.591 (3573) |
| frozen_at_launch|M4_strength | 4.601 | 4.665 | 79.1% | 79.5% | 4.411 (701) | 4.611 (1957) | 4.568 (2571) | 4.659 (3573) |
| frozen_at_launch|M5_q1 | 4.563 | 4.659 | 78.6% | 79.2% | 4.412 (701) | 4.601 (1957) | 4.534 (2571) | 4.596 (3573) |
| frozen_at_launch|M7_full | 4.566 | 4.666 | 78.5% | 78.7% | 4.429 (701) | 4.616 (1957) | 4.536 (2571) | 4.589 (3573) |
| monthly_refit|M4_strength | 4.599 | 4.656 | 79.2% | 79.7% | 4.411 (701) | 4.611 (1957) | 4.566 (2571) | 4.655 (3573) |
| monthly_refit|M5_q1 | 4.560 | 4.640 | 78.7% | 79.5% | 4.412 (701) | 4.601 (1957) | 4.536 (2571) | 4.586 (3573) |
| monthly_refit|M7_full | 4.563 | 4.643 | 78.6% | 79.1% | 4.429 (701) | 4.616 (1957) | 4.538 (2571) | 4.580 (3573) |

Launch dates: 2016-17 2016-11-16, 2017-18 2017-11-10, 2018-19 2018-11-08, 2019-20 2019-11-15, 2020-21 2021-01-14, 2021-22 2021-11-10, 2022-23 2022-11-09, 2023-24 2023-11-17, 2024-25 2024-11-13, 2025-26 2025-11-12. Monthly refit vs cross-season: M4_strength -0.0036 [-0.0071, -0.0001], M5_q1 -0.0069 [-0.0110, -0.0027], M7_full -0.0079 [-0.0142, -0.0012].

Q1 assimilation (team, train 2019-20, 2020-21, 2021-22, 2022-23, 2023-24 → test 2024-25, 2025-26): prior MAE 4.758 → posterior 4.726, naive Q2 = Q1 6.708; Δ -0.032 [-0.052, -0.012]; Q1 scoring persistence slope -0.002. Player share k = 160.0: posterior does not beat both references. The ladder pregame → +score → +Q1 box → full assimilation → +rotations → +advanced is M4 → M4b → M4c → M5 → M6 → M7 in the table above.

## G. Feature ablations

Family ablation of M7_full on 277 games (Δ when the family is removed; positive = the family adds value; game-clustered CI):

| family removed | Δ CRPS margin | Δ CRPS total | Δ MAE margin | Δ log score |
|---|---|---|---|---|
| team | 0.0164 [-0.0056, 0.0406] | 0.0635 [0.0329, 0.0890] | 0.0125 [-0.0254, 0.0497] | -0.0180 [-0.0262, -0.0104] |
| strength | 0.0247 [-0.0081, 0.0568] | -0.0534 [-0.0892, -0.0129] | 0.0374 [-0.0206, 0.0886] | 0.0078 [-0.0023, 0.0182] |
| q1 | -0.0375 [-0.1006, 0.0263] | -0.0359 [-0.1055, 0.0263] | -0.0250 [-0.1415, 0.1000] | 0.0201 [0.0006, 0.0398] |
| injury | -0.0020 [-0.0087, 0.0028] | -0.0005 [-0.0170, 0.0158] | 0.0003 [-0.0123, 0.0097] | 0.0008 [-0.0028, 0.0046] |
| rotation | 0.0151 [-0.0123, 0.0380] | -0.0128 [-0.0400, 0.0170] | 0.0367 [-0.0093, 0.0776] | -0.0005 [-0.0084, 0.0091] |
| lineup | 0.0009 [-0.0070, 0.0070] | 0.0012 [-0.0049, 0.0067] | 0.0010 [-0.0129, 0.0117] | -0.0007 [-0.0023, 0.0016] |
| usage | -0.0066 [-0.0141, 0.0010] | -0.0105 [-0.0243, 0.0042] | -0.0075 [-0.0221, 0.0073] | 0.0033 [-0.0001, 0.0063] |
| shot | -0.0123 [-0.0253, 0.0008] | -0.0143 [-0.0355, 0.0041] | -0.0100 [-0.0315, 0.0110] | 0.0056 [0.0010, 0.0101] |
| efficiency | -0.0157 [-0.0353, 0.0042] | -0.0386 [-0.0711, -0.0118] | -0.0270 [-0.0595, 0.0071] | 0.0115 [0.0047, 0.0192] |
| temporal | -0.0029 [-0.0109, 0.0077] | 0.0119 [0.0028, 0.0209] | -0.0068 [-0.0222, 0.0099] | -0.0022 [-0.0056, 0.0004] |
| all_advanced | -0.0399 [-0.0668, -0.0134] | -0.0303 [-0.0704, 0.0091] | -0.0521 [-0.1020, 0.0014] | 0.0144 [0.0042, 0.0252] |

M7_full vs M5: 0.0397 [0.0018, 0.0852] (CRPS margin); vs M4: 0.0835 [0.0054, 0.1717].

## H. Path-fidelity readiness

Q2 path labels (q2-labels-1.1.0) over 12179 quality-ok games: Q2 total mean 55.7 (sd 8.7); margin-change sd 8.2; P(no lead change) 55.8%; P(largest run ≥ 8) 57.2%; P(path visits both +5 and −5) 15.4%; threshold hit rates {"+3": 0.746, "-3": 0.714, "+5": 0.58, "-5": 0.536, "+8": 0.367, "-8": 0.322, "+10": 0.254, "-10": 0.217, "+12": 0.17, "-12": 0.136, "+15": 0.08, "-15": 0.063}.

Dependence: overdispersion (latent game effect better?) 2022-23 False (dispersion ratio 0.974), 2023-24 False (dispersion ratio 0.987), 2024-25 False (dispersion ratio 1.000), 2025-26 False (dispersion ratio 1.000); serial dependence beyond origin 2022-23 -0.00002 [-0.00006, 0.00003], 2023-24 -0.00002 [-0.00007, 0.00002], 2024-25 0.00001 [-0.00004, 0.00006], 2025-26 -0.00002 [-0.00007, 0.00004].

Permutation null **scoring_order** (1500 games): largest_run observed 8.41 vs null 10.03 (observed below the null); longest_drought_s observed 161.67 vs null 171.83 (observed below the null); margin_changes_sign observed 2.78 vs null 2.66 (consistent with the null); excursion_range observed 12.60 vs null 14.53 (observed below the null); time_to_first_5 observed 236.29 vs null 193.48 (observed exceeds the null).

Permutation null **possession_values** (1500 games): largest_run observed 8.41 vs null 8.28 (observed exceeds the null); longest_drought_s observed 161.67 vs null 172.43 (observed below the null); margin_changes_sign observed 2.78 vs null 2.88 (consistent with the null); excursion_range observed 12.60 vs null 12.51 (consistent with the null); time_to_first_5 observed 236.29 vs null 252.27 (observed below the null).

Dependence checks: home_away_q2_scoring -0.002 [-0.031, 0.024]; attempts_vs_efficiency -0.190 [-0.207, -0.174]; usage_vs_lineup_composition -0.017 [-0.017, -0.017]; oreb_vs_possession_duration 0.143 [0.140, 0.147]; q1_fouls_vs_q2_minutes -0.153 [-0.170, -0.139]; q2_substitutions_vs_q2_points -0.073 [-0.092, -0.055].

Multiscale bands: pointwise 80% coverage by minute [0.749, 0.754, 0.76, 0.767, 0.775, 0.767, 0.772, 0.768, 0.781, 0.78, 0.785, 0.782]; whole-path coverage of those pointwise bands 28.9%; calibrated simultaneous multiplier k = 2.15 → 80.9% whole-path coverage on the test seasons.

Continuous in-Q2 updating (scaled frozen M5 vs naive league rate, CRPS margin): Q2 10:00 4.611 vs 4.704 (stale 32.3 s); Q2 8:00 3.961 vs 4.012 (stale 30.5 s); Q2 6:00 3.471 vs 3.553 (stale 33.0 s); Q2 4:00 3.011 vs 3.048 (stale 30.2 s); Q2 2:00 2.210 vs 2.226 (stale 32.0 s); Q2 0:30 1.471 vs 1.485 (stale 30.3 s); leakage: {'states_checked': 1500, 'states_with_post_cutoff_events': 0}.
 Latency sensitivity: 0s → score differs 0.0%, lineups 0.0%; 15s → score differs 42.5%, lineups 1.2%; 30s → score differs 58.3%, lineups 11.2%; 45s → score differs 69.2%, lineups 23.3%; 60s → score differs 76.2%, lineups 34.2%; 90s → score differs 81.2%, lineups 48.3%.

## I. Historical integrity

- Leakage: no replay mode is certified zero-leakage: historical feeds carry event wallclocks, not publication logs. Attacks: docs/machine_readiness/13 (future Q2 substitutions, minutes, halftime scores, injuries, starters, rosters, statistics, season aggregates, future-fitted models / preprocessing, retrospective participant lists, later revisions, Oracle mode, label joins, later-season calibration maps).
- Cutoff enforcement: 0 cutoff violations over 280 acceptance games (latest Q1 observation <= cutoff; model train_through < cutoff); in-Q2: remaining-quarter forecast is a scaled benchmark; the event kernel is the mechanism MACHINE will use; historical latency is an assumption (sensitivity reported).
- Replay tiers: A (receipt times, live only), B (2019-20+ injury reports by publication time, Q1 by feed wallclock + 45 s), C (2015-19 reconstructed availability); the 45 s latency is an assumption with sensitivity analysis, not a measured delay.
- Live/replay parity: {"n": 6, "all_parity": true, "failed_tests": [], "live_archive_games": 0} (recorded streams synthetic until 2026-27 archives exist).

## J. Operational readiness

Live audit 2026-10-17T06:08:13+00:00: NOT READY: no live observation has been archived with a receipt time yet (run POST /api/live/archive/start on a game night; preseason fixtures count functionally, not as validation). Capabilities: pregame NBA injury reports = VERIFIED; roster updates = IMPLEMENTED_UNEXERCISED; starting lineup announcements = PARTIAL; live PBP = IMPLEMENTED_UNEXERCISED; live box-score snapshots = IMPLEMENTED_UNEXERCISED; player on-court reconstruction = IMPLEMENTED_UNEXERCISED; in-game injury information = IMPLEMENTED_UNEXERCISED; live player foul counts = IMPLEMENTED_UNEXERCISED; source corrections = IMPLEMENTED_UNEXERCISED; exact information receipt times = IMPLEMENTED_UNEXERCISED; live Q1-ending feature snapshots = VERIFIED; snapshot versioning = VERIFIED; replay of captured observations = IMPLEMENTED_UNEXERCISED. Staleness: last archive receipt None. 2026-27: regular season starts 2026-10-20; validation games so far 0.

Optional NBA Stats enrichment: NOT ACCESSIBLE from this machine (timeouts / refusals) — optional enrichment unavailable; the core play-by-play system does not depend on it.

## K. MACHINE interfaces

- `GET /api/q2/context/{gid}` → Q2PredictionContext q2-context/1.1.0 (typed schema, forbidden future fields, normalisation, exact fives, minutes = 60, oracle rejection, cutoff consistency, snapshot hash); validator `POST /api/q2/context/validate`; schema `/api/q2/context/schema`.
- `GET /api/q2/kernel/{gid}` → joint P(next class, elapsed game clock | state) with sampling instructions; `GET /api/q2/transitions/{gid}` → bundle chains (shooter → zone → make) + Q2 empirical mixes with Dirichlet concentrations; `GET /api/q2/state/{gid}?clock_s=&latency_s=` → point-in-time in-Q2 state.
- Uncertainty propagation and coherent sampling: docs/machine_readiness/26. Win-probability data contract: docs/machine_readiness/33.

## L. Final readiness decision

### Offline basketball simulation research: **READY WITH DOCUMENTED LIMITATIONS**

- limitation: ESPN seasons 2015-19 are reconstructed-tier only (integer minutes, FGM gaps); 1330 quarantined games excluded
- limitation: no replay mode is certified zero-leakage: historical feeds carry event wallclocks, not publication logs
- limitation: recorded streams are synthetic (store wallclocks + 45 s) until 2026-27 live archives exist
- limitation: pre-2025-26 seasons have no cross-season rotation prior (in-season model only)
- limitation: median-forecast MAE only; a full distributional duration score is future work
- limitation: improvements over the league baseline are small in absolute terms (Q2 scoring is noisy); totals improve less than margins
- limitation: only 6 features expose an explicit interval field at the top level; others carry eff_n and shrinkage weights
- limitation: cutoff bundles fitted before the repair keep their training games (quarantined share reported per bundle); future fits exclude them
- limitation: failing older-source seasons ['2019-20 (anomaly rate 0.042)']: the ESPN-filled 2019-20 games log free throws without a preceding foul event; team effects add nothing measurable; shot-clock state is a proxy
- limitation: timing miscalibrated in ['2020-21 (max PIT decile deviation 0.48)']: kernels trained mostly on ESPN-era seasons; game-clock bins 2-11 s wide; wall clock summarised separately
- limitation: possession-level null: largest_run observed 8.41 vs null 8.28 (observed exceeds the null); longest_drought_s observed 161.67 vs null 172.43 (observed below the null); margin_changes_sign observed 2.78 vs null 2.88 (consistent with the null); excursion_range observed 12.60 vs null 12.51 (consistent with the null); time_to_first_5 observed 236.29 vs null 252.27 (observed below the null) — MACHINE must reproduce the departures through conditioning, checked against the path labels
- limitation: advanced families do not significantly improve Q2 scoring over M5; M5 stays the production benchmark and advanced features remain research inputs
- limitation: Tier C availability before 2019-20; first-season priors are within-season
- limitation: 2019-20 (first injury-report season) trains on seasons without reports
- limitation: remaining-quarter forecast is a scaled benchmark; the event kernel is the mechanism MACHINE will use; historical latency is an assumption (sensitivity reported)
- limitation: the calibrated dynamic win-probability model is a MACHINE prerequisite, not built here

### Live 2026-27 basketball inference: **NOT READY**

- live_adapters — NOT READY: 0 archived live PBP responses; 0 tier-A snapshots
- limitation: synthetic recorded streams
- limitation: no live game archived yet
- limitation: optional; the core system does not depend on it

### Downstream market / trading modelling: **NOT READY**

outside STRYKE's scope by mandate; requires: calibrated dynamic final-game win-probability model (dataset prepared, model is a MACHINE prerequisite); Kalshi price-response model and executable quote / order-book history; fees, slippage and fill-probability models; latency model of the trading path; first-passage trade optimisation and risk constraints; out-of-sample net profitability evidence


Gate table:

| gate | group | status | evidence |
|---|---|---|---|
| valid canonical event processing | hard | READY WITH DOCUMENTED LIMITATIONS | ESPN seasons 2015-19 are reconstructed-tier only (integer minutes, FGM gaps); 1330 quarantined games excluded |
| no unresolved critical lineup invariants in eligible snapshots | hard | READY | quarantine enforced through game_quality.eligible_reconstructed (1330 games); 934 non-five segments remain flagged, none repaired by guessing |
| no known future-feature leakage | hard | READY WITH DOCUMENTED LIMITATIONS | no replay mode is certified zero-leakage: historical feeds carry event wallclocks, not publication logs |
| accurate source cutoff enforcement | hard | READY | 0 cutoff violations over 280 acceptance games (latest Q1 observation <= cutoff; model train_through < cutoff) |
| coherent event probability distributions | hard | READY | 0 invalid transition sets over 280 games |
| valid Q2 state contracts | hard | READY | 0 invalid Q2PredictionContext over 280 games |
| correct model versioning | hard | READY | 0 contexts without complete version metadata |
| degraded information states handled | coverage | READY | 0 unsupported and 0 tier-C games returned explicit limitations |
| API contracts verified | coverage | READY | q2 context validation on acceptance games (same validator as POST /api/machine/v2/q2context/validate) |
| reproducible feature snapshots | hard | READY WITH DOCUMENTED LIMITATIONS | recorded streams are synthetic (store wallclocks + 45 s) until 2026-27 live archives exist |
| valid live/replay processing architecture | hard | READY | same builders for live freeze and historical replay; recorded_vs_historical passes |
| replay parity tested | coverage | READY WITH DOCUMENTED LIMITATIONS | synthetic recorded streams |
| explicit source uncertainty | hard | READY | replay tiers A/B/C/oracle, limitations lists and knowledge flags on every snapshot/context; pit.describe().certified_zero_leakage = False everywhere |
| no fabricated metrics | hard | READY | all numbers on this page are read from STATE/readiness/*.json produced by stryke.readiness / stryke.q2 |
| rotation forecasts evaluated chronologically | statistical | READY WITH DOCUMENTED LIMITATIONS | pre-2025-26 seasons have no cross-season rotation prior (in-season model only) |
| prediction intervals empirically checked | statistical | READY | rotation minutes 80% coverage 0.877; benchmark best-model cov80 margin 0.787 |
| usage forecasts evaluated chronologically | statistical | READY | 2025-26 shooter task: best model E Δlogloss vs A -0.0413 [-0.0467, -0.0365] (n=11826) |
| shot outcomes calibrated | statistical | READY | 2025-26 make task: max |mean_p − obs| 0.025 over buckets n>=100; Δlogloss vs A -0.0497 |
| possession-duration models validated | statistical | READY WITH DOCUMENTED LIMITATIONS | median-forecast MAE only; a full distributional duration score is future work |
| Q2 event probabilities calibrated | statistical | READY | 11 seasons: every empirical mix beats uniform = True; max |P(made_fg) − obs| = 0.027 |
| Q2 scoring forecast benchmarked | statistical | READY WITH DOCUMENTED LIMITATIONS | improvements over the league baseline are small in absolute terms (Q2 scoring is noisy); totals improve less than margins |
| important feature families evaluated through ablations | statistical | READY | Q2 family ablation present (277 games, families ['team', 'strength', 'q1', 'injury', 'rotation', 'lineup', 'usage', 'shot', 'efficiency', 'temporal', 'all_advanced']) |
| small-sample uncertainty represented | statistical | READY WITH DOCUMENTED LIMITATIONS | only 6 features expose an explicit interval field at the top level; others carry eff_n and shrinkage weights |
| historical coverage documented | coverage | READY | coverage.json with 29 season/competition rows |
| source limitations documented | coverage | READY | coverage notes, reconstruction tolerances per source, docs page 20 |
| live source adapters verified | coverage | NOT READY | 0 archived live PBP responses; 0 tier-A snapshots |
| snapshot completeness monitored | coverage | READY WITH DOCUMENTED LIMITATIONS | no live game archived yet |
| quarantined games excluded from features (feature-specific eligibility) | hard | READY WITH DOCUMENTED LIMITATIONS | cutoff bundles fitted before the repair keep their training games (quarantined share reported per bundle); future fits exclude them |
| joint event-transition kernel validated | statistical | READY WITH DOCUMENTED LIMITATIONS | failing older-source seasons ['2019-20 (anomaly rate 0.042)']: the ESPN-filled 2019-20 games log free throws without a preceding foul event; team effects add nothing measurable; shot-clock state is a proxy |
| semi-Markov timing calibrated | statistical | READY WITH DOCUMENTED LIMITATIONS | timing miscalibrated in ['2020-21 (max PIT decile deviation 0.48)']: kernels trained mostly on ESPN-era seasons; game-clock bins 2-11 s wide; wall clock summarised separately |
| scoring dependence / latent states evaluated | statistical | READY WITH DOCUMENTED LIMITATIONS | possession-level null: largest_run observed 8.41 vs null 8.28 (observed exceeds the null); longest_drought_s observed 161.67 vs null 172.43 (observed below the null); margin_changes_sign observed 2.78 vs null 2.88 (consistent with the null); excursion_range observed 12.60 vs null 12.51 (consistent w |
| M6/M7 evaluated on the full population | statistical | READY WITH DOCUMENTED LIMITATIONS | advanced families do not significantly improve Q2 scoring over M5; M5 stays the production benchmark and advanced features remain research inputs |
| ten-game launch regime validated | statistical | READY WITH DOCUMENTED LIMITATIONS | Tier C availability before 2019-20; first-season priors are within-season |
| target-specific availability probabilities | statistical | READY WITH DOCUMENTED LIMITATIONS | 2019-20 (first injury-report season) trains on seasons without reports |
| Q2 path labels incl. first passage and multiscale | coverage | READY | 14153/14153 label rows at q2-labels-1.1.0 |
| pointwise vs simultaneous bands | statistical | READY | pointwise 80% bands cover whole paths 0.289; with calibrated k = 2.150: 0.8089795918367347 |
| continuous in-Q2 state is point-in-time | hard | READY WITH DOCUMENTED LIMITATIONS | remaining-quarter forecast is a scaled benchmark; the event kernel is the mechanism MACHINE will use; historical latency is an assumption (sensitivity reported) |
| final-game win-probability preparation | coverage | READY WITH DOCUMENTED LIMITATIONS | the calibrated dynamic win-probability model is a MACHINE prerequisite, not built here |
| optional NBA Stats enrichment probed | coverage | READY WITH DOCUMENTED LIMITATIONS | optional; the core system does not depend on it |

Section classification (manifest):

| section | class | evidence |
|---|---|---|
| 1_reconciliation | Implemented | repo inspected; commits aa15800/6ea3262/f4f6ca8/1813c71/5d9bf3e present; no competing uncommitted implementations |
| 2_coverage | Validated | coverage.json (expected vs stored per season/competition) |
| 3_reconstruction | Validated | reconstruction_quality.json + game_quality table (quarantine enforced) |
| 4_features | Implemented | feature_audit.json: 24/26 compute; 13 descriptive-only |
| 5_feature_value | Validated | ablation_events-*.json (A–E) + ablation-M7_full (families) |
| 6_availability | Validated | injury reports 2019-20→2025-26 (Tier B), snapshot groups A–E, pregame status×hours calibration (rotation_validation) |
| 7_rotation | Calibrated | rotation_evaluation.json |
| 8_assimilation | Validated | assimilation-*.json (team carry-over weights; player k) |
| 9_transitions | Calibrated | transitions_evaluation.json + per-context validation |
| 10_q2_dataset | Implemented | q2_path_events / q2_path_summary / q2_path_labels (EvaluationAccess-guarded) |
| 11_q2_labels | Implemented | q2.labels (first-passage ordering, runs, droughts, excursions, WP boundary documented, not fabricated) |
| 12_benchmarks | Calibrated | q2b-*.json walk-forward (M1–M7) |
| 13_walkforward | Validated | cross-season training (train seasons < test season); within-season expanding tier for the first season |
| 14_calibration | Calibrated | reliability tables in rotation / ablation / transitions / benchmarks; dependence.json |
| 15_contract | Validated | q2-context/1.1.0 schema + validator; acceptance validation sample |
| 16_live | Experimentally promising | live_readiness.json |
| 17_parity | Validated | parity.json (synthetic recorded streams until live archives exist) |
| 18_leakage | Validated | tests_latest.json; no replay mode certified zero-leakage |
| 19_dashboard | Implemented | frontend Readiness page (#/readiness) reads /api/readiness/* |
| 20_player_q2_view | Implemented | PlayerDetail 'Q2 12:00' tab → /api/q2/player/{pid}/{gid}; Advanced Stats tabs unchanged |
| 21_docs | Implemented | docs/machine_readiness/ (20 pages) linked from README and the Readiness → Docs tab |
| 22_acceptance | Validated | acceptance run acc-20261017-054635-e7f8f (280 games) |
| 23_criteria | Implemented | readiness.criteria.GATES with threshold justifications |
| 24_no_machine | Implemented | no Monte Carlo path loop, first-passage optimiser, trade or order code in stryke/q2 or stryke/readiness (test enforces) |

Not implemented by design: the Monte Carlo path simulator, first-passage / TP-SL optimisation, trade recommendations, Kalshi order logic.

## Independent cross-check (not used by any gate)

A second session re-implemented several analyses independently (parametric competing-risks timing logit, branch models, dependence, bands, first passage, early season, latency, probe) on a read-only copy of the store. Its evidence files are listed for comparison; they do not drive the readiness statuses above:

- `state/pre_machine/README.json` (1840 bytes, modified 2026-10-17T03:43+00:00)
- `state/pre_machine/dependence_latent.json` (9934 bytes, modified 2026-10-17T03:37+00:00)
- `state/pre_machine/early_season.json` (59076 bytes, modified 2026-10-17T03:30+00:00)
- `state/pre_machine/events_branches.json` (26014 bytes, modified 2026-10-17T03:34+00:00)
- `state/pre_machine/events_timing.json` (183336 bytes, modified 2026-10-17T04:15+00:00)
- `state/pre_machine/latency_sensitivity.json` (5099 bytes, modified 2026-10-17T03:31+00:00)
- `state/pre_machine/nba_stats_probe.json` (5749 bytes, modified 2026-10-17T03:33+00:00)
- `state/pre_machine/paths_bands.json` (3197 bytes, modified 2026-10-17T03:32+00:00)
- `state/pre_machine/paths_firstpassage.json` (34538 bytes, modified 2026-10-17T03:32+00:00)
- `state/pre_machine/paths_multiscale.json` (85447 bytes, modified 2026-10-17T03:32+00:00)
- `state/pre_machine/winprob_contract.json` (4412 bytes, modified 2026-10-17T03:34+00:00)
