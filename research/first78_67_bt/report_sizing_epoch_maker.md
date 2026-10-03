# B9-B12, 6% stake, resize every 10 completions, MAKER fees on entry and on stop exits

Reference unit 1538 contracts (principal $1,199.64): entry maker fee $4.62, stop exit maker fee $5.96. Win held to settlement = +$333.74 net (gross +$338.36); stop = -$179.76 net (gross -$169.18). Debit at entry $1,204.26.
Per contract at this size: entry fee 0.30c, stop exit fee 0.39c, so win +21.70c / stop -11.69c.

| fill assumption (maker fees both ways) | final $ | return | max DD | trades | total fees paid $ | avg stake $ | max concurrent |
|---|---|---|---|---|---|---|---|
| Assumed: 78 in, 67 out (no slippage) | 65,582 | +227.9% | 8.0% | 319 | 4,593 | 2,269 | 4 |
| Observed candle: signal bid in, stop-bar close out | 32,173 | +60.9% | 11.1% | 319 | 2,998 | 1,524 | 4 |

By sample (restarted at $20,000):
- RESEARCH (to 2026-01-31), 164 trades: assumed +93.5% (DD 5.3%), observed +34.1% (DD 9.9%)
- OOS (from 2026-02-01), 155 trades: assumed +70.4% (DD 7.8%), observed +20.5% (DD 11.3%)
- Reference, no bucket filter (695 trades): assumed +692.9% (DD 8.8%), observed +55.9% (DD 17.3%)
- Per-contract net EV, B9-B12, 1,538-contract orders, assumed fills with maker fees: +5.06c (gross assumed +5.55c)
- Per-contract net EV, B9-B12, 1,538-contract orders, observed fills with maker fees: +2.13c (gross assumed +5.55c)

## Balance at each resize, maker fees

| completed trades | assumed-fill balance $ | next stake $ | observed-fill balance $ |
|---|---|---|---|
| 0 | 20,000 | 1,200 | 20,000 |
| 10 | 21,797 | 1,308 | 21,296 |
| 50 | 25,321 | 1,519 | 22,645 |
| 100 | 29,717 | 1,783 | 23,533 |
| 150 | 36,700 | 2,202 | 26,110 |
| 200 | 42,003 | 2,520 | 26,418 |
| 250 | 50,366 | 3,022 | 28,005 |
| 300 | 61,802 | 3,708 | 31,716 |
| 310 | 64,182 | 3,851 | 32,266 |

## Week-block bootstrap (1,500 paths)

| fills | median final $ | 5th - 95th pct | P(final < $20,000) | median max DD | 95th pct max DD | P(DD > 10%) | P(DD > 15%) |
|---|---|---|---|---|---|---|---|
| Assumed | 66,054 | 43,710 - 98,938 | 0.0% | 7.1% | 10.4% | 6.3% | 0.0% |
| Observed | 32,086 | 22,060 - 47,345 | 1.7% | 13.6% | 22.6% | 88.7% | 37.1% |