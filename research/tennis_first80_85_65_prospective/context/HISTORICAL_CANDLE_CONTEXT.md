# HISTORICAL CANDLE-ONLY CONTEXT (not a result)

> PRE_STUDY_EXPLORATORY / HISTORICAL candle-only context. NOT the study, NOT a strategy result.

Warehouse ATP/WTA tour one-minute candles, 2025-06 -> 2026-09-12. Midpoint bounded from bid/ask OHLC. No in-play gate (pre-match crossings included), no fills, no L2. Frozen 80 / 85 / 65. A naive candle backtest enters at the first bar whose mid HIGH reaches 80 after a bar below 80 and counts the target from that same bar.

| metric | all | KXATPMATCH | KXWTAMATCH |
|---|---|---|---|
| n_candidates | 7244 | 3714 | 3530 |
| naive_win_rate_of_decided | 73.0% | 73.7% | 72.2% |
| same_bar_share_of_candidates | 10.9% | 13.7% | 8.0% |
| same_bar_share_of_naive_wins | 15.0% | 18.6% | 11.2% |
| win_rate_if_same_bar_entries_removed | 69.6% | 69.6% | 69.7% |
| win_rate_target_must_be_a_LATER_bar | 70.9% | 71.5% | 70.3% |
| jump_ge_5c_into_entry_bar | 39.8% | 44.2% | 35.2% |
| entry_bar_high_ge_82 | 36.2% | 37.8% | 34.6% |

naive outcomes: all: {'LOSS': 1950, 'WIN': 5264, 'NO_BARRIER': 30}; KXATPMATCH: {'LOSS': 972, 'WIN': 2730, 'NO_BARRIER': 12}; KXWTAMATCH: {'LOSS': 978, 'WIN': 2534, 'NO_BARRIER': 18}
