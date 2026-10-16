# 20. Q2 Snapshot Contracts for MACHINE

`GET /api/machine/v2/q2context/{gid}?cutoff=&model_id=&features=` → schema `q2-context/1.0.0`:

- **observed**: game, teams, tip, period 2 / 12:00, cutoff, Q1 score, Q1 substitutions, Q1 minutes, Q1 fouls, on-court fives at the Q1 buzzer, Q1 completeness, player groups A–E with report status / prior / Q1 minutes, injury-report rows before the cutoff, `q2_opening_lineup_known` (false unless confirmed before the cutoff).
- **predictive**: per team the rotation forecast (players: P(enter), P(open), E[Q2 minutes], 80% interval, P(on court at halftime), expected exits; joint opening-five distribution with entropy; occupancy; transition summary), rotation model id, per-player usage features from the feature engine under the same cutoff.
- **provenance**: snapshot id, tier, mode, limitations, sources, exclusions, feature / model versions, training cutoff, replay-integrity block, generated-at.

`POST /api/machine/v2/q2context/validate` and the embedded `validation` reject forbidden future fields, oracle tiers, non-five lineups, probability sums > 1, minutes sums ≠ 60 and out-of-range forecasts. The same route serves live (archived) and historical games.
