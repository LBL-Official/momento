"""Objective MACHINE entry criteria (mandate section 23). Each gate has a measurable check against persisted evidence,
a threshold and the reason for that threshold (anchored on baseline behaviour, never an arbitrary number declared
in advance and then met). status.compute() evaluates them and produces READY / READY WITH DOCUMENTED LIMITATIONS /
NOT READY / BLOCKED per subsystem with the exact failing check behind every non-READY status.

Threshold justifications
  calibration slopes / coverage  a nominal 80 % interval should cover 75–85 % of realised values (±5 pp is the sampling
                                 band for n ≈ 1,000 games at 80 %: sd = sqrt(.8·.2/1000) ≈ 1.3 pp, so ±5 pp is ~4 sd — a
                                 generous, not a flattering, band)
  "beats baseline"               the game-clustered 90 % bootstrap interval of the metric difference excludes zero
  reconstruction eligibility     ≥ 95 % of liveData games strict-eligible (the observed liveData defect rate is 0.2–2.5 %;
                                 95 % leaves room for the 2019-20 legacy feeds without hiding a regression)
  participation Brier            must beat BOTH simple baselines (last-10 and the Q1 rule); the Q1 rule's Brier is the
                                 natural floor a trader could compute by hand
  opener joint top-1             must beat the Q1-rule top-1 (the five on court at the buzzer) — a model that cannot beat
                                 "the same five come back" has no joint-lineup information
  minutes 80 % coverage          0.75–0.90 (asymmetric: minute distributions are bounded at 0 and 12, so over-coverage up to
                                 90 % is tolerated; under 75 % means the sd is understated)
  transitions                    every distribution normalised (|Σp−1| < 1e-6) and every empirical mix beats uniform on held-out Q2 events
  leakage                        every adversarial test passes on the temp store; a failing test is BLOCKED, not NOT READY
  parity                         every parity test with a definite outcome passes
"""
from __future__ import annotations

