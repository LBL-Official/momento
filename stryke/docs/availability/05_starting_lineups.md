# 5. Starting Lineup Forecasting

Pregame: `lineup/engine.project(scope, team, known_out)` — season/recent starts, minutes, position fit, and only cutoff-eligible exclusions (an injury-report OUT at or before the cutoff). Status `PROJECTED`; never `CONFIRMED` without a timely source.

At Q2 12:00 the Q1 starters are observed facts (group A, `started_q1`), so the forecasting problem becomes the **Q2-opening five** (chapter 11).

Evaluation of pregame projected fives against eventual starters: `historical/backtest.pregame` (Phase II.c) — 4.6 of 5 matched on 40 games of 2025-26 — with the eventual starters as evaluation target only.
