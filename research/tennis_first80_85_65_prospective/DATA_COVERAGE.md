# DATA COVERAGE REPORT

A prospective result is invalid if missing data selectively removes losing periods. This report states what was captured, what was missed, and whether the exclusions look selective.

- matches (prospective): **361**; with book data 361; with live-state polls 360
- book coverage (trusted time / observed time, min of the two tickers): median 100.00%, mean 100.00%, >=99%: 100.0%, <90%: 0.0%

## Dispositions
| disposition | matches |
|---|---|
| INCOMPLETE_PENDING | 347 |
| STARTED_IN_REGION | 9 |
| MIDPOINT_UNAVAILABLE | 2 |
| SIGNAL_INELIGIBLE_DISCOVERED_AFTER_START | 2 |
| SIGNAL_INELIGIBLE_LIVE_STATE_UNAVAILABLE | 1 |

## Data-quality events (tape + replay, counted, never silently dropped)
| event | count |
|---|---|
| SEQ_GAP | 38540 |
| SNAPSHOT_MISMATCH | 28 |
| BOOK_CORRUPTION | 28 |
| BOOK_RECONCILE_MISMATCH | 6 |

## Selective-missingness diagnostic
| group | n | 85 before 65 | 65 before 85 | p(85 before 65) |
|---|---|---|---|---|
| clean | 0 | 0 | 0 | n/a |
| excluded for data quality | 0 | 0 | 0 | n/a |

excluded share of primary signals: n/a. if the excluded group's structural outcome mix differs materially, missing data is selective. The legacy share is shown only to document the change: its window ended at the outcome time..
