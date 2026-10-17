# Reconstruction Quality

Source: `state/readiness/reconstruction_quality.json` and the `game_quality` table (`stryke.readiness.reconstruction.audit`, `GET /api/readiness/reconstruction`, per game `GET /api/readiness/reconstruction/{gid}`).

## Mandatory invariants (per final game, one SQL pass)

| invariant | check | failure ⇒ |
|---|---|---|
| five_per_side | every segment with duration > 0 has 5 + 5 players | quarantine |
| no_duplicate_player | lineup keys contain no repeated id | quarantine |
| clock_monotonic | elapsed seconds never decrease along stored order within a period | quarantine |
| final_score_match | running score equals the box final | quarantine |
| inactive_never_on_court | INACTIVE / DNP players with 0 box minutes never appear in a lineup | quarantine |
| oreb_not_double_counted | no possession opens with its own offence's rebound; OREB possessions ≤ OREB events | quarantine |
| score_steps_valid | every scoring step adds 1–4 points to exactly one team | tolerance tier |
| minutes_reconciled | max |stint − box minutes| ≤ 0.6 (liveData) / 1.6 (ESPN integer minutes) | tolerance tier |
| team_stats_consistent | pbp vs box FGA/FTA/TOV gap ≤ 1 (liveData) / 3 (ESPN); FGM gap ≤ 1 / 8 | tolerance tier |
| unresolved_events_ok | ≤ 3 player events whose actor is on neither lineup | tolerance tier |

`eligible_reconstructed` = not quarantined ∧ stats consistent ∧ (minutes reconciled or ESPN source). `eligible_strict` additionally requires every tolerance check to pass, a liveData source and a finalization wallclock.

## Never repaired by guessing

A non-five segment stays a non-five segment: the game is quarantined and nothing forces a player into the lineup. Quarantined games are excluded by `q2.benchmarks`, `readiness.rotation_eval`, `readiness.ablation` and `readiness.acceptance` (all read `game_quality.eligible_reconstructed`). Coverage keeps them.

## What the audit found (dev run 2026-10-16, 14,153 games)

- liveData regular seasons: 95–99.7 % strict-eligible; quarantines are dominated by `final_score_match` (2019-20 legacy feeds) and `clock_monotonic` (27–53 games per season with a reordered event).
- ESPN seasons: mostly tolerance-tier (integer minutes, FGM gaps); 2015-16 has 658 quarantined games, mainly `final_score_match` (ESPN running-score discrepancies) and the OREB invariant.
- 246 games with a non-five segment, 125 with a clock violation, 685 with a score mismatch, 3 with an inactive player on court.

Exact per-season numbers: dashboard **Data → Reconstruction quality**, or the JSON.

## Feature-eligibility consequence

Every feature, model fit and evaluation that reads `game_quality` sees the same eligibility; features computed through `Scope` without the join (the Phase III feature engine) are unaffected and documented as such in the Known Limitations page.
