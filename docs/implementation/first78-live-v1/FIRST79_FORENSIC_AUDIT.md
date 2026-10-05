# FIRST79 backtest forensic audit: what produces the -1.03c

Diagnosis only. No policy, threshold or production code was changed. Evidence class PROXY_NOT_EXACT (1-minute top-of-book bars; one contract per
trade; continuous fee approximation). Script `research/first78_67_bt/first79_forensic.py`; per-trade data and JSON in
`research/first78_67_bt/first79_study/forensic/`. Every figure below is read from that JSON.

## Verdict first
* **The arithmetic is correct.** Explicit assertions pass for every entry price (A77+B34 = -11 ... A83+B32 = -15 gross; settlement of the pair is
  exactly 100 whether A wins or loses; no premium or fee is counted twice), the study's own `stop_outcome` reproduces them on synthetic bars,
  and an independent recomputation of all 564 trade P&Ls from (entry, hedge price, payout, kind) matches the stored values to 4e-15. The
  forensic re-derivation reconciles to the study 564/564 with max difference 0.
* **-1.03c is not a credible point estimate** (TOO_UNCERTAIN). It is the sum of one real effect and two proxy conventions that push in opposite
  directions: (1) passive entry selects a weaker subset of FIRST79 signals (real, -2.4c vs the raw signal), (2) the stop's *decision* is worth
  +1.65c gross if the hedge fills at the threshold, but the 1-minute proxy charges -2.65c for hedge execution, of which -1.65c is the bar
  aggregation (B opens a trigger bar at ~27.5c and closes it at ~35.2c; the real crossing happened at ~32-34c) and -0.98c is the proxy's one-bar
  wait. Same filled trades, hedge price ladder: threshold fill +1.62c, bar-open aware +1.61c, marketable cross+1c as taker +0.44c, trigger-bar close
  -0.05c, current model -1.03c, hold +0.18c.

## 1. Three cohorts (A: all signals; B: simulated-filled; C: stop)
| cohort | N | wins | losses | win rate | mean entry px | gross hold EV | net hold EV [95% CI] |
|---|---|---|---|---|---|---|---|
| A. ALL FIRST79 signals (incl. outside every window, at signal join-bid px) | 2154 | 1791 | 363 | 0.831 | 80.76 | 2.39 | 2.11 [0.51, 3.71] |
| A. in a trading window (762) | 762 | 632 | 130 | 0.829 | 80.09 | 2.85 | 2.58 [-0.08, 5.16] |
| B. simulated-filled, actual fill prices | 564 | 457 | 107 | 0.810 | 80.57 | 0.46 | 0.18 [-3.06, 3.22] |
| B. same trades valued at the SIGNAL price | 564 | 457 | 107 | 0.810 | 79.88 | 1.15 | 0.87 [-2.40, 4.00] |

C. the 564 filled trades under B32/B34: stop gross -0.54, net -1.03 (section 8).

Fill selection: P(fill | FIRST79 in window) = 0.740; P(win | FIRST79) = 0.829; P(win | FIRST79 and filled) = 0.810
(difference -1.9 pp). The 198 unfilled signals won 0.884 ({"ASK_GT_86": 143, "WINDOW_END": 55}); filled minus unfilled win rate z = -2.62.
So yes: passive 77-83 entry (and the ask > 86 / window-end death rules) drops the strongest continuations and keeps the weaker ones.
Caveat: part of the effect is the proxy's one-minute reaction lag (a join-bid set at a bar close fills only if the NEXT bar's ask low reaches it).

## 2. Signal-to-fill selection by subsequent path (first 10 minutes after the signal bar)
| path | N | P(fill) | avg fill | win rate (all) | win rate (filled) | stop rate | hold net (filled) | stop net (filled) |
|---|---|---|---|---|---|---|---|---|
| continuation_up | 247 | 0.46 | 81.11 | 0.915 | 0.930 | 0.254 | 11.60 | 9.09 |
| flat | 1 | 0.00 | n/a | 1.000 | n/a | n/a | n/a | n/a |
| pullback_1_2 | 124 | 0.76 | 80.41 | 0.911 | 0.904 | 0.362 | 9.74 | 5.59 |
| pullback_3_5 | 142 | 0.89 | 80.59 | 0.831 | 0.841 | 0.468 | 3.27 | 1.55 |
| pullback_gt5 | 248 | 0.93 | 80.36 | 0.702 | 0.696 | 0.791 | -11.07 | -10.18 |

Fill probability rises monotonically with the pullback (0.46 for continuation up, 0.93 for a >5c pullback) and win rate falls (0.915 -> 0.702): maker fills
select deteriorating trajectories. (Path classes use future bars, so they describe selection, not a tradable filter.)

