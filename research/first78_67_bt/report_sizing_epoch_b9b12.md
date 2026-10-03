# B9-B12 only, 6% stake, resized every 10 completed trades, max 7 open

Reference unit: stake $1,200 (6% of $20,000) = 1,538 contracts at 78c; win +22c = +$338.4 (+1.69% of bankroll), stop -11c = -$169.2 (-0.85% of bankroll), gross. Per the project's own fee model the net win/stop are +$333.7 / -$179.8.

| model | final $ | return | max DD | trades taken | skipped (7-slot cap) | avg stake $ | avg / max concurrent |
|---|---|---|---|---|---|---|---|
| Gross (78 in, 67 stop, no fees) | 73,691 | +268.5% | 7.5% | 319 | 0 | 2,427 | 1.3 / 4 |
| Observed candle fills + fees | 32,124 | +60.6% | 11.1% | 319 | 0 | 1,522 | 1.3 / 4 |
- RESEARCH (to 2026-01-31), restarted at $20,000: gross +105.3% (max DD 4.9%), observed +33.9% (max DD 9.9%), trades 164
- OOS (from 2026-02-01), restarted at $20,000: gross +80.5% (max DD 7.4%), observed +20.5% (max DD 11.3%), trades 155
- Reference, same rule on ALL buckets (no filter): gross +929.7% (DD 7.4%, skipped 0), observed +55.7% (DD 17.2%, skipped 0)

## Balance at each resize (every 10 completed trades), B9-B12 only

| completed trades | gross balance $ | next stake $ (6%) | observed-fill balance $ |
|---|---|---|---|
| 0 | 20,000 | 1,200 | 20,000 |
| 10 | 21,861 | 1,312 | 21,291 |
| 20 | 23,340 | 1,400 | 22,378 |
| 30 | 24,920 | 1,495 | 23,322 |
| 40 | 25,341 | 1,520 | 23,402 |
| 50 | 25,770 | 1,546 | 22,634 |
| 60 | 24,898 | 1,494 | 21,132 |
| 70 | 27,230 | 1,634 | 22,664 |
| 80 | 27,691 | 1,661 | 22,236 |
| 90 | 28,862 | 1,732 | 22,460 |
| 100 | 30,816 | 1,849 | 23,521 |
| 110 | 30,555 | 1,833 | 22,738 |
| 120 | 32,627 | 1,958 | 23,937 |
| 130 | 34,007 | 2,040 | 24,364 |
| 140 | 35,446 | 2,127 | 24,504 |
| 150 | 38,744 | 2,325 | 26,088 |
| 160 | 39,400 | 2,364 | 25,949 |
| 170 | 41,055 | 2,463 | 26,334 |
| 180 | 41,694 | 2,502 | 26,057 |
| 190 | 41,341 | 2,480 | 24,698 |
| 200 | 45,189 | 2,711 | 26,393 |
| 210 | 49,395 | 2,964 | 28,321 |
| 220 | 47,723 | 2,863 | 26,171 |
| 230 | 49,742 | 2,985 | 26,409 |
| 240 | 53,109 | 3,187 | 27,731 |
| 250 | 55,185 | 3,311 | 27,975 |
| 260 | 58,885 | 3,533 | 29,172 |
| 270 | 61,376 | 3,683 | 29,683 |
| 280 | 57,740 | 3,464 | 27,382 |
| 290 | 64,579 | 3,875 | 30,216 |
| 300 | 68,950 | 4,137 | 31,669 |
| 310 | 71,867 | 4,312 | 32,216 |

## Week-block bootstrap (34 weeks resampled with replacement, 1,500 paths)

| model | median final $ | 5th pct | 95th pct | P(final < $20,000) | median max DD | 95th pct max DD | P(max DD > 10%) | P(max DD > 15%) |
|---|---|---|---|---|---|---|---|---|
| Gross | 73,864 | 48,826 | 113,030 | 0.0% | 6.6% | 9.2% | 2.5% | 0.0% |
| Observed + fees | 32,039 | 22,051 | 47,212 | 1.6% | 13.6% | 22.7% | 88.4% | 36.7% |