# NBA preseason: 2025 vs 2026 (macro path comparison)

Preseason only. 1-minute candles + ESPN plays for both seasons through one code path. PROXY_NOT_EXACT.

| Metric | 2026 preseason | 2025 preseason |
|---|---|---|
| Games analysed | 9 | 43 |
| Games with an in-game 80 touch | 9 | 42 |
| Touch share | 1.0 | 0.977 |
| In Q2/Q3 lane | 7 | 18 |
| Hold win rate (in lane) | 0.857 | 0.778 |
| Hold net EV, in lane (c) | 5.43 | -2.5 |
| Median mean spread (c) | 1.35 | 2.68 |
| Median in-game volume (contracts) | 1164308 | 215740 |
| Median minutes to first 90 bid | 95.15 | 113.6 |
| Share reaching 90 | 0.889 | 0.953 |
| Median max post-touch drawdown (c) | 7 | 20.5 |
| Favorite (at first quality bar) win rate | 0.333 | 0.628 |
| Touch period counts (Q1/Q2/Q3/Q4/OT) | [2, 3, 4, 0, 0] | [11, 14, 5, 12, 0] |

Fisher exact p-values (2026 vs 2025): touch_share_fisher_p=1.0, in_lane_share_fisher_p=0.071, in_lane_hold_win_fisher_p=1.0

**Microstructure:** 2025 has no order-book history (`ORDERBOOK_HISTORY_AVAILABLE = NO`). Depth/queue metrics are 2026-27-only and exist only for games captured live. None are shown here because none have been captured yet.

Limitations: 2026 candles are raw API candles without the warehouse's is_valid/is_duplicate flags; tiny samples; differences are not statistically distinguishable unless a p-value says so.
