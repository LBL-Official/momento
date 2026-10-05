# FIRST79 V2 owner stop (B32/B34): economics, decomposition, uncertainty

Evidence class: **PROXY_NOT_EXACT** (1-minute top-of-book bars; fills are a lower bound). Script
`research/first78_67_bt/first79_stop_economics.py`; outputs `first79_study/stop_economics/`.
Sample period 2025-10-21 to 2026-06-13. Signals (incl. outside every window): 2154;
in a trading window: 762; filled proxy trades: 564.
Owner thresholds were NOT changed. Net = after modelled maker fees (entry, hedge) and the 7% taker fee on a B75 exit.

## 1. Hold vs owner stop (net cents per filled trade, bootstrap 95% CI)

| cohort | N | win rate | stop rate | mean winner gross (hold) | mean stopped-trade gross | HOLD net [CI] | STOP net [CI] | STOP - HOLD [CI] |
|---|---|---|---|---|---|---|---|---|
| combined_NBA_NCAAB | 564 | 0.810 | 0.539 | 19.34 | -17.45 | 0.18 [-2.99, 3.36] | -1.03 [-2.65, 0.54] | -1.22 [-4.07, 1.63] |
| NBA_combined | 381 | 0.811 | 0.535 | 19.41 | -17.15 | 0.37 [-3.55, 4.29] | -0.73 [-2.63, 1.18] | -1.09 [-4.54, 2.46] |
| NBA_Q2 | 200 | 0.815 | 0.540 | 19.42 | -16.24 | 0.84 [-4.38, 5.85] | -0.35 [-2.79, 2.19] | -1.19 [-6.05, 3.65] |
| NBA_Q3 | 181 | 0.807 | 0.530 | 19.40 | -18.18 | -0.16 [-6.06, 5.42] | -1.15 [-4.00, 1.69] | -0.98 [-6.06, 4.14] |
| NCAAB_combined | 183 | 0.809 | 0.546 | 19.20 | -18.07 | -0.19 [-5.99, 5.32] | -1.68 [-4.47, 1.12] | -1.48 [-6.48, 3.51] |
| NCAAB_H1_2 | 99 | 0.808 | 0.596 | 19.23 | -17.41 | -0.18 [-8.24, 7.15] | -3.13 [-6.76, 0.59] | -2.95 [-10.13, 4.65] |
| NCAAB_H2_1 | 84 | 0.810 | 0.488 | 19.16 | -19.02 | -0.21 [-8.69, 8.09] | 0.03 [-4.35, 4.28] | 0.24 [-6.49, 7.26] |

Per signal (unfilled signals earn 0): hold 0.136c, stop -0.766c.
Entry fee drag 0.27c; total fee drag under the stop 0.49c.
Catastrophe assumption: B bid >= 75 before pairing sells A at min(A bid, 25) as a taker. In the base proxy no stopped trade reaches it
(0 of 304); the proxy cannot see transient B moves inside a bar, so this is NOT evidence the tail is absent. Entry-price distribution
(combined): {"77": 2, "78": 38, "79": 143, "80": 115, "81": 91, "82": 69, "83": 106}.

## 2. Where the -1.22c goes (combined; per filled trade)

HOLD +0.18c  ->  STOP -1.03c  is exactly the sum of:

| source | cents / filled trade |
|---|---|
| A winners stopped before they recovered (gross given up) | -12.67 |
| A losers cut early by the stop (gross saved) | +11.67 |
| second-leg fee (hedge maker fee) | -0.22 |
| **total** | **-1.219** (direct: -1.219) |

The stop is nearly a wash on gross: it saves 11.7c of loser damage per trade and gives back 12.7c of winner
gross. Of the 304 paired stops, 197 were A winners and 107 A losers. The hedge is paid at a mean B price of
37.1c against a mean trigger of 32.1c: 4.9c above the trigger on average, i.e. 2.65c per filled trade of the
1.22c. That slippage is partly a proxy artifact: the lower-bound model only lets a passive B bid fill when the B ASK later
trades down to it, which selects bounces and follows B upward in between; real passive fills can occur at the bid earlier. Hence the true
cost sits between this and the favorable bound below.

## 3. Stopped-then-won (every proxy trade that hit B32/B34)

P(stop | A loser) is 1.000 by construction (a team that loses must trade through B32); it carries no information. The informative numbers:

