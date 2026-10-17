# Q2 Rotation Prediction

Sources: `state/readiness/rotation_evaluation.json` (`stryke.readiness.rotation_eval.run`, `GET /api/readiness/rotation`), `rotation_validation` table (`rotation.backtest`), the acceptance run's `evaluations.jsonl`.

## Cutoff and inputs

Primary cutoff: end of Q1 = last Q1 event wallclock + 45 s. Allowed inputs: prior completed games (`final_at < cutoff`), injury-report slots published before the cutoff, Q1 events, substitutions, minutes, lineups, fouls, score. Forbidden: the actual Q2-opening five, future substitutions, final minutes, box status / DNP fields, later reports, later games, models trained past the cutoff (`rotation.training.eligible` picks the newest model whose `train_before` ≤ cutoff date).

## Forecasts

P(enter Q2) (L2 logistic), joint Q2-opening five (conditional-Bernoulli sampling of exactly five from the opener logits × eligibility), expected Q2 minutes reconciled to 60 with 80 % intervals, substitution exit/entry hazards per 30 s bin (stint age, fouls ≥ 3, |margin| ≥ 16; rest, role rank), Monte-Carlo rotation trajectories → P(on court at halftime), expected exits, lineup occupancy, transition summary. Baselines: last-10 prior Q2 rates; Q1 rule (the five on court at the buzzer; minutes ∝ Q1 minutes).

## Evaluation (chronological, per season, after the model's split date)

Participation Brier / log loss and reliability; individual opener Brier; joint opener log loss of the actual five, top-1 / top-3 / top-5; minutes MAE, 80 % coverage, team-sum error; lineup occupancy absolute error (minutes); P(on court at halftime) Brier; substitution-hazard calibration (Σ predicted vs Σ realised exits by bucket); return-to-court Brier and reliability (players on the bench at the buzzer who played in Q1); slices by role (Q1 starter / rotation / unused bench), report status, group, tier, team, fouls. Quarantined games are skipped.

Smoke (2025-26, 30 games): participation Brier 0.054 (n 1,018 player rows); reliability within ±0.03 in the 0–0.3 and 0.9–1.0 buckets where most mass sits, under-confident in the sparse middle buckets (n < 40 each) — reported as is. Full-season numbers per season are on the dashboard.

## Honest status

A joint lineup model that is sometimes wrong on the most likely five is acceptable when the alternatives carry honest probability; the gate is `top-1 ≥ Q1 rule` and `joint log loss < Q1 rule`. Pre-2025-26 seasons have no cross-season rotation prior (in-season models only).

## Pre-MACHINE update

- **Retrained models.** All 11 rotation models were retrained at their original split dates after the group-C eligibility input changed to the fitted target-specific probability (snapshot-1.1.0). The registry was rebuilt deterministically from the newest model per key.
- **Remaining probability mass.** `q2_opening_lineups` lists the most frequent fives; `remaining_probability_mass` carries the rest, with a documented sampler (conditional Bernoulli on the opener odds, rejecting listed fives). The listed subset is never renormalised.
- **Opening-five investigation** (`readiness/rotation_openers.py`). The share of Q2 openers equal to the Q1-buzzer five fell steadily from its 2019-20 peak to 2025-26, so teams change the five at the quarter break more often and exact-five top-1 is harder for every method. A Q1-rule mixture with its weight fitted on the previous season gave out-of-sample gains within ±0.013 nats of mixed sign and was **not adopted**; the weights are kept as `opener_mix_candidates_not_adopted.json`.
