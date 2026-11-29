# Halftime dead-ball maker (SPEC.md written first): result

**Not profitable. Every variant loses, with intervals below zero on both DEV and EVAL.** Rule: at the halftime receipt, rest a NO buy at bid+1 and, once filled, a NO sell at ask-1 on every strike with spread >= S; cancel 60 s before the 2nd half and sell leftovers into the NO bid (taker). Archive games 11-03..11-23, prints-only fills, 100 contracts, net of fees.

| fills | S (c) | sample | games | quoted strikes | bought | round trips completed | net c / contract bought | net $ per game (100-lot) [95%] |
|---|---|---|---|---|---|---|---|---|
| strict | 6 | DEV | 409 | 3,044 | 4.7% | 5% | -4.2 | -1.49 [-2.15, -0.97] |
| strict | 6 | EVAL | 91 | 696 | 6.3% | 6% | -3.6 | -1.71 [-2.78, -0.83] |
| strict | 10 | DEV / EVAL | 365 / 84 | 2,287 / 525 | 3.4% / 3.5% | 2% / 6% | -4.8 / -3.5 | -1.04 / -0.74 (both below 0) |
| optimistic | 6 | DEV / EVAL | 409 / 91 | | 5.9% / 7.9% | 6% / 8% | -3.7 / -3.3 | -1.63 / -1.99 (both below 0) |

(S = 4 and 8 in `out/`, same picture.) The sell leg almost never fills at halftime (no taker flow lifts the ask), so inventory acquired on the buy side is dumped into the bid at the end with a taker fee: -3 to -5c per contract. Halftime is quiet because nobody trades, not because it is safe: the only buyers you meet are sellers who wanted out.
Limits: queue position not modelled; quotes not repriced; archive quotes are L1 prices only. These make the fill estimate rough, but they cannot turn a 5% fill / 5% round-trip into a profit.
