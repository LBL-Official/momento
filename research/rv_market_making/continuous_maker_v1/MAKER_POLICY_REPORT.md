# Continuous maker-only quoting on team totals: results

Research simulation, 2026-11-11. Historical replay of 133 NBA games (2026-10-20 to 2026-11-09). Every game is
research-exposed, including the six of 2026-11-10 that were "unseen" in the earlier study. No live order.
Every simulated order is post-only. Full tables: `out/REPORT_tables.md`, `ALPHA_LEADERBOARD.csv` (645 rows).

## Answer

**No maker-only policy is profitable. The cross-market residual is worth about $6 per game to a quoting
business, and that takes it from a clear loss to break-even, not to profit.**

* 645 policy × fill-rule × split cells (37 policies). None has a 95% interval above zero. No policy has a positive
  mean under any fill rule.
* The ordinary two-sided maker loses $6.75 per game (−9.07, −4.46). The residual-aware maker loses $0.92
  (−3.92, 2.32). The paired difference is **+$5.83 (3.03, 8.80)**. Placebo residuals (sign randomised, sign
  flipped, 20 minutes old) give −$0.44, −$4.80, −$0.44 against the ordinary maker.
* The business makes money on completed round trips (+$11.41 per game, 6.8¢ per YES+NO pair) and loses it on the
  contracts it can never exit passively (−$12.33 per game: 65 contracts at −19¢ each).
* Being better placed in the queue does not help. Under a fill rule that gives the maker a proportional share of
  every trade at its price, every policy does **worse** (residual-aware −$3.72).
* The binding constraint is **adverse selection of inventory that cannot be closed without a taker order**, at
  the reaction speed simulated (one-second decisions, half-second order latency). It is not signal size, queue
  position, fees or model error.

## 1. The five strategies, same games, same risk limits

Size 5 per quote; soft / hard inventory 5 / 15 per strike; band 20–80¢; run-off in the last two minutes;
decisions every second; orders live 0.5 s later. Net $ per game, 95% game-clustered interval.

| strategy | CONS (trade-through fills only) | BASE (back of displayed queue) | SHARE (proportional share at the touch) |
|---|---|---|---|
| **S0** ordinary maker: join the touch, inventory skew, pause after a score | −6.75 (−9.07, −4.46) | −6.94 (−9.57, −4.55) | −12.32 (−15.34, −9.37) |
| **S1** residual-aware: S0 + favoured side one tick in, exposed side off when the residual is ≥ 1.5¢ | **−0.92 (−3.92, 2.32)** | −0.64 (−3.77, 2.68) | −3.72 (−7.13, −0.23) |
| **S2** fair-value quoting: quotes at `mid + 0.33·x ± 3¢`, inventory shift | −10.48 (−13.63, −7.18) | −10.23 (−13.54, −6.83) | −11.57 (−14.84, −8.50) |
| **S3** inventory maker: S1 + post-only hedges in total and margin | −4.90 (−7.48, −2.41) | −4.37 (−7.01, −1.60) | −7.21 (−10.28, −4.13) |
| **S4** combined: fair value + cancellation + pause + hedges | −7.77 (−10.26, −5.36) | −7.05 (−9.58, −4.53) | −7.39 (−9.87, −4.93) |
| one-sided: quote only the favoured side (residual ≥ 1.5¢) | −0.86 (−1.80, 0.04) | −0.81 (−1.82, 0.17) | −2.97 (−4.20, −1.75) |
| one-sided, residual ≥ 3¢ only (added after the state map) | −0.26 (−0.80, 0.29) | −0.18 (−0.74, 0.37) | – |

| per game, CONS | S0 | S1 | S2 | S3 | S4 |
|---|---|---|---|---|---|
| net $ per quoting hour | −2.94 | −0.40 | −4.57 | −2.13 | −3.40 |
| ¢ per submitted order / per filled order | −0.018 / −5.8 | −0.003 / −1.0 | −0.024 / −10.7 | −0.015 / −2.1 | −0.022 / −3.8 |
| orders submitted / filled | 37,176 / 0.31% | 32,455 / 0.30% | 42,874 / 0.23% | + hedges / 0.73% | + hedges / 0.59% |
| contracts | 508 | 401 | 394 | 401 | 288 |
| spread captured, ¢ per contract | 3.34 | 3.33 | 3.96 | 3.33 | 3.74 |
| adverse move 60 s / 300 s, ¢ | −3.64 / −3.16 | −2.57 / −2.10 | −4.17 / −3.71 | −2.57 / −2.10 | −3.16 / −2.67 |
| edge to 300 s at mid, $ | +0.93 | +4.95 | +0.98 | +4.95 | +3.08 |
| carry after the first minute, $ | −5.23 | −3.97 | −9.63 | −7.96 | −9.46 |
| peak capital $ / return on it | 35 / −19% | 39 / −2.4% | 43 / −25% | 99 / −5.0% | 91 / −8.6% |
| worst game / mean drawdown, $ | −64.78 / 18.8 | −45.17 / 19.1 | −91.77 / 24.4 | −58.88 / 18.6 | −68.76 / 19.9 |

