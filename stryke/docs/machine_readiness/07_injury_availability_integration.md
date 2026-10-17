# Injury and Availability Integration

Sources: official NBA injury-report PDFs (`availability.injury_reports`, slot publication time = Tier B knowledge time; 5,227 files, 488,883 observations, 2019-10 → 2026-06), liveData box/PBP archives with receipt time (Tier A, live only), prior completed games, STRYKE's own store. No SportsDataIO / Sportradar / commercial provider.

## Coverage (verified)

Reports exist from November 2019; preseason days return 403. Per-season `games_with_rows` and `player_match_rate` (≥ 0.99) are in `GET /api/availability/status`. Seasons before 2019-20 have no report coverage and are evaluated in Tier C (availability from Q1 observation and prior rosters only). `q2.features` exposes `inj_report_coverage` per game and the benchmark models carry a `missing_injury` indicator.

## Per game at Q2 12:00

Groups: A confirmed Q1 participant, B confirmed eligible unused (report available/probable before the cutoff), C plausible unconfirmed (prior roster, eligibility prior from appearance rate × report status), D confirmed unavailable (OUT / suspension / not with team / G League at the latest slot ≤ cutoff), E unknown. Minute restrictions appear as report reasons when published; in-game availability changes come only from the archived live box (never read for historical games).

## The critical rule

The final box score (status, notPlayingReason, minutes) is never read by the snapshot or the features; it feeds labels only (`rotation.labels`). Players first appearing after the cutoff stay probabilistic (group C with a prior). Tests E/F (`test_rotation_leakage.py`) and the readiness attack suite enforce this.

## Injury-adjusted quantities

Absences change: eligibility priors and P(enter) (group D excluded, C scaled); joint opening fives (conditional sampling over eligible players); expected minutes (reconciled over eligible players); usage redistribution (`features.usage.ure`, teammate-off contexts); shot distributions, efficiency and team tendencies through the bundle's lineup-conditioned models; rebound / foul expectations through lineup features; substitution expectations through the hazard entry pool. The benchmark injury family (`inj_out_rot`, `inj_quest_rot`) is ablated in page 10. Observed injuries, officially reported status and statistical inference are kept as separate fields (`report_status` / `report_reason` vs `eligibility_prior`).

## Target-specific probabilities (pre-MACHINE update)

`P(appears in Q1 | status, hours)` is not `P(eligible)`, `P(plays)` or `P(enters Q2)`. `availability/targets.py` fits each target separately, on earlier seasons only:

| target | population | label (past games) |
|---|---|---|
| active | recent roster | box status ACTIVE |
| appears_game | recent roster | minutes > 0 |
| appears_q1 | recent roster | in a Q1 lineup |
| enters_q2_not_q1 | not in a Q1 lineup | enters in Q2 |
| active_not_q1 | not in a Q1 lineup | box status ACTIVE |

Inputs: latest report status before the tip (`none` when the game has reports but the player is not listed; `no_report_coverage` when the game has none) and the recent played-rate bucket. The fitted `active_not_q1` replaced the fixed multipliers as the group-C eligibility prior; `p_enters_q2_given_not_q1` is reported alongside. Held-out Brier per season and target: dashboard **Models → Target-specific availability**. 2019-20 is the first report season, so its tables are trained on seasons without reports and report statuses fall back to overall rates (documented).
