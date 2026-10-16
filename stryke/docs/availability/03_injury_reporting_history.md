# 3. Injury Reporting and Historical Availability

## Event-sourced status history
`player_availability_history` holds one immutable row per (game, player) status change in **knowledge order** (`known_at` = report slot publication time for backfills, receipt time for live polls), with `prev_status`, source, observation id and tier. Questions the store answers: status 24 h / 90 min before tip, at the pregame cutoff, at Q2 12:00; when a player was first reported; whether a revision was available yet.

## Bitemporal contract
Valid/event time (the game date the row applies to) vs knowledge time (`known_at`, `first_observed`, `ingested_at`). A later correction is a new row at its own knowledge time; it never backdates. Where publication time is only the filename slot, the row says so (`publication_time_source`).

## Historical fallback without reports
Seasons / days without archived reports (2015-16 → 2019-10, preseason, unfetched dates) fall back to the Q1-observed methodology (chapter 6/7): participants are known from Q1, confirmed-unavailable requires evidence, everyone else is probabilistic. The snapshot carries `tier = C` and a limitation string; nothing is invented.

## What the report is not
A pregame designation is not a participation forecast (chapter 7), and absence from a report is not health. Private medical facts are never inferred from performance.
