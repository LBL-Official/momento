# Nov 15 - Apr 1: B9-B12 at 6% + other buckets at 4%, ~70% fills

Window trades: B9-B12 265, other buckets 303, total 568. At 70%: about 186 + 212 = 398 trades taken.

Per-contract net EV with maker fees if every in-window trade were taken (1,538-contract orders):
- B9-B12: n=265, win 49.4%, EV assumed +4.82c, observed +1.84c
- other buckets: n=303, win 44.9%, EV assumed +3.30c, observed +0.11c
- all: n=568, win 47.0%, EV assumed +4.01c, observed +0.92c

## 78 in / 67 out (assumed), maker fees

| portfolio | fill scenario | trades taken (median) | median final $ | 5th - 95th pct | median return | median max DD | 95th pct max DD | P(finish < $20k) | skipped by slot cap (median) |
|---|---|---|---|---|---|---|---|---|---|
| B9-B12 only @6% | random 70% | 185 | 38,683 | 33,147 - 45,292 | +93% | 6.5% | 8.8% | 0.0% | 0 |
| B9-B12 only @6% | adverse 60/80 | 186 | 27,902 | 23,567 - 32,931 | +40% | 8.3% | 11.8% | 0.1% | 0 |
| B9-B12 only @6% | favorable 80/60 | 186 | 53,548 | 46,563 - 61,521 | +168% | 5.3% | 7.1% | 0.0% | 0 |
| Other buckets only @4% | random 70% | 212 | 28,388 | 25,219 - 31,778 | +42% | 4.8% | 7.0% | 0.0% | 0 |
| Other buckets only @4% | adverse 60/80 | 215 | 22,095 | 19,699 - 24,838 | +10% | 8.1% | 14.5% | 8.2% | 0 |
| Other buckets only @4% | favorable 80/60 | 209 | 36,241 | 32,663 - 40,096 | +81% | 3.6% | 4.9% | 0.0% | 0 |
| COMBINED 6% / 4% | random 70% | 398 | 54,841 | 45,195 - 66,568 | +174% | 6.6% | 9.2% | 0.0% | 0 |
| COMBINED 6% / 4% | adverse 60/80 | 400 | 30,833 | 25,275 - 37,802 | +54% | 9.8% | 14.6% | 0.0% | 0 |
| COMBINED 6% / 4% | favorable 80/60 | 394 | 96,584 | 81,258 - 114,357 | +383% | 4.8% | 6.7% | 0.0% | 0 |

## observed candle fills, maker fees

| portfolio | fill scenario | trades taken (median) | median final $ | 5th - 95th pct | median return | median max DD | 95th pct max DD | P(finish < $20k) | skipped by slot cap (median) |
|---|---|---|---|---|---|---|---|---|---|
| B9-B12 only @6% | random 70% | 186 | 25,476 | 21,379 - 30,143 | +27% | 11.0% | 16.0% | 1.1% | 0 |
| B9-B12 only @6% | adverse 60/80 | 186 | 17,752 | 14,861 - 21,164 | -11% | 22.2% | 33.3% | 87.6% | 0 |
| B9-B12 only @6% | favorable 80/60 | 186 | 36,316 | 30,581 - 42,404 | +82% | 8.0% | 11.2% | 0.0% | 0 |
| Other buckets only @4% | random 70% | 212 | 20,055 | 17,731 - 22,747 | +0% | 13.2% | 21.0% | 48.7% | 0 |
| Other buckets only @4% | adverse 60/80 | 215 | 15,128 | 13,448 - 17,259 | -24% | 29.7% | 36.9% | 100.0% | 0 |
| Other buckets only @4% | favorable 80/60 | 209 | 26,523 | 23,607 - 29,610 | +33% | 5.9% | 8.9% | 0.0% | 0 |
| COMBINED 6% / 4% | random 70% | 398 | 25,602 | 20,889 - 31,190 | +28% | 13.9% | 21.8% | 2.5% | 0 |
| COMBINED 6% / 4% | adverse 60/80 | 401 | 13,450 | 10,910 - 16,552 | -33% | 42.4% | 52.7% | 99.8% | 0 |
| COMBINED 6% / 4% | favorable 80/60 | 395 | 47,999 | 39,222 - 58,106 | +140% | 8.3% | 12.0% | 0.0% | 0 |

## All in-window trades taken (100%), same sizing

| portfolio | assumed return / max DD | observed return / max DD | trades | skipped |
|---|---|---|---|---|
| B9-B12 only @6% | +154.9% / 8.0% | +39.5% / 11.1% | 265 (B9-12 265, other 0) | 0 |
| Other buckets only @4% | +64.1% / 5.1% | +0.2% / 16.6% | 303 (B9-12 0, other 303) | 0 |
| COMBINED 6% / 4% | +324.1% / 6.4% | +42.6% / 13.7% | 568 (B9-12 265, other 303) | 0 |

## Does adding the 4% 'other' sleeve help? (same random draws not paired; difference of medians, observed fills)

- random 70%: combined $25,602 vs B9-B12 only $25,476  (diff +125)
- adverse 60/80: combined $13,450 vs B9-B12 only $17,752  (diff -4,302)
- favorable 80/60: combined $47,999 vs B9-B12 only $36,316  (diff +11,683)