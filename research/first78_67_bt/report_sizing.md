# FIRST78_67 sizing: 6% B9-B12 / 4% other buckets vs alternatives

Trades 695 (B9-B12 319, other 376), 2025-10-21 to 2026-06-13. Gross fixed-fill model (78c entry, 67c stop, hold pays settlement), no fees, start $20,000, max 7 open positions, capital locked until stop or settlement, compounding on equity (cash + open cost).

Blend average allocation: 4.92% per trade.

## A) Percent of equity spent on entry (nba-001 convention, allocation_bps)

| policy | final $ | return | max DD | trades taken | skipped (slots/cash) | avg entry size % equity |
|---|---|---|---|---|---|---|
| 6% all | 209,673 | +948.4% | 7.4% | 695 | 0 | 6.0% |
| 5% all (same avg as blend) | 143,072 | +615.4% | 6.2% | 695 | 0 | 5.0% |
| 4% all | 97,260 | +386.3% | 5.0% | 695 | 0 | 4.0% |
| 6% B9-12 / 4% other  <-- proposal | 150,251 | +651.3% | 5.5% | 695 | 0 | 4.9% |
| 4% B9-12 / 6% other (inverse) | 135,828 | +579.1% | 7.1% | 695 | 0 | 5.1% |
| 6% B9-12 only | 75,604 | +278.0% | 7.4% | 319 | 0 | 6.0% |
| 4% B9-12 only | 48,873 | +144.4% | 5.0% | 319 | 0 | 4.0% |

## B) Percent of equity at risk at the stop (loss if stopped), same trades

| policy | final $ | return | max DD | trades taken | skipped | avg entry size % equity |
|---|---|---|---|---|---|---|
| 6% all | 4,007,186,336 | +20035831.7% | 37.2% | 666 | 29 | 39.6% |
| 4% all | 226,870,925 | +1134254.6% | 31.6% | 687 | 8 | 27.9% |
| 6% B9-12 / 4% other  <-- proposal | 1,278,132,488 | +6390562.4% | 34.0% | 676 | 19 | 33.4% |
| 6% B9-12 only | 49,586,354 | +247831.8% | 43.2% | 318 | 1 | 41.2% |

## Sizing result by sample (restart each from $20,000), convention A

| policy | RESEARCH (to 2026-01-31) return / max DD | OOS (from 2026-02-01) return / max DD |
|---|---|---|
| 6% all | +251.9% / 7.4% | +197.9% / 5.0% |
| 5% all (same avg as blend) | +186.7% / 6.2% | +149.5% / 4.2% |
| 4% all | +133.2% / 5.0% | +108.5% / 3.4% |
| 6% B9-12 / 4% other  <-- proposal | +196.0% / 5.5% | +153.7% / 5.0% |
| 4% B9-12 / 6% other (inverse) | +177.2% / 7.1% | +144.9% / 4.4% |
| 6% B9-12 only | +107.2% / 5.0% | +82.5% / 7.4% |
| 4% B9-12 only | +63.1% / 3.3% | +49.8% / 5.0% |

## Week-block bootstrap (resample the 34 weeks with replacement, 1,500 paths), convention A

| policy | median final $ | 5th pct | 95th pct | P(final < start) | median max DD | 95th pct max DD |
|---|---|---|---|---|---|---|
| 6% all | 206,781 | 113,029 | 386,855 | 0.0% | 5.8% | 7.6% |
| 5% all (same avg as blend) | 141,451 | 82,587 | 243,690 | 0.0% | 4.9% | 6.2% |
| 4% all | 96,583 | 65,564 | 145,593 | 0.0% | 3.9% | 5.1% |
| 6% B9-12 / 4% other  <-- proposal | 148,512 | 89,760 | 263,896 | 0.0% | 5.5% | 7.1% |
| 6% B9-12 only | 75,712 | 52,095 | 118,139 | 0.0% | 6.6% | 9.1% |

Proposal beats flat 5% (same average size) in 53% of bootstrap paths; mean difference $6,962.