## 3. Stop-conditional recovery
| fill price | N stopped | A wins | A loses | P(A wins \| stop) | P(stop \| A wins) |
|---|---|---|---|---|---|
| 78 | 22 | 8 | 14 | 0.364 | 0.333 |
| 79 | 84 | 52 | 32 | 0.619 | 0.468 |
| 80 | 72 | 52 | 20 | 0.722 | 0.547 |
| 81 | 53 | 37 | 16 | 0.698 | 0.493 |
| 82 | 23 | 14 | 9 | 0.609 | 0.233 |
| 83 | 50 | 34 | 16 | 0.680 | 0.378 |

B32: N=282, A wins 189 (67.0%, 95% ~ 61.5-72.5%), A loses 93.
B34: N=22, A wins 8 (36.4%, 95% ~ 16-57%), A loses 14.
P(stop | winner) = 0.431; P(stop | loser) = 1.000 by construction (a losing A must trade B through 32/34).
Exact fee-adjusted break-even (hedge beats hold when P(A wins | stop) < 1 - (b + maker fee_b)/100): **B32 at 32c: 67.62%** (gross 68%); **B34 at 34c: 65.61%** (gross 66%).
Observed B32 67.0% is AT the threshold (hedging at the trigger price is a wash, +0.6pp); B34 36.4% is far below (stop clearly helps that bucket, N=22 stops).
At the modeled mean hedge price (37.0c / 37.5c) the thresholds drop to 62.6% / 62.1%, so observed recovery is ABOVE them and the stop loses: the 5c of chase is the whole story for B32.

## 4. Hedge P&L arithmetic (asserted)
A77+B34 -11, A78+B34 -12, A79+B32 -11, A80+B32 -12, A81+B32 -13, A82+B32 -14, A83+B32 -15 gross (one contract each; pair cost minus the 100 settlement). Net adds
maker fees on both legs (taker 7% on a B75 exit). Asserted: no A premium double count, no mark-to-market double count, the 100 settlement is applied once, B premium once,
fees once per leg. NOT modeled: partial B fills (one contract per trade, so a partial hedge cannot occur in the proxy).

## 5. Trigger price vs modeled B fill (stopped, paired trades)
| group | N | B trigger-bar close (mean) | B modeled fill (mean) | fill - trigger p50/75/90/95/99 | fill - threshold p50/75/90/95/99 |
|---|---|---|---|---|---|
| all | 304 | 35.2 | 37.1 | 0.0 / 1.0 / 7.0 / 11.7 / 18.0 | 3.0 / 7.0 / 13.0 / 16.0 / 25.9 |
| B32 | 282 | 35.2 | 37.0 | 0.0 / 1.0 / 7.0 / 11.9 / 18.0 | 3.0 / 7.0 / 13.0 / 16.0 / 26.9 |
| B34 | 22 | 36.2 | 37.5 | 0.0 / 1.5 / 4.0 / 4.0 / 11.1 | 2.0 / 4.0 / 8.9 / 12.8 / 13.0 |

