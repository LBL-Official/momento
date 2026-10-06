# FIRST78->67 V2: research gates (sections 25-29), proxy evidence only

Scripts: `research/first7867_v2/exante_population.py`, `waterfall.py`; outputs in `research/first7867_v2/out/`. PROXY_NOT_EXACT (1-minute bars).
Nothing was built, deployed or armed. Production is unchanged (FIRST78 LIVE V1, armed, flat).

## Baseline reproduced (section 26): YES
647 admitted trades, 330 wins, 317 stops, entry 78 on all, stop exit 67 on all, **+5.341c net per admitted trade per contract** (CI 4.05 to 6.68),
net 23,548,818c total, fixed 1,538-contract result $53,152.41 against the saved $53,150.28 (difference $2.13, per-trade integer rounding).
Break-even win rate at 78/67 is about 35%; the book wins 51%.

## FIRST80 conditioning (section 25): LOOKAHEAD
The 936 games come from `first80_asked_six.csv`, the FIRST80 entry list. The package's own README says the book was "selected because FIRST80 landed in the
window. A 78c entry can occur before that 80c event." Selecting FIRST78 entries only in games that LATER reached 80 uses future knowledge.
Same scanner, same clock/window/date rules on all 2,158 matched games: 751 ex-ante candidates, 647 inside the locked book, **104 outside it**.
Outside: 25% win, 75% stop, **-3.34c**. All 751 at the assumed 78/67: **+4.14c** (CI 2.98 to 5.34). Population effect -1.20c.

## Why 78 is not an executable price (the main finding)
The signal is a close with bid >= 78, so a post-only buy at 78 sits at or below the best bid and fills only if the market falls back to 78. A 78 cap therefore
buys pullbacks. With a lower-bound maker fill model: 83% fill with no expiry rules, 62% with the V1 expiry rules (mid >= 85 kills 259 of 751 signals).
The filled trades win 78.3% against 81.9% for all signals, and 63% of them hit the 67 stop (49% in the assumed book).

## Stop price realism
74% of 67 stops closed BELOW 67: mean 3.4c below, p90 8c, p99 20c; 43% were 3c or more below. "Exit at exactly 67" is an ideal-fill convention.

## Waterfall (cents per filled trade, reconciles)
| step | cents |
|---|---|
| historical base (locked 936, assumed 78 fill, assumed 67 exit) | +5.342 |
| population (lookahead removed) | -1.202 |
| entry selection (maker fill at <=78) | -3.574 |
| entry price (fills valued at 78; improvement not credited) | 0 |
| window / expiry rules | +0.097 |
| hedge policy (ideal B33 pair = same -11 gross and fees as a 67 exit) | 0 |
| hedge execution (maker B hedge with economic comparison, direct-exit fallback, bar proxy) | -2.368 |
| fees | -0.012 |
| **final live proxy EV** | **-1.717** (CI -3.43 to +0.04; per signal -1.06) |
Favorable fill model: -0.69 per filled trade. Direct sale at the stop bar close instead of a hedge: -2.21.

## Current V1 on the identical candidates
V1 proxy with the assumed 78 fill: +2.30c (CI 0.73 to 3.82). On the subset the V2 maker model fills: -1.21c, against -1.72c for V2. Restoring the 78/67
geometry does not improve expected value on the executable subset in this proxy.
By lane (V2 policy, per filled trade): NBA Q2 +0.86, NBA Q3 -3.16, NCAAB H1_2 -2.32, NCAAB H2_1 -3.34.

## Price sensitivity (section 29, saved stress results)
78/67 +5.34, 79/67 +4.35, 80/67 +3.36, 80/65 +2.38. Each cent of entry price lowers both the win payoff and the stop loss by one cent, so EV falls about 1c per cent
paid; a stop 2c lower costs 2c x 49% stop rate = about 1c. At 80/65 the book keeps under half of the 78/67 edge.

## Not done
Tick-tape validation (the production tape holds no A <= 67 episode after a 78 touch), the engineering build, performance benchmarks, mutants and soak for a
FIRST78_67_V2 policy, migration, deployment. Recommendation: do not build or deploy this as specified until exact tick paths show a legal <=78 maker fill and a
B33-region hedge are achievable.
