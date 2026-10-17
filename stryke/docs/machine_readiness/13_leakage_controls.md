# Leakage Controls

## Structural controls

- Knowledge time is explicit everywhere: `Scope(as_of, mode)`, `pit.game_clause`, snapshot cutoff = last Q1 wallclock + 45 s, injury slots by publication time, models by `train_before` / `max_eligible_observation`.
- Future labels live in separate tables guarded by `EvaluationAccess` (`q2.store`), `rotation_labels` / `rotation.labels` (never joined into feature code — `test_K_label_table_never_joined_in_feature_code`).
- Forbidden-field validators on snapshots (`availability.snapshot.validate`), rotation contexts (`rotation.context.validate`) and Q2 contexts (`q2.context.validate`, 20+ forbidden keys incl. `q2_home`, `halftime`, `first_passage_ordering`).
- Oracle mode is diagnostic only and rejected by every validator.

## Adversarial attacks (`tests/test_machine_readiness.py`, plus `test_rotation_leakage.py` A–L and `test_leakage.py`)

| attack | proof |
|---|---|
| inject actual Q2 substitutions into Q1 data | snapshot fingerprint unchanged (period-2 rows are never read) |
| inject final Q2 minutes / box participation flags | `q2_features` payload has no `q2_*` keys; forbidden-field validator rejects a context carrying them |
| final-game starters before confirmation | pregame projection target kept separately (`test_lineup_hindsight_targets_are_separate`) |
| later injury reports | status_as_of ignores slots after the cutoff (`test_D_future_injury_does_not_reach_snapshot`) |
| future roster transactions | prior roster from games before the cutoff only (`test_G`) |
| full-season averages | feature frame priors use `date < game date` windows (`test_q2_features_use_only_prior_dates`) |
| future-trained model artifacts | `machine.infer` raises `CutoffViolation`; rotation `eligible()` ignores later models |
| future-learned embeddings / preprocessing statistics | ridge standardisation statistics fitted on training rows only (`Ridge2.fit`) — test mutates a later game and checks the earlier forecast is unchanged |
| later source corrections | the recorded-stream admission set is the only input; a correction after the cutoff is not admitted (parity late_delivery) |
| post-cutoff event sequences | q1_state admits `wallclock + 45 s ≤ cutoff` only (parity period_boundary) |
| retrospective liveData responses as live snapshots | tier labels: historical = B/C, never A |
| accidental joins of Q2 path labels | import-graph test + `q_labels` token |
| Oracle mode mixed with strict backtests | validators reject `tier = oracle` |
| misordered simultaneous clock events | reconstruction orders by (period, order_number, action_number); audit `clock_monotonic` |
| current-day files without verified availability timestamps | ESPN seasons carry event wallclocks only; `timestamp_quality` reported; no publication-log claim |

Every test reports its actual result; a failing attack sets the leakage gate to BLOCKED.

## What is not claimed

No replay mode is certified zero-leakage: historical feeds carry event wallclocks, not publication logs. `pit.describe().certified_zero_leakage` is `False` on every answer.
