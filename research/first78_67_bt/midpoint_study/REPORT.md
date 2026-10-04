# Live midpoint trigger vs frozen bid-close research — historical evidence

**Label: PROXY_NOT_EXACT.** The warehouse has 1-minute `CANDLESTICK_TOP_OF_BOOK` bars (bid/ask open-high-low-close), not tick or book data (data: `Backtesting Suite/Data/{NBA,NCAAB}/2025-2026/warehouse/normalized`). A real-time midpoint cannot be reconstructed; the live-like cohort is bracketed:
- **LOWER_DEFINITE**: a midpoint >= 78 definitely existed in that minute (open mid, close mid, or minute-low mid).
- **CLOSE**: the minute-close mid >= 78.
- **UPPER_POSSIBLE**: a midpoint >= 78 was merely possible ((bid_high+ask_high)/2; loose).
The true live cohort lies between LOWER/CLOSE and UPPER. Same global first IN-GAME touch, one per game, pregame excluded, lane windows as the fleet. Outcome model is a transparent candle-path proxy (78c maker entry; hedge trigger = opponent close mid >= 36c on in-game, spread<=10c bars; pair at the opponent ask if <= 50c else sell A at its bid close; else hold to settlement; maker fee 0.0175, taker 0.07). It is NOT a replay of the live engine and not a fill simulation. Fee-adjusted EV is cents per contract; CI is a 4000-draw bootstrap of the mean (seed 78).