Orders are re-priced constantly (the touch moves): about 35,000 submissions per game for 400–500 contracts.
Fill rate per order is 0.3%.

## 2. Where the cash goes

Average-cost attribution of the final book: YES and NO of the same contract net to $1 (a completed round trip);
whatever is unmatched settles.

| per game, CONS | ordinary (S0) | residual-aware (S1) | one-sided | touch-joiner, no limits |
|---|---|---|---|---|
| completed round trips | +$8.51 (7.04, 10.00): 223 pairs at +3.8¢ | **+$11.41 (9.53, 13.32)**: 168 pairs at +6.8¢ | +$1.82: 69 at +2.6¢ | +$16.34: 205 at +8.0¢ |
| unmatched inventory at settlement | −$15.26 (−16.90, −13.66): 63 contracts at −24¢ | **−$12.33 (−14.36, −10.19)**: 65 at −19¢ | −$2.68: 13 at −21¢ | −$24.48: 145 at −17¢ |
| net | −$6.75 | −$0.92 | −$0.86 | −$8.14 |

Under SHARE the maker completes 60–70% more round trips at a lower margin and is left with more unmatched
inventory at a worse price: S1 +$15.36 and −$19.07.

**The contracts that never find a passive exit are not a random sample.** They are the ones the market moved
away from. One in six contracts bought ends up there and loses about three times what a round trip earns.

## 3. What the residual does (Hypotheses A, B, D)

Paired, same games, CONS; in brackets the same comparison under BASE.

| change | net $ per game | of which edge to 300 s |
|---|---|---|
| S1 residual-aware − S0 ordinary | **+5.83 (3.03, 8.80)** [+6.30 (3.37, 9.20)] | +4.01 (2.98, 5.08) |
| cancellation of the exposed side only | +6.29 (4.06, 8.62) | +3.08 |
| skew only | +4.50 (2.20, 6.81) | +3.76 |
| one-sided − S0 | +5.89 (3.90, 7.90) | +0.17 |
| at the money only: residual-aware − ordinary | +3.79 (1.76, 5.86) | +2.12 |
| fair value with the residual − fair value without | +2.32 (1.23, 3.40) | +1.91 |
| real − sign-randomised residual | +6.27 (3.06, 9.50) | +3.66 |
| real − sign-flipped | +10.63 (6.47, 14.88) | +7.23 |
| real − 20-minute-old | +6.27 (3.92, 8.54) | +3.46 |
| flexible − normal estimator | +0.23 (−0.90, 1.32) | |
| threshold 1.0¢ or 2.5¢ instead of 1.5¢ | −0.32, −0.39 | |

* **B is the mechanism.** The value comes from *not quoting* the side the residual marks as exposed. Per
  contract the adverse move in the first minute falls from −3.64¢ to −2.57¢. Spread captured is unchanged.
* The improvement is the same size on a five-second clock (+5.64, CI 2.74 to 8.40) and under every fill rule.
* On the test split alone it is +1.95 (−3.87, 7.44): same sign, not significant with 31 games.
* **A fails.** Orders that were already resting before the residual formed received 13 favourable contracts per
  game, against 88 for orders placed after it. The touch moves, so a resting order rarely keeps its price long
  enough. Per order-hour its favourable fills are a seventh as frequent.
* **D** (the residual as a way to collect spread): yes at the mid, no in cash. Edge to 300 s rises from +$0.93
  to +$4.95 per game; carry gives most of it back.

## 4. Variants (Part 4 tests)

| variant against its matched baseline | net $ per game |
|---|---|
| one tick **inside** the touch, no signal | −5.67 (−8.77, −2.38); twice the volume, the same per-contract loss |
| one tick inside, residual-aware | −3.16 (−5.04, −1.32) |
| one tick **behind** the touch | +4.77 (3.29, 6.24); half the volume; still −$2.12 net |
| re-post every 10 s (gives up queue priority) | +0.02: orders almost never hold a price for 10 s |
| pause 10 s after a score change | +0.14 (−0.79, 1.01) |
| 5 s decisions instead of 1 s | −1.28 (S0), −1.47 (S1) |
| compensation 2¢ instead of 3¢ in fair-value quoting | −4.27 (−5.35, −3.20) |
| maker hedges in total and margin | −3.98 (−7.03, −1.09) |
| wings only / at the money only (ordinary maker) | +2.70 / +2.10 |

Moving **away** from the touch helps and moving toward it hurts: the fills nearest the touch are the most toxic.

## 5. Which states pay? (Q7)

Simulated touch-joiner with no inventory limit, value of each fill **at settlement** (¢ per contract), CONS.
Mid-marked edge at 300 s is shown beside it because the two disagree.