GATES = [
    # hard correctness gates
    {"id": "canonical_events", "group": "hard", "name": "valid canonical event processing", "check": "reconstruction audit ran on every final game; liveData strict-eligible share >= 0.95", "threshold": 0.95},
    {"id": "lineup_invariants", "group": "hard", "name": "no unresolved critical lineup invariants in eligible snapshots", "check": "quarantined games excluded from training/evaluation (game_quality.eligible_reconstructed used by benchmarks, rotation eval, acceptance)", "threshold": None},
    {"id": "no_leakage", "group": "hard", "name": "no known future-feature leakage", "check": "tests/test_machine_readiness.py + test_rotation_leakage.py + test_leakage.py all pass", "threshold": "all pass"},
    {"id": "cutoff_enforcement", "group": "hard", "name": "accurate source cutoff enforcement", "check": "context metadata.actual_latest_observation <= cutoff for every acceptance game; bundle / rotation model train_through < cutoff", "threshold": "100 %"},
    {"id": "reproducible_snapshots", "group": "hard", "name": "reproducible feature snapshots", "check": "parity restart_determinism and reingestion pass", "threshold": "all pass"},
    {"id": "coherent_distributions", "group": "hard", "name": "coherent event probability distributions", "check": "transitions.validate valid on every acceptance game", "threshold": "100 %"},
    {"id": "q2_contract", "group": "hard", "name": "valid Q2 state contracts", "check": "q2.context.validate valid on every acceptance game", "threshold": "100 %"},
    {"id": "model_versioning", "group": "hard", "name": "correct model versioning", "check": "every context carries rotation_model_id, bundle_id, feature versions and training cutoffs", "threshold": "100 %"},
    {"id": "live_replay_architecture", "group": "hard", "name": "valid live/replay processing architecture", "check": "same builders in live.archive.freeze_q1 and historical replay; parity recorded_vs_historical passes", "threshold": "pass"},
    {"id": "explicit_uncertainty", "group": "hard", "name": "explicit source uncertainty", "check": "every context carries replay tier, limitations and knowledge flags; no certified-zero-leakage claim anywhere", "threshold": "pass"},
    {"id": "no_fabricated_metrics", "group": "hard", "name": "no fabricated metrics", "check": "every reported number is read from a persisted evidence file produced by code in this repository", "threshold": "pass"},
    # statistical gates
    {"id": "rotation_chronological", "group": "statistical", "name": "rotation forecasts evaluated chronologically", "check": "rotation_evaluation.json: participation Brier (model) < min(last10, q1_rule); opener top-1 (model) >= q1_rule top-1", "threshold": "beats both baselines"},
    {"id": "usage_chronological", "group": "statistical", "name": "usage forecasts evaluated chronologically", "check": "ablation shooter task: E (or D) log loss < A with CI excluding 0", "threshold": "CI excludes 0"},
    {"id": "shot_calibrated", "group": "statistical", "name": "shot outcomes calibrated", "check": "ablation make task: E reliability |mean_p − obs| <= 0.05 in every bucket with n >= 100, and E log loss <= A", "threshold": 0.05},
    {"id": "q2_event_calibrated", "group": "statistical", "name": "Q2 event probabilities calibrated", "check": "transitions_evaluation: every mix beats uniform; P(made_fg) reliability |mean_p − obs| <= 0.05", "threshold": 0.05},
    {"id": "duration_validated", "group": "statistical", "name": "possession-duration models validated", "check": "ablation duration task: E or D MAE <= A", "threshold": "<= A"},
    {"id": "q2_scoring_benchmarked", "group": "statistical", "name": "Q2 scoring forecast benchmarked", "check": "benchmark walk-forward: best model CRPS(margin) < M1 with CI excluding 0; 80 % coverage within [0.75, 0.85]", "threshold": "[0.75, 0.85]"},
    {"id": "ablations_done", "group": "statistical", "name": "important feature families evaluated through ablations", "check": "ablation-M7_full file present with removed-family deltas and CIs", "threshold": "present"},
    {"id": "small_sample_uncertainty", "group": "statistical", "name": "small-sample uncertainty represented", "check": "feature audit: eff_n / shrinkage on >= 18 of 24 features; context player views carry prior exposure", "threshold": 18},
    {"id": "intervals_checked", "group": "statistical", "name": "prediction intervals empirically checked", "check": "rotation minutes cov80 in [0.75, 0.90]; benchmark cov80 margin/total in [0.75, 0.85]", "threshold": "[0.75, 0.90] / [0.75, 0.85]"},
    # coverage / live gates
    {"id": "coverage_documented", "group": "coverage", "name": "historical coverage documented", "check": "coverage.json present with expected vs stored per season / competition", "threshold": "present"},
    {"id": "source_limitations", "group": "coverage", "name": "source limitations documented", "check": "coverage notes + reconstruction tolerances + docs page 20", "threshold": "present"},
    {"id": "live_adapters", "group": "coverage", "name": "live source adapters verified", "check": "live_readiness: live_pbp_archive has >= 1 archived game with receipt times", "threshold": ">= 1 game"},
    {"id": "snapshot_monitoring", "group": "coverage", "name": "snapshot completeness monitored", "check": "live_readiness staleness + tier-A snapshot count exposed on the dashboard", "threshold": "exposed"},
    {"id": "parity_tested", "group": "coverage", "name": "replay parity tested", "check": "parity.json: every definite test passes on the sampled games", "threshold": "all pass"},
    {"id": "degraded_states", "group": "coverage", "name": "degraded information states handled", "check": "unsupported / tier C / incomplete-Q1 paths return explicit limitations (acceptance records)", "threshold": "pass"},
    {"id": "api_contracts", "group": "coverage", "name": "API contracts verified", "check": "/api/machine/v2/q2context validation valid on acceptance games; schema endpoint served", "threshold": "pass"},
]
GATES += [
    {"id": "contamination_repaired", "group": "hard", "name": "quarantined games excluded from features (feature-specific eligibility)", "check": "contamination.json present; features-1.1.0 enforces scope.require() in the shared frames", "threshold": "present"},
    {"id": "joint_transitions", "group": "statistical", "name": "joint event-transition kernel validated", "check": "event_kernel.json: selected kernel beats the league-by-phase and independent-timing baselines on joint log score (CI excludes 0) in every test season; anomaly rate < 3%", "threshold": "CI excludes 0; anomalies < 3%"},
    {"id": "semi_markov_timing", "group": "statistical", "name": "semi-Markov timing calibrated", "check": "timing PIT histogram: every decile within ±25% of uniform; timing CRPS of the selected kernel <= independent baseline", "threshold": "±25% PIT deciles"},
    {"id": "scoring_dependence", "group": "statistical", "name": "scoring dependence / latent states evaluated", "check": "latent.json: overdispersion, serial dependence and possession-level permutation nulls evaluated on held-out seasons", "threshold": "present"},
    {"id": "m6_m7_population", "group": "statistical", "name": "M6/M7 evaluated on the full population", "check": "benchmark walk-forward contains M6 and M7 on >= 5000 games; production model = the best held-out CRPS(margin) model whose improvement over M5 is significant, else M5", "threshold": ">= 5000 games"},
    {"id": "early_season", "group": "statistical", "name": "ten-game launch regime validated", "check": "early_season.json: post-launch M5 80% coverage in [0.75, 0.85] for margin and total, by phase reported", "threshold": "[0.75, 0.85]"},
    {"id": "availability_targets", "group": "statistical", "name": "target-specific availability probabilities", "check": "availability_targets.json: fitted P(active | not in Q1) beats the fixed multipliers (Brier CI) in >= 80% of seasons", "threshold": ">= 80% of seasons"},
    {"id": "path_labels", "group": "coverage", "name": "Q2 path labels incl. first passage and multiscale", "check": "q2_path_labels at label version >= 1.1.0 for every summary row", "threshold": "100%"},
    {"id": "multiscale_bands", "group": "statistical", "name": "pointwise vs simultaneous bands", "check": "inq2.json bands: simultaneous coverage with the calibrated multiplier in [0.75, 0.85]", "threshold": "[0.75, 0.85]"},
    {"id": "inq2_updating", "group": "hard", "name": "continuous in-Q2 state is point-in-time", "check": "inq2.json: zero states admitting post-cutoff events; scaled forecast beats the naive rate at >= 4 of 6 horizons", "threshold": "0 leaks"},
    {"id": "wp_preparation", "group": "coverage", "name": "final-game win-probability preparation", "check": "wp_dataset.json: state and label tables built, labels separate; DIAGNOSTIC baseline only", "threshold": "present"},
    {"id": "optional_enrichment", "group": "coverage", "name": "optional NBA Stats enrichment probed", "check": "enrichment_probe.json present (accessibility recorded; never a dependency)", "threshold": "present"},
]
CATEGORIES = {
    "A_offline_simulation_research": {"name": "Offline basketball simulation research", "gates": ["canonical_events", "lineup_invariants", "no_leakage", "cutoff_enforcement", "reproducible_snapshots", "coherent_distributions", "q2_contract", "model_versioning", "explicit_uncertainty", "no_fabricated_metrics", "contamination_repaired", "inq2_updating",
                                                                                                    "rotation_chronological", "usage_chronological", "shot_calibrated", "q2_event_calibrated", "duration_validated", "q2_scoring_benchmarked", "ablations_done", "small_sample_uncertainty", "intervals_checked",
                                                                                                    "joint_transitions", "semi_markov_timing", "scoring_dependence", "m6_m7_population", "early_season", "availability_targets", "multiscale_bands", "coverage_documented", "source_limitations", "path_labels", "wp_preparation"]},
    "B_live_inference": {"name": "Live 2026-27 basketball inference", "gates": ["live_adapters", "snapshot_monitoring", "parity_tested", "live_replay_architecture", "degraded_states", "api_contracts", "optional_enrichment"], "requires": "A_offline_simulation_research"},
    "C_market_trading": {"name": "Downstream market / trading modelling", "out_of_scope": True,
                         "missing": ["calibrated dynamic final-game win-probability model (dataset prepared, model is a MACHINE prerequisite)", "Kalshi price-response model and executable quote / order-book history",
                                     "fees, slippage and fill-probability models", "latency model of the trading path", "first-passage trade optimisation and risk constraints", "out-of-sample net profitability evidence"]},
}
STATUSES = ("READY", "READY WITH DOCUMENTED LIMITATIONS", "NOT READY", "BLOCKED")