Of the -2.65c execution effect: threshold -> bar open -0.01c (only 0.7% of stops gapped across the threshold between bars), bar open -> trigger-bar close
-1.65c (aggregation: B moves ~8c inside the trigger minute), trigger-bar close -> modeled fill -0.98c (the proxy waits one bar and fills only when the next bar's ask low reaches the bid).

## 6. Idealized hedge (same filled cohort)
IDEAL_STOP_GROSS_EV = 2.10c; IDEAL_STOP_NET_EV (actual fee model) = 1.62c [0.32, 3.02]; CURRENT_EXECUTION_STOP_EV = -1.03c; HOLD = 0.18c.
Ideal is positive, modeled execution negative: **the execution assumptions, not the threshold decision, produce the negative sign.** But the ideal gain is concentrated:
B34 bucket 1.14c of the 1.44c total (22 stops, P(win|stop) 36%), B32 only 0.30c (a near-wash at 67% recovery). An ideal fill at exactly 32/34 is also not attainable passively in a rising market.
Hedge price ladder, identical trades: threshold +1.62 | bar-open aware +1.61 | marketable (cross+1c, taker, NOT authorized) +0.44 | trigger-bar close -0.05 | current model -1.03 | hold +0.18.

## 7. Perfect-fill signal diagnostic
RAW_FIRST79 (every in-window signal, A bought at the signal-bar join-bid price, held): N=762, win rate 0.829, EV 2.58c net [-0.05, 5.22] (2.85c gross).
SIMULATED_MAKER_FILLED: win rate 0.810, hold EV 0.18c. The entry algorithm costs 2.39c of the raw edge before any stop. The raw edge itself is small and its CI touches zero.

## 8. Hold vs stop on the identical 564 trades
HOLD gross 0.46 / net 0.18; STOP gross -0.54 / net -1.03; delta net -1.22c [-4.05, 1.80] (gross -1.00c).

## 9. Fees
entry 0.273c; extra hedge fee 0.217c averaged over all trades (0.402c per stopped trade); exit fee 0 (no B75 in the base proxy);
total drag under the stop 0.490c (hold 0.273c). STOP gross -0.54 -> net -1.03;
HOLD gross 0.46 -> net 0.18. Fees cause 0.49c of the -1.03c (gross would be -0.54c) and 0.22c of the -1.22c gap to holding.
The proxy charges fees continuously; Kalshi rounds the fee up per order, immaterial for the real multi-contract orders but not for the one-contract proxy.

## 10. Lanes
| lane | filled | P(fill) | win rate (signals) | win rate (filled) | raw signal hold net | filled hold net [CI] | stop rate | P(win\|stop) | stop net [CI] | ideal stop net | entry-price distribution |
|---|---|---|---|---|---|---|---|---|---|---|---|
| NBA_Q2 | 200 | 0.79 | 0.827 | 0.815 | 2.70 | 0.84 [-4.62, 5.89] | 0.540 | 0.657 | -0.35 [-2.83, 2.26] | 1.73 | {"77": 1, "78": 20, "79": 55, "80": 40, "81": 26, "82": 26, "83": 32} |
| NBA_Q3 | 181 | 0.73 | 0.810 | 0.807 | 0.49 | -0.16 [-6.24, 5.37] | 0.530 | 0.635 | -1.15 [-4.02, 1.65] | 1.93 | {"78": 8, "79": 55, "80": 37, "81": 25, "82": 22, "83": 34} |
| NBA_combined | 381 | 0.76 | 0.819 | 0.811 | 1.61 | 0.37 [-3.70, 4.32] | 0.535 | 0.647 | -0.73 [-2.62, 1.16] | 1.83 | {"77": 1, "78": 28, "79": 110, "80": 77, "81": 51, "82": 48, "83": 66} |
| NCAAB_H1_2 | 99 | 0.70 | 0.845 | 0.808 | 4.10 | -0.18 [-8.23, 7.07] | 0.596 | 0.678 | -3.13 [-6.63, 0.55] | -0.35 | {"78": 7, "79": 18, "80": 21, "81": 23, "82": 10, "83": 20} |
| NCAAB_H2_1 | 84 | 0.71 | 0.856 | 0.810 | 4.86 | -0.21 [-8.67, 8.08] | 0.488 | 0.610 | 0.03 [-4.26, 4.41] | 3.03 | {"77": 1, "78": 3, "79": 15, "80": 17, "81": 17, "82": 11, "83": 20} |

## 11. Minute-bar ambiguity
248 filled trades are unambiguous and 316 ambiguous (56%): every one of the 304 stopped trades is ambiguous, because the trigger minute both crosses the threshold and
(in 301 of them) contains an ask low at or under our bid, so neither the hedge fill price nor whether recovery came first can be established; plus
12 unstopped trades where B touched the threshold intrabar and 2 where the trigger may precede the fill. The 248 "unambiguous" trades are
exactly the never-triggered ones (EV 18.94c, a survivor cohort, not evidence). EV with the ambiguous stopped trades resolved against / for the stop (same trades, entry fixed): conservative -2.11c,
base -1.03c, favorable 1.38c. Also unmodeled: queue position, signal time = a bar close, hedge executability, transient B75, partial fills.

## 12. Waterfall (cents per filled trade; reconciles to 1e-9)
| step | cents |
|---|---|
| RAW FIRST79 hold gross EV (per in-window signal, signal join-bid px) | +2.854 |
| maker-fill selection effect (filled subset only, same px) | -1.702 |
| entry-price effect (signal px -> actual fill px) | -0.695 |
| = HOLD gross EV on filled trades | +0.457 |
| B32/B34 stop-selection effect (ideal fill at threshold, gross) | +1.645 |
| trigger-to-fill hedge execution effect | -2.647 (threshold->open -0.011; open->bar close -1.654; close->modeled fill -0.982) |
| catastrophe / tail effect (B75; none in the base proxy) | +0.000 |
| = STOP gross EV | -0.544 |
| fees (entry 0.273 + extra hedge 0.217) | -0.490 |
| **= FINAL STOP NET EV** | **-1.035** |

## 13. Conclusion
PRIMARY_CAUSE_OF_NEGATIVE_RESULT = **MIXED**: ENTRY_SELECTION (-1.70c gross from fills, -0.70c entry price; z = -2.6) and HEDGE_EXECUTION_MODEL (-2.65c, ~1.65c of it bar aggregation) dominate;
the stop decision itself is +1.65c gross at an ideal fill (mostly the 22-stop B34 bucket); fees -0.49c; no backtest bug. BACKTEST_ARITHMETIC_VERIFIED = YES.
IS_-1.03_A_CREDIBLE_ESTIMATE = TOO_UNCERTAIN (plausible range -2.1c to +1.4c with the ambiguous trades resolved either way; ideal +1.6c; hold +0.18c, CI -3.1 to +3.2).
What would settle it: exact tick paths (feedtape already records live WS top-of-book for every game) to replace the bar-close and one-bar-wait conventions.
