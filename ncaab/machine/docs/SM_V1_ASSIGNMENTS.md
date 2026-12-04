# SM V1 NCAAB: who owns which section of SM_V1_SPEC.md (2026-12-03)

Dec 15 launch: strykemachine.com/ncaab. Local only until the owner approves each hz-1 / Vercel step.
Shared rules: NCAAB data only (2026-27 train; older college seasons only where the spec says development), chronological/PIT, no NBA-fit parameters (see NCAAB_VS_NBA.md), receipt-time vs event-time replay labelled, nothing invented, no live orders.

| Section | Owner session | Deliverable |
|---|---|---|
| 1 migration map | smv1-ncaab-supervisor | docs/SM_V1_MIGRATION_MAP.md (NBA capability / NCAAB asset / change / verification, actual paths) |
| 2 point-in-time game state, rules adapter use, 3 checkpoints, coverage + reconciliation | smv1-ncaab-supervisor | checkpoint snapshots (pregame / halftime / first observed 2H media timeout), replay CLI, coverage table, reconciliation |
| 3 A, C, D features (strength+tempo, roster/minutes/starters experiment, context/endgame) | smv1-ncaab-model | feature layer + snapshots saved per prediction |
| 3 B matchup features | smv1-ncaab-m234 | matchup feature set (TO, OREB, 2P/3P mix, foul drawing, FT trips) with denominators |
| 4.1 pregame joint team baseline | smv1-ncaab-model | one row per game, joint (home, away) score distribution with shared pace |
| 4.2 direct remaining-score model, 4.3 possession simulator, ladder with OT | smv1-ncaab-live | per-checkpoint remaining-points joint distribution, ladder probs, monotone, legal, MC error |
| 5 halftime totals research (slow vs cold half, FT uplift replication) | ncaab-injury-listing-sou session (research) | study + persistence estimates + fixture 31-29 |
| 6 validation, ablations, freeze | smv1-ncaab-m5678 (with supervisor's comparison harness) | chronological protocol, tables, frozen spec, saved predictions |
| 7 Full Game + Results | smv1-ncaab-site | NCAAB pages with 3 checkpoints, filters, drill-down |
| 8 worked game + commands + report | supervisor assembles | docs/SM_V1_COMPLETION_REPORT.md |
