# STRYKE → MACHINE READINESS

The documentation of the Q2 12:00 forecasting boundary: how STRYKE turns everything genuinely known before a game and through its first quarter (and, for continuous updating, through any Q2 cutoff) into calibrated, point-in-time probability distributions a future second-quarter simulator (MACHINE) can consume — and the evidence for and against each claim.

Every number cited by the dashboard (**Readiness** in the navigation, `#/readiness`) and the final report (`docs/MACHINE_READINESS_REPORT.md`) is read from `~/MomentoArchive/stryke/state/readiness/*.json`, produced by `stryke/backend/stryke/readiness/` and `stryke/backend/stryke/q2/`. Machine-readable manifest: `GET /api/readiness/manifest`. MACHINE itself (Monte Carlo loop, first-passage optimisation, trading) is not implemented and is out of scope by design.

## Pages

1. [Integrated Architecture](01_integrated_architecture.md)
2. [Historical Data Coverage](02_historical_data_coverage.md)
3. [Reconstruction Quality](03_reconstruction_quality.md)
4. [Advanced Feature Validation](04_advanced_feature_validation.md)
5. [Q1 Information Assimilation](05_q1_information_assimilation.md)
6. [Q2 Rotation Prediction](06_q2_rotation_prediction.md)
7. [Injury and Availability Integration](07_injury_availability_integration.md)
8. [Q2 Event Transition Models](08_q2_event_transition_models.md)
9. [Q2 Historical Trajectory Dataset](09_q2_trajectory_dataset.md)
10. [Q2 Statistical Benchmark Models](10_q2_benchmark_models.md)
11. [Probability Calibration](11_probability_calibration.md)
12. [Chronological Walk-Forward Validation](12_walk_forward_validation.md)
13. [Leakage Controls](13_leakage_controls.md)
14. [Historical Replay Integrity](14_replay_integrity.md)
15. [Live/Historical Parity](15_live_historical_parity.md)
16. [Q2 Snapshot API Contract](16_q2_snapshot_api_contract.md)
17. [Feature and Model Registry](17_feature_model_registry.md)
18. [MACHINE Readiness Dashboard](18_readiness_dashboard.md)
19. [Operational Runbooks](19_operational_runbooks.md)
20. [Known Limitations and Blockers](20_limitations_and_blockers.md)
21. [Feature-Specific Quality Eligibility](21_feature_quality_eligibility.md)
22. [Joint Basketball Event Modeling](22_joint_event_kernel.md)
23. [Semi-Markov Timing Models](23_semi_markov_timing.md)
24. [Scoring Dependence and Latent States](24_scoring_dependence_latent_states.md)
26. [Uncertainty Propagation](26_uncertainty_propagation.md)
27. [First-Passage Score Statistics](27_first_passage_score_statistics.md)
28. [Multiscale Prediction Evaluation](28_multiscale_evaluation.md)
29. [Continuous Q2 State Updating](29_continuous_q2_updating.md)
30. [Early-Season Ten-Game Readiness](30_early_season_launch.md)
31. [NBA-Native Optional Data Enrichment](31_optional_nba_enrichment.md)
32. [MACHINE Readiness Criteria](32_readiness_criteria.md)
33. [Final-Game Win-Probability Preparation](33_win_probability_preparation.md)

## Required sections (pre-MACHINE mandate §27) → pages

| required section | page(s) |
|---|---|
| State-of-the-Art Feature Architecture | 1, 4, 17, `docs/intelligence/` |
| Historical Data Integrity | 2, 3 |
| Feature-Specific Quality Eligibility | 21 |
| Joint Basketball Event Modeling | 22, 8 |
| Semi-Markov Timing Models | 23 |
| Scoring Dependence and Latent States | 24 |
| Q1 Evidence Assimilation | 5 |
| Advanced Usage and Efficiency Validation | 4 |
| M1–M7 Historical Model Comparison | 10 |
| Feature-Family Ablations | 10, 4 |
| Predictive Rotation and Availability | 6, 7 |
| Uncertainty Propagation | 26 |
| Q2 Path Research Dataset | 9 |
| First-Passage Score Statistics | 27 |
| Multiscale Prediction Evaluation | 28 |
| Continuous Q2 State Updating | 29 |
| Early-Season Ten-Game Readiness | 30 |
| NBA-Native Optional Data Enrichment | 31 |
| Calibration and Proper Scoring Rules | 11 |
| Historical Replay and Leakage Prevention | 13, 14 |
| Live/Historical Parity | 15 |
| Q2PredictionContext Contracts | 16 |
| MACHINE Readiness Criteria | 32 |
| Model and Feature Registry | 17 |
| Known Limitations and Future Research | 20 |
| Final-game win-probability preparation (§26) | 33 |

Earlier chapters: `docs/intelligence/` (feature engine), `docs/availability/` (availability and rotation), `docs/HISTORICAL_REPORT.md` (point-in-time archive).