| sport | window | cohort | N | overlap games (% of research) | research-only | midpoint-only | win% | hedge-trigger% | survive% | stop67% | W∩HT | L∩HT | gross EV c | fee-adj EV c | 95% CI | unhedged hold c | dates |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| NBA | Q2 | RESEARCH(bid-close, frozen) | 232 | — | — | — | 82.3 | 50.0 | 50.0 | 54.7 | 75 | 41 | 2.15 | 1.64 | [-0.98, 4.25] | 4.33 | 2025-10-22 → 2026-06-13 |
| NBA | Q2 | LIVE_LIKE_LOWER_DEFINITE | 250 | 223 (96%) | 9 | 27 | 83.2 | 51.2 | 48.8 | 56.0 | 86 | 42 | 1.66 | 1.14 | [-1.31, 3.78] | 5.20 | 2025-10-22 → 2026-06-13 |
| NBA | Q2 | LIVE_LIKE_CLOSE | 251 | 223 (96%) | 9 | 28 | 83.3 | 51.4 | 48.6 | 56.2 | 87 | 42 | 1.59 | 1.07 | [-1.44, 3.54] | 5.27 | 2025-10-22 → 2026-06-13 |
| NBA | Q2 | LIVE_LIKE_UPPER_POSSIBLE | 255 | 201 (87%) | 31 | 54 | 80.8 | 54.9 | 45.1 | 60.4 | 91 | 49 | 0.20 | -0.34 | [-2.73, 2.12] | 2.78 | 2025-10-22 → 2026-06-13 |
| NBA | Q3 | RESEARCH(bid-close, frozen) | 246 | — | — | — | 81.3 | 45.5 | 54.5 | 53.7 | 66 | 46 | 3.39 | 2.88 | [0.20, 5.48] | 3.30 | 2025-10-21 → 2026-05-23 |
| NBA | Q3 | LIVE_LIKE_LOWER_DEFINITE | 233 | 213 (87%) | 33 | 20 | 79.8 | 45.1 | 54.9 | 53.2 | 58 | 47 | 3.61 | 3.11 | [0.25, 5.71] | 1.83 | 2025-10-21 → 2026-05-23 |
| NBA | Q3 | LIVE_LIKE_CLOSE | 233 | 213 (87%) | 33 | 20 | 79.8 | 45.1 | 54.9 | 53.2 | 58 | 47 | 3.61 | 3.11 | [0.25, 5.71] | 1.83 | 2025-10-21 → 2026-05-23 |
| NBA | Q3 | LIVE_LIKE_UPPER_POSSIBLE | 220 | 183 (74%) | 63 | 37 | 76.8 | 50.9 | 49.1 | 60.9 | 61 | 51 | 1.15 | 0.62 | [-2.17, 3.40] | -1.18 | 2025-10-21 → 2026-05-23 |
| NBA | COMBINED | RESEARCH(bid-close, frozen) | 478 | — | — | — | 81.8 | 47.7 | 52.3 | 54.2 | 141 | 87 | 2.79 | 2.28 | [0.45, 4.14] | 3.80 | 2025-10-21 → 2026-06-13 |
| NBA | COMBINED | LIVE_LIKE_LOWER_DEFINITE | 483 | 437 (91%) | 41 | 46 | 81.6 | 48.2 | 51.8 | 54.7 | 144 | 89 | 2.60 | 2.09 | [0.25, 3.94] | 3.57 | 2025-10-21 → 2026-06-13 |
| NBA | COMBINED | LIVE_LIKE_CLOSE | 484 | 437 (91%) | 41 | 47 | 81.6 | 48.3 | 51.7 | 54.8 | 145 | 89 | 2.57 | 2.05 | [0.27, 3.91] | 3.61 | 2025-10-21 → 2026-06-13 |
| NBA | COMBINED | LIVE_LIKE_UPPER_POSSIBLE | 475 | 401 (84%) | 77 | 74 | 78.9 | 53.1 | 46.9 | 60.6 | 152 | 100 | 0.64 | 0.10 | [-1.75, 1.95] | 0.95 | 2025-10-21 → 2026-06-13 |
| NCAAB | H1_2 | RESEARCH(bid-close, frozen) | 121 | — | — | — | 83.5 | 51.2 | 48.8 | 53.7 | 42 | 20 | 1.35 | 0.81 | [-2.75, 4.40] | 5.47 | 2025-11-09 → 2026-04-04 |
| NCAAB | H1_2 | LIVE_LIKE_LOWER_DEFINITE | 136 | 115 (95%) | 6 | 21 | 84.6 | 50.7 | 49.3 | 53.7 | 48 | 21 | 1.38 | 0.84 | [-2.74, 4.37] | 6.56 | 2025-11-09 → 2026-04-04 |
| NCAAB | H1_2 | LIVE_LIKE_CLOSE | 136 | 115 (95%) | 6 | 21 | 84.6 | 50.7 | 49.3 | 53.7 | 48 | 21 | 1.38 | 0.84 | [-2.74, 4.37] | 6.56 | 2025-11-09 → 2026-04-04 |
| NCAAB | H1_2 | LIVE_LIKE_UPPER_POSSIBLE | 149 | 108 (89%) | 13 | 41 | 83.9 | 54.4 | 45.6 | 59.7 | 57 | 24 | 0.15 | -0.40 | [-3.66, 2.91] | 5.89 | 2025-11-09 → 2026-04-04 |
| NCAAB | H2_1 | RESEARCH(bid-close, frozen) | 110 | — | — | — | 83.6 | 42.7 | 57.3 | 48.2 | 29 | 18 | 3.58 | 3.03 | [-1.06, 7.17] | 5.64 | 2025-11-07 → 2026-04-02 |
| NCAAB | H2_1 | LIVE_LIKE_LOWER_DEFINITE | 114 | 98 (89%) | 12 | 16 | 85.1 | 42.1 | 57.9 | 46.5 | 31 | 17 | 3.93 | 3.39 | [-0.73, 7.47] | 7.09 | 2025-11-07 → 2026-04-02 |
| NCAAB | H2_1 | LIVE_LIKE_CLOSE | 114 | 98 (89%) | 12 | 16 | 85.1 | 42.1 | 57.9 | 46.5 | 31 | 17 | 3.93 | 3.39 | [-0.73, 7.47] | 7.09 | 2025-11-07 → 2026-04-02 |
| NCAAB | H2_1 | LIVE_LIKE_UPPER_POSSIBLE | 107 | 75 (68%) | 35 | 32 | 84.1 | 51.4 | 48.6 | 56.1 | 38 | 17 | 1.02 | 0.44 | [-3.66, 4.35] | 6.11 | 2025-11-07 → 2026-04-04 |
| NCAAB | COMBINED | RESEARCH(bid-close, frozen) | 231 | — | — | — | 83.5 | 47.2 | 52.8 | 51.1 | 71 | 38 | 2.41 | 1.87 | [-0.93, 4.56] | 5.55 | 2025-11-07 → 2026-04-04 |
| NCAAB | COMBINED | LIVE_LIKE_LOWER_DEFINITE | 250 | 214 (93%) | 17 | 36 | 84.8 | 46.8 | 53.2 | 50.4 | 79 | 38 | 2.54 | 2.01 | [-0.77, 4.64] | 6.80 | 2025-11-07 → 2026-04-04 |
| NCAAB | COMBINED | LIVE_LIKE_CLOSE | 250 | 214 (93%) | 17 | 36 | 84.8 | 46.8 | 53.2 | 50.4 | 79 | 38 | 2.54 | 2.01 | [-0.77, 4.64] | 6.80 | 2025-11-07 → 2026-04-04 |
| NCAAB | COMBINED | LIVE_LIKE_UPPER_POSSIBLE | 256 | 196 (85%) | 35 | 60 | 84.0 | 53.1 | 46.9 | 58.2 | 95 | 41 | 0.51 | -0.05 | [-2.58, 2.60] | 5.98 | 2025-11-07 → 2026-04-04 |

Touch spread of the CLOSE cohort (live has no spread filter): NBA n=495, median 1c, p90 2c, 0% > 10c; NCAAB n=255, median 1c, p90 2c, 0.4% > 10c — wide-book false midpoints are not a material historical issue.

Generated by `midpoint_vs_bidclose.py` (run: `ROLLER/.venv/bin/python research/first78_67_bt/midpoint_vs_bidclose.py`).
