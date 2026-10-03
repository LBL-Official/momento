# Entry 76c: sizing with maker fees (6% stake resized every 10 completions)

Reference unit: 6% of $20,000 = $1,200 -> 1578 contracts at 76c. Win +24c = +$378.72 gross, stop -9c = -$142.02 gross (-0.71% of bankroll). Entry fee $5.04, stop-exit fee $6.11.

## Full season, all in-sample trades taken

| portfolio | assumed fills return / max DD | observed fills return / max DD | trades |
|---|---|---|---|
| B9-B12 only @6% | +207.0% / 6.3% | +26.6% / 23.0% | 350 (skipped 0, max concurrent 4) |
| Other buckets only @4% | +86.9% / 5.3% | -4.3% / 17.3% | 370 (skipped 0, max concurrent 4) |
| Combined 6% / 4% | +467.1% / 6.4% | +20.4% / 34.0% | 720 (skipped 0, max concurrent 5) |
| Unfiltered @6% | +663.6% / 7.4% | +17.0% / 38.9% | 720 (skipped 0, max concurrent 5) |
- B9-B12 @6%, RESEARCH (194 trades): assumed +69.4% (DD 5.8%), observed +1.2% (DD 20.1%)
- B9-B12 @6%, OOS (156 trades): assumed +81.1% (DD 6.4%), observed +25.0% (DD 12.7%)

## Nov 15 - Apr 1, ~70% fills (B9-B12 291 trades, others 305 available)

Scenarios: random = 70% for every trade; adverse = 60% for eventual winners / 80% for stopped trades; favorable = 80% / 60%. 1,500 draws each.

| fills | portfolio | scenario | trades taken | median final $ | 5th - 95th pct | median return | median max DD | 95th pct DD | P(< $20k) |
|---|---|---|---|---|---|---|---|---|---|
| 76 in / 67 out | B9-B12 @6% | random 70% | 203 | 34,134 | 29,104 - 40,261 | +71% | 6.6% | 9.8% | 0.0% |
| 76 in / 67 out | B9-B12 @6% | adverse 60/80 | 210 | 24,269 | 20,474 - 28,485 | +21% | 10.9% | 18.2% | 3.5% |
| 76 in / 67 out | B9-B12 @6% | favorable 80/60 | 197 | 48,048 | 41,142 - 55,247 | +140% | 5.0% | 6.9% | 0.0% |
| 76 in / 67 out | Combined 6% / 4% | random 70% | 417 | 49,435 | 40,693 - 60,110 | +147% | 7.0% | 10.0% | 0.0% |
| 76 in / 67 out | Combined 6% / 4% | adverse 60/80 | 429 | 27,387 | 22,197 - 33,975 | +37% | 11.9% | 20.4% | 0.4% |
| 76 in / 67 out | Combined 6% / 4% | favorable 80/60 | 404 | 86,964 | 72,404 - 103,888 | +335% | 5.1% | 7.0% | 0.0% |
| observed candle | B9-B12 @6% | random 70% | 204 | 20,343 | 16,844 - 24,268 | +2% | 18.8% | 29.1% | 43.8% |
| observed candle | B9-B12 @6% | adverse 60/80 | 209 | 13,768 | 11,636 - 16,611 | -31% | 38.7% | 47.5% | 100.0% |
| observed candle | B9-B12 @6% | favorable 80/60 | 198 | 29,569 | 25,116 - 35,097 | +48% | 9.2% | 13.8% | 0.0% |
| observed candle | Combined 6% / 4% | random 70% | 417 | 19,844 | 16,037 - 24,667 | -1% | 25.8% | 37.8% | 52.9% |
| observed candle | Combined 6% / 4% | adverse 60/80 | 430 | 10,333 | 8,262 - 12,780 | -48% | 55.3% | 63.2% | 100.0% |
| observed candle | Combined 6% / 4% | favorable 80/60 | 405 | 38,047 | 31,234 - 46,335 | +90% | 10.0% | 14.1% | 0.0% |