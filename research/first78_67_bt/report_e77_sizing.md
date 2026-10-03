# Entry 77c: sizing with maker fees (6% stake resized every 10 completions)

Reference unit: 6% of $20,000 = $1,200 -> 1558 contracts at 77c. Win +23c = +$358.34 gross, stop -10c = -$155.80 gross (-0.78% of bankroll). Entry fee $4.83, stop-exit fee $6.03.

## Full season, all in-sample trades taken

| portfolio | assumed fills return / max DD | observed fills return / max DD | trades |
|---|---|---|---|
| B9-B12 only @6% | +190.3% / 7.3% | +33.1% / 13.6% | 338 (skipped 0, max concurrent 4) |
| Other buckets only @4% | +78.0% / 5.6% | -7.9% / 18.8% | 371 (skipped 0, max concurrent 4) |
| Combined 6% / 4% | +412.6% / 8.5% | +22.0% / 27.4% | 709 (skipped 0, max concurrent 6) |
| Unfiltered @6% | +573.7% / 11.2% | +16.3% / 33.6% | 709 (skipped 0, max concurrent 6) |
- B9-B12 @6%, RESEARCH (186 trades): assumed +83.7% (DD 5.8%), observed +20.1% (DD 10.5%)
- B9-B12 @6%, OOS (152 trades): assumed +58.2% (DD 7.3%), observed +10.4% (DD 13.9%)

## Nov 15 - Apr 1, ~70% fills (B9-B12 283 trades, others 303 available)

Scenarios: random = 70% for every trade; adverse = 60% for eventual winners / 80% for stopped trades; favorable = 80% / 60%. 1,500 draws each.

| fills | portfolio | scenario | trades taken | median final $ | 5th - 95th pct | median return | median max DD | 95th pct DD | P(< $20k) |
|---|---|---|---|---|---|---|---|---|---|
| 77 in / 67 out | B9-B12 @6% | random 70% | 198 | 33,961 | 28,971 - 40,077 | +70% | 6.7% | 9.5% | 0.0% |
| 77 in / 67 out | B9-B12 @6% | adverse 60/80 | 202 | 24,197 | 20,486 - 28,639 | +21% | 9.9% | 16.7% | 2.8% |
| 77 in / 67 out | B9-B12 @6% | favorable 80/60 | 195 | 47,709 | 41,108 - 55,386 | +139% | 5.6% | 7.3% | 0.0% |
| 77 in / 67 out | Combined 6% / 4% | random 70% | 410 | 46,905 | 38,654 - 56,802 | +135% | 7.6% | 10.5% | 0.0% |
| 77 in / 67 out | Combined 6% / 4% | adverse 60/80 | 420 | 26,477 | 21,545 - 32,259 | +32% | 12.3% | 20.0% | 1.3% |
| 77 in / 67 out | Combined 6% / 4% | favorable 80/60 | 401 | 84,047 | 70,104 - 101,735 | +320% | 5.3% | 7.7% | 0.0% |
| observed candle | B9-B12 @6% | random 70% | 199 | 21,356 | 18,098 - 25,349 | +7% | 14.3% | 23.5% | 26.3% |
| observed candle | B9-B12 @6% | adverse 60/80 | 202 | 14,635 | 12,248 - 17,471 | -27% | 33.9% | 43.7% | 99.9% |
| observed candle | B9-B12 @6% | favorable 80/60 | 194 | 31,129 | 26,469 - 36,760 | +56% | 8.5% | 12.1% | 0.0% |
| observed candle | Combined 6% / 4% | random 70% | 410 | 20,350 | 16,230 - 25,320 | +2% | 22.3% | 34.6% | 45.6% |
| observed candle | Combined 6% / 4% | adverse 60/80 | 420 | 10,501 | 8,410 - 13,168 | -47% | 53.5% | 62.1% | 100.0% |
| observed candle | Combined 6% / 4% | favorable 80/60 | 401 | 38,707 | 31,779 - 47,659 | +94% | 10.1% | 14.4% | 0.0% |