| state | contracts per order-hour | edge at 300 s (mid) | value at settlement | $ per game |
|---|---|---|---|---|
| all | 7.2 | +0.66 | −1.47 | −8.14 |
| residual strongly against (≤ −3¢) | **23.9** | −1.03 | −6.52 | −6.33 |
| against | 10.2 | −0.41 | −1.09 | −0.91 |
| neutral | 5.2 | +0.95 | −1.22 | −3.32 |
| favourable | 7.1 | +1.09 | +1.71 | +0.99 |
| strongly favourable (≥ 3¢) | 10.6 | +4.07 | **+3.32** | +1.43 |
| favourable, quiet, at the money | 10.5 | +2.08 | +3.93 | +2.22 |
| spread ≤ 2¢ | 10.1 | −2.07 | −3.02 | −4.80 |
| spread 3–4¢ | 6.9 | −0.64 | −2.63 | −3.65 |
| spread 5–6¢ | 5.6 | −0.55 | −0.37 | −0.33 |
| spread ≥ 7¢ | 6.7 | **+4.94** | +0.38 | +0.63 |
| within 10 s of a score change | 8.1 | +0.67 | −2.18 | −1.65 |

* A quote is hit 4.6 times as often when the residual is against it as when it is neutral. That is the adverse
  selection, measured.
* Only **favourable-residual fills** have positive value at settlement: +1.7¢ and +3.3¢, on about 100 contracts
  per game at this size, roughly +$2.4 per game before the exits that fail.
* **Wide books look profitable at the mid (+4.9¢) and are not at settlement (+0.4¢).** The mid of a 7¢-wide book
  is not a price anyone can get.
* A policy that quotes only in the favourable states was run after seeing this table (one-sided, residual ≥ 3¢):
  −$0.26 per game (−0.80, 0.29), 64 contracts. Break-even again: its exits fail too.

## 6. Reconciliation with real makers

Real resting orders on these contracts did well in the minutes after being filled: +1.75¢ per contract at 300 s
(1.30, 2.23) on 39,000 contracts per game (`MICROSTRUCTURE_REPORT.md` §2). The simulated joiner does not:

* Half of real maker volume is filled at prices **worse for the taker than the touch one second earlier**
  (+3.4¢ at 300 s). Those makers had already moved their quotes. Fills at the displayed touch earned +0.3¢.
* At settlement the real makers' result is +1.5¢ (−1.1, 4.3): not distinguishable from zero either.
* So the profitable maker flow belongs to whoever re-prices fastest after the market moves, and even that is
  only demonstrable at the mid.

## 7. Critical questions

| | |
|---|---|
| Q1 right variable? | Location residual, distribution-free estimator. Width disagreement is a separate, slower variable (`JOINT_VALUE_REPORT.md`) |
| Q2 continuous vs event-triggered? | Continuous quoting fills the favourable side about 40 times as often as the episodic design, and converts the same signal into the same break-even. Pre-positioned orders do not get the favourable fills |
| Q3 enough to make liquidity provision profitable? | No. It removes a third of the adverse move and $5.83 of a $6.75 loss |
| Q4 portfolio-level strategy? | Inventory accounting removes the simultaneous-fill problem. Passive hedges cost $3.98 per game. Still unprofitable |
| Q5 conditions for profit? | A passive exit for the 65 contracts per game that now settle at −19¢, or not acquiring them. Queue share at the touch is not it |
| Q6 width premium? | Weak evidence of real overpricing of team-total wings; not tradable at this sample size |
| Q7 which states pay? | Favourable residual only (+1.7 to +3.3¢ at settlement per fill); wide books only at the mid |
| Q8 most important missing capability? | An event-driven, sub-second re-pricing engine and the exchange's response to real orders. The archive cannot say whether faster cancellation would have avoided the unmatched inventory |
| Q9 viable? | **Not demonstrated.** A real, replicated pricing relationship that a maker-only book at one-second speed turns into break-even |

## 8. Strongest remaining hypothesis

**H-FAST.** The unmatched inventory comes from quotes that were stale for 0.5–1.5 s when the market moved. A
maker that cancels within about 100 ms of a move in the total or margin ladder (the residual's inputs) avoids
most trade-through fills, keeps the favourable ones, and is profitable. Evidence for: moving one tick away from
the touch is worth +$4.77; the residual-driven cancellation is worth +$6.29; real makers' profitable fills are the
ones made after they had re-priced. Evidence against: going from 5 s to 1 s decisions was worth only $1.3–1.5.

It cannot be tested on a one-second panel with a half-second latency floor. It needs an event-driven replay on
the raw tape and, to mean anything, real resting orders (`FORWARD_PROTOCOL.md` §5). It is the one experiment
worth doing next, and it should be expected to fail unless the latency actually available is well under a second.

## 9. Validation status

* Selection used train + validation under CONS; the best cell there was 0.00 (−3.60, 3.85). On the test split
  the frozen policies gave −2.92 and −3.88.
* The six late games: residual-aware −6.72 (−27.3, 13.2), ordinary −1.88 (−14.3, 8.7). Six games say nothing.
* Power: the paired effect needs about 90 new games at its development size and about 260 at half of it;
  a $1 per game profit would need more than 2,500. Sixty games is an interim look, not a test.
* Not validated by any of this: actual queue priority, fills of quotes placed inside the touch, other makers'
  reaction, market impact. A no-order shadow cannot supply them.