| cut | N filled | N stopped | P(A wins \| stop) | P(stop \| A wins) | P(stop \| A loses) | base win rate |
|---|---|---|---|---|---|---|
| all | 564 | 304 | 0.648 | 0.431 | 1.000 | 0.810 |
| NBA/Q2 | 200 | 108 | 0.657 | 0.436 | 1.000 | 0.815 |
| NBA/Q3 | 181 | 96 | 0.635 | 0.418 | 1.000 | 0.807 |
| NCAAB/H1_2 | 99 | 59 | 0.678 | 0.500 | 1.000 | 0.808 |
| NCAAB/H2_1 | 84 | 41 | 0.610 | 0.368 | 1.000 | 0.810 |
| B32(HIGH 79-83) | 524 | 282 | 0.670 | 0.439 | 1.000 | 0.823 |
| B34(LOW 77-78) | 40 | 22 | 0.364 | 0.308 | 1.000 | 0.650 |
| entry 77 | 2 | 0 | n/a | 0.000 | n/a | 1.000 |
| entry 78 | 38 | 22 | 0.364 | 0.333 | 1.000 | 0.632 |
| entry 79 | 143 | 84 | 0.619 | 0.468 | 1.000 | 0.776 |
| entry 80 | 115 | 72 | 0.722 | 0.547 | 1.000 | 0.826 |
| entry 81 | 91 | 53 | 0.698 | 0.493 | 1.000 | 0.824 |
| entry 82 | 69 | 23 | 0.609 | 0.233 | 1.000 | 0.870 |
| entry 83 | 106 | 50 | 0.680 | 0.378 | 1.000 | 0.849 |

64.8% of stopped trades would have won if held, and 43.1% of all eventual winners are stopped out. The LOW (77-78, B34) bucket is
the opposite: only 36% of its stops win (N=22), but its base win rate is only 65% (N=40), so it is a weak cohort either way.
The stop therefore is destroying more winner gross than it saves only slightly (net -1.2c); with a high-probability favourite the cost of a
false stop (~36c: lose A at the locked-in loss instead of +20c) is about as large as the benefit of a true stop.

## 4. Path / proxy uncertainty and sensitivity bounds

What the 1-minute bars cannot tell us: the order of events inside a minute (does B reach 32 before or after A recovers), whether the hedge
bid was actually executable, whether a transient B75 occurred, the true signal time (a signal is detected on a bar close), and whether a
77-83 maker order filled (no queue or prints). Bounds (same machinery, three assumptions):

| mode | N filled | stop rate | HOLD net [CI] | STOP net [CI] | STOP - HOLD [CI] | P(win \| stop) |
|---|---|---|---|---|---|---|
| conservative | 496 | 0.603 | -1.48 [-5.05, 2.02] | -2.86 [-4.43, -1.25] | -1.38 [-4.53, 1.80] | 0.659 |
| base | 564 | 0.539 | 0.18 [-3.12, 3.32] | -1.03 [-2.58, 0.47] | -1.22 [-4.00, 1.75] | 0.648 |
| favorable | 628 | 0.463 | 1.80 [-1.23, 4.68] | -0.65 [-2.43, 1.19] | -2.45 [-4.96, 0.10] | 0.622 |

* conservative: fill only if the ask LOW is strictly below our bid; a stop triggers on the bar's B bid HIGH (a transient touch counts); hedge price chases the B bid HIGH; B75 on the bar's B bid HIGH; exit sells at the A bid LOW.
* base: as the study: fill if ask LOW <= bid; triggers/hedge/B75 on closes; exit at the A bid close.
* favorable: also fills when the bid LOW dips under our price (level consumed); a stop needs the bar's B bid LOW >= trigger (sustained); hedge joins the B bid LOW; B75 on the B bid LOW.
(In the favorable mode 14 stops reach B75 because a lower hedge price is filled less often by the lower-bound rule: the catastrophe incidence is
a modelling artefact of the fill rule, not a measured frequency.)

## 5. Classification

**D. NEGATIVE_BUT_UNCERTAIN.** The owner-stop net EV is negative in every proxy mode (-0.65c favorable, -1.03c base, -2.86c conservative) and
below holding in every mode (-1.2 to -2.5c), but with N=564 the base and favorable confidence intervals include zero (stop [-2.6, +0.5]),
only the conservative interval excludes it, and the stop-minus-hold difference interval includes zero in all three modes. HOLD itself is
not distinguishable from zero (+0.18c, CI [-3.0, +3.4]): there is no demonstrated underlying edge for the stop to protect. Doctrine ("never
select a negative-drift strategy"; underlying net EV must be > 0) is therefore NOT satisfied by this evidence. Policy unchanged.

## 6. Recommendation

FIRST79_SHADOW: run FIRST79 V2 as NO_ORDER shadow against real WS books before any capital is committed (no second writer: the production feedtape already records live WS top-of-book for every game, so an exact tick replay of FIRST79 needs no new order path; depth is not recorded today). Collect exact
signal, hypothetical 77-83 path, B32/B34/B75 timing, spread and depth, so the next review replaces the proxy with exact paths.


See FIRST79_FORENSIC_AUDIT.md: the -1.03c is mostly the proxy's hedge-execution convention and passive-entry selection, not a verified property of the B32/B34 decision (ideal-fill stop +1.62c net); read the two documents together.
