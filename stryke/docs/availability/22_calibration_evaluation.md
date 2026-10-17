# 22. Calibration and Model Evaluation

Proper scoring rules throughout (Brier, log loss), joint lineup probability (not per-player accuracy), interval coverage, per-tier reporting, game-clustered bootstrap intervals (90%, 200 resamples by game), the whole candidate universe (no survivorship), baselines (Last10, Q1-rule). Results per run: `GET /api/rotation/backtest`; the per-season tables are in chapter 27 (one run per season, 80 test games = 160 team-games, train before the season's 70% date; tiers are never pooled).

## Pregame availability calibration (`rotation/backtest.py: calibrate_pregame`)

Question: **P(player appears in Q1 | latest official report status, hours before tip).**

| Element | Definition |
|---|---|
| Observation | one (game, player, report slot) with the slot published strictly before the tip; the status printed in that slot is, at that moment, the latest known status (Tier B: knowledge time = slot publication time) |
| Inputs | status ∈ {out, doubtful, questionable, probable, available}; hours to tip bucketed 0–1, 1–3, 3–6, 6–12, 12–24, 24–48, 48+ h (the hourly slots 1 / 5 / 6 / 8 PM ET fall mostly in 1–3 h and 3–6 h for evening tips; the 1:30 PM slot and the previous day's slots in 6–12 h and 24–48 h) |
| Label | appeared in a Q1 segment lineup (`rotation/labels.py: q1_participants`), read after scoring only; final box-score status fields are never used (test L) |
| Model | status × hours table, each cell shrunk toward the status-only rate with 20 pseudo-observations; baseline = status-only rates |
| Split | walk-forward across seasons: fit on every backfilled season before the test season and score the test season alone — 2019-20 → 2022-23 for 2023-24, → 2023-24 for 2024-25, → 2024-25 for 2025-26 (a training season at or after a test season is refused) |
| Scores | Brier, log loss (game-clustered bootstrap), reliability table (n, mean predicted, observed rate) by status and by status × hours bucket |
| Persistence | `rotation_validation` rows `avail_q1_brier` / `avail_q1_logloss` per (test season, model); the fitted table and reliability tables are in `details`; `GET /api/rotation/calibration/pregame` |

Not an observation: a player absent from the report (absence is never inferred as healthy), NOT YET SUBMITTED team rows, and slots at or after the tip. Players listed on a report are a selected population (teams list only players with a question or a prior listing), so the "available" rate is not the base rate of all rostered players.

The per-season numbers and the reliability tables are in chapter 27, section 6. Result (2026-10-17): status × hours is within 0.0004 Brier of status-only with fully overlapping intervals in all three seasons; the official status carries the information, hours to tip does not add to it.
