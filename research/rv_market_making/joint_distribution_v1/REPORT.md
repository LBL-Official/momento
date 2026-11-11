# Joint-distribution relative-value market making on Kalshi NBA: result

Research simulation, 2026-11-11. No order was submitted. Data: the cloud ingestor's archive (normalized top-of-book,
public trade prints, market status, league game state), 137 NBA games from 2026-10-20 to 2026-11-10 with a usable
live window, plus 6 games that tipped after the development extract. Full tables: `out/REPORT_tables.md`.
Mathematics: `docs/MATH.md`. Replay: `viewer/index.html`.

## Answer

1. **The mispricing is real at the mid and it is not tradable with the instruments and costs available.**
   A sensitivity-balanced basket entered and closed at mid makes +$0.45 per basket of 10 primary contracts
   (95% CI 0.42 to 0.49, 1,051 baskets, 90% positive, median 75 s). All of it is the team-total contract; the total
   and margin hedges contribute +$0.02.
2. **A maker cannot acquire the mispriced leg.** Joining the bid on the team-total contract fills in 1–2% of
   episodes within 120 s (2% when improving the touch by a cent; 3–5% at random times). The hedges fill 36% of the
   time. The basket is complete in under 1% of episodes. What a maker ends up holding is hedge legs without the
   position they were meant to hedge.
3. **No strategy has positive net P&L.** 93 strategy × threshold cells, three fill scenarios. Net per initiated
   basket ranges from +$0.02 (95% CI −0.00 to 0.04, a strategy that trades 24 times in 1,799 episodes) to −$2.35.
   One cell of several hundred has a CI above zero, on the training split only. The frozen specification is
   negative or indistinguishable from zero on the test split and on the 6 unseen games.
4. **Exact settlement arbitrage exists, rarely, and is not harvestable.** 372 of 142,121 scanned snapshots
   (0.26%) had a basket costing less than its guaranteed payout, in 132 separate windows. Only 39 windows show at
   least one whole contract on every leg; 19 can still be completed half a second later, for $1.44 in total across
   137 games. Baskets that fill only partly lose more than that.

Recommendation: do not build this. The one design not tested here, and the only one the evidence leaves open, is a
standing two-sided quote in the team-total ladders that is skewed by the residual (section 8).

## 1. What was built

| piece | file | what it does |
|---|---|---|
| payoff lattice | `jd/payoff.py` | exact YES/NO payoff of every contract on every final score; about 2,400 atoms per game |
| arbitrage scanner | `jd/arb.py`, `scripts/s02` | linear programme, exact (row generation checked against the full programme) |
| distributions | `jd/dist.py`, `scripts/s03`, `s04` | fits A (total + margin), B (team totals), C (joint), D (pregame-anchored live model) |
| baskets | `jd/basket.py` | single leg, naive (1, ½, ½), sensitivity-balanced, LP-optimised with terminal-payoff floor |
| execution | `jd/sim.py`, `jd/engine.py` | post-only maker orders under three queue scenarios, taker orders, legging, exits, settlement |
| tests | `tests/test_core.py` | 8 tests: identities, LP exactness, fit recovery, touch ≠ fill, queue, post-only |

Fill scenarios: CONS = filled only when a print trades through our price; BASE = back of the displayed queue, which
shrinks only by prints at our price; OPT = also treats every size reduction ahead as a cancellation. Orders arrive
0.5 s after the decision and are rejected if they would cross.

Fees as verified by the v1 study: taker `0.07·P·(1−P)`; maker `0.0175·P·(1−P)` on spread, total and winner
series; no maker fee on team totals.

## 2. Payoff relationships (derivation in `docs/MATH.md`)

* `H = (T+M)/2` holds for points, not for contracts. A (1, −½, −½) basket of `1{H>h}, 1{T>t}, 1{M>m}` settles
  anywhere in {−1, −½, 0, ½, 1}.
* Exact relations are implications: `T > t` and `M > m` ⇒ `H ≥ ⌈(⌈t⌉+⌈m⌉)/2⌉`, so YES `H>h` + NO `T>t` + NO `M>m`
  pays at least $1. In play, `H ≥` current home score adds more.
* These are Fréchet bounds. Measured on the at-the-money strike every 5 minutes (15,923 observations): the bound
  on a contract from the **other variables** sits 39–44¢ below its bid; the two-sided no-arbitrage band from the
  other variables is 81–89¢ wide. The band from all other contracts (own ladder included) is 15–27¢ wide. Cross-market
  logic alone therefore says almost nothing about a mid-game price.
* No arbitrage ⇔ one joint score distribution prices every contract inside its bid/ask (LP duality). The scanner
  and the joint fit are the same problem.

## 3. Exact-arbitrage scan

137 games, tip − 30 min to final, every 10 s, all contracts at taker prices with fees.

| | |
|---|---|
| snapshots solved | 142,121 |
| cheapest way to lock $1, median | $1.0121 (a YES and NO of one contract) |
| snapshots with a lock below $1 | 372 (0.26%), all in play, in 69 games |
| windows (consecutive snapshots) | 132: 71 seen once, 61 for ≥ 20 s, 21 for ≥ 60 s, longest 260 s |
| structure | 79 inside one ladder (monotonicity), 53 across variables |
| period | Q1 3, Q2 21, Q3 30, Q4 78 (50 in the last 2 minutes) |
| locked per $1 unit | median 0.5¢, 90th percentile 5.6¢ |
| windows with ≥ 1 whole contract displayed on every leg | 39 |
| positive after fees rounded up to the cent per leg | 19 at one unit; 24 at displayed size, $22.46 in total |
| score corrections in the feed | 91 decreases, largest 3 points (the scanner assumes scores can fall by 3) |

Most windows rest on a quote for a fraction of a contract (93 of 132), or last one snapshot.

**Acquisition, one unit per window, settled at the real result whatever filled:**

| route | complete | total net | losing windows | worst |
|---|---|---|---|---|
| all legs IOC at the detected price, 0.5 s later | 19 of 132 | +$5.10 | 64 | −$1.13 |
| the same, 2 s later | 11 | −$3.64 | 68 | −$2.29 |
| scarcest leg first, the rest only if it fills | 18 | −$0.47 | 35 | −$1.13 |
| all legs resting at the bid for 60 s (CONS / BASE) | 4 | −$5.44 / −$5.67 | 37 / 43 | −$3.74 |

The +$5.10 is $1.44 from the 19 complete baskets and $3.65 of settlement luck on 109 incomplete ones. The six
unseen games show 9 windows, all inside one ladder, none complete, none positive after rounded fees.

### Worked tickets (`out/arb_examples.json` has all 132, each with its case table)

**A. CHI @ MIL, 2026-10-23 22:42:07Z, Q4 4.6 s left, MIL 125 – CHI 130. Clean three-leg arbitrage; not acquired.**

| leg | settles YES if | side | price | displayed |
|---|---|---|---|---|
| `KXNBATEAMTOTAL-26OCT23CHIMIL-CHI131` | CHI points > 130.5 | YES | 36¢ | 40 |
| `KXNBASPREAD-26OCT23CHIMIL-CHI4` | CHI wins by > 3.5 | NO | 3¢ | 68.8 |
| `KXNBATOTAL-26OCT23CHIMIL-257` | total > 256.5 | NO | 42¢ | 2 |

Cost $0.8452 with fees ($0.86 with fees rounded up). Minimum settlement $1.00 over every score with MIL ≥ 122,
CHI ≥ 127. Proof: if CHI ≥ 131 leg 1 pays. Otherwise CHI ≤ 130; if CHI wins by 3 or less (or loses) leg 2 pays.
Otherwise CHI wins by 4 or more with CHI ≤ 130, so MIL ≤ 126 and the total ≤ 256: leg 3 pays. Locked 15.5¢; two
units displayed, $0.29. Half a second later the 36¢ offer was gone (245 contracts traded there in 10 s). Legs 2
and 3 filled. Final 125–132: both lost. **Result −$0.47.** Resting bids: the same two legs fill, −$0.40.

**B. UTA @ MEM, 2026-10-22 02:35:47Z, Q4 1:08, MEM 120 – UTA 101. Largest at size; one leg missed.**
NO `MEM122` 32¢, NO `MEM124` 51¢, YES `SPREAD MEM20` 22¢, YES `SPREAD MEM24` 6¢, YES `TOTAL 225` 46¢, YES
`TOTAL 229` 30¢. Cost $1.9508, guaranteed $2.00, 59 units displayed, $2.88 after rounded fees. At 0.5 s the
`TOTAL 225` offer (size 59) was gone; five legs filled. The incomplete basket happened to settle at $2.00:
**+$0.53 by luck, not by construction.**

**C. PHI @ NYK, 2026-10-21 02:00:02Z, Q4 7.7 s, NYK 100 – PHI 106. Completed.**
NO `NYK103` 75¢, NO `SPREAD PHI3` 7¢, YES `TOTAL 209` 12¢. Cost $0.9651, guaranteed $1.00. If NYK ≤ 102 leg 1
pays; otherwise NYK ≥ 103 and PHI ≥ 103, so either PHI wins by 2 or less (leg 2) or the total is ≥ 209 (leg 3).
All three filled at 0.5 s: **+$0.035 per unit**, 31 units displayed, $1.07. At 2 s the total leg was gone.

**D. GSW @ PHX, 2026-10-25 04:28:07Z, Q4 2:35. Largest loss.** Six legs, cost $1.8355, guaranteed $2.00. Two legs
vanished within 0.5 s (2,093 and 1,667 contracts printed on them in 10 s). The four that filled settled at zero:
**−$1.13.**

**Maker acquisition.** If every leg filled at its bid these baskets would cost far less ($0.63 for A), but the leg
that creates the arbitrage is the one nobody will sell at the bid: 4 of 132 complete in 60 s. A resting bid inside
the spread that would be an arbitrage when hit (`L > bid`) exists on 0.5% of total/margin and 4% of team-total
at-the-money observations, almost all when the book is one-sided late in a game.

## 4. Joint distributions (74,149 in-play observations, 137 games)

Typical in-play widths: σ_T 12.8, σ_M 10.6, σ_H ≈ σ_A 8.9 points (pregame about 18, 13.6, 11.5).

| disagreement | measurement | reading |
|---|---|---|
| mean | `H+A−T`: 10–90% −0.85 to +0.93 pt, significant 42% of the time. Team residual ≥ 1 pt with z ≥ 2: 5.4% (home), 4.9% (away) of the time; ≥ 1.5 pt: 1.9% | real, short-lived: 62% still ≥ 1 pt after 15 s, 45% after 60 s, 30% after 5 min |
| variance | `(σ_H²+σ_A²) / ((σ_T²+σ_M²)/2)` median 1.14, significantly above 1 69% of the time, below 1 1% | team-total ladders price about 14% more variance, in every quarter |
| tails | team-total upper tail +4.3¢ / +4.5¢ above the joint fit, lower tail −3.1¢; half-spread there 4.1–4.7¢ | wide tail quotes, not a tradable edge |
| skew | positive in the total (55% of the time) and team-total ladders (28–30%), none in the margin | the normal is too thin on the right |
| correlation | ρ(H, A): 0.16 implied by A and B, 0.20 in C, 0.23 in D | consistent; nothing to trade |
| logical | section 3 | rare, end of game |

Joint fit C lies outside the bid/ask on 29–36% of team-total body strikes (half-spread 3.8¢) and 37–62% of
total/margin strikes (half-spread 1.0¢): a five-parameter normal does not fit a 1¢ market, χ²/dof median 7.7.
That is model error, not mispricing, and it is why the LP-optimised basket, which buys every deviation from C,
does worst.

Live model D (trained on 60 games): anchor = sportsbook closing consensus for 125 games (Action Network, ≥ 3
books, ≤ 45 min before tip), Kalshi pregame fit for 12. **No point-in-time Pinnacle history exists for these games.**
Sportsbook minus Kalshi pregame: mean absolute 0.53 pt (total), 0.51 pt (margin). D's standardised residuals out of
sample: sd 1.04 / 0.90 (validation), 1.12 / 0.87 (test). Brier score on contracts priced 15–85¢: D is worse than the
market in 9 of 12 split × ladder cells and never better by 2 standard errors. D adds nothing to the market price.

## 5. The rubber-band basket, frictionless

Episode: a team's team-total mean differs from the total/margin-implied mean by ≥ 1.0 pt with z ≥ 2, in play.
1,799 episodes in 133 games; a basket can be built in 1,051 (primary contract priced 12–88¢, spread ≤ 8¢).

| basket | episodes | cost | cost to cross | mid → mid to convergence (95% CI) | positive | primary / hedges | settlement at mid (CI) | settlement sd | residual Δ |
|---|---|---|---|---|---|---|---|---|---|
| single leg | 1,215 | $5.30 | $0.23 | +$0.45 (0.41, 0.50) | 74% | 0.45 / – | +$0.34 (0.04, 0.61) | $4.43 | 0.42 |
| naive (1, ½, ½) | 1,052 | $10.53 | $0.36 | +$0.46 (0.41, 0.49) | 90% | 0.44 / 0.02 | +$0.30 (0.03, 0.54) | $3.61 | 0.15 |
| sensitivity-balanced | 1,051 | $11.68 | $0.38 | +$0.45 (0.42, 0.49) | 90% | 0.43 / 0.02 | +$0.38 (0.11, 0.65) | $3.76 | 0.02 |
| LP-optimised | 1,714 | $27.35 | $1.06 | +$1.07 (1.00, 1.14) | 93% | – | +$0.90 (0.46, 1.35) | $7.85 | 0.08 |
| sensitivity-balanced, control times | 1,360 | $11.89 | $0.32 | +$0.06 (0.04, 0.07) | 61% | 0.05 / 0.01 | +$0.11 (−0.12, 0.36) | $3.61 | 0.02 |

* The residual closes in every episode and the basket gains at mid in 90%: convergence does reprice the portfolio.
* The hedges remove the direction (positive share 74% → 90%, score-shock variance 12–16% lower) and add no profit.
* First-order neutral is not payoff-neutral: a $11.68 basket has a settlement standard deviation of $3.76.
* Gross edge $0.45 against $0.38 to cross once, before fees. Entering and leaving as a taker costs about $1.37
  (two crossings $0.76, fees $0.61).

## 6. Execution: net dollars per initiated basket (threshold 1.0 pt, BASE fills, 1,799 episodes)

| strategy | traded | complete | primary filled | net per initiated (95% CI) | total |
|---|---|---|---|---|---|
| single leg, join, passive exit | 33 | 2% | 2% | +$0.013 (−0.006, 0.033) | +$24 |
| sens-balanced, primary first then hedges, passive exit | 24 | 0% | 1% | +$0.015 (−0.004, 0.034) | +$27 |
| single leg, **take** entry, passive exit else settle | 1,215 | 57% | 59% | +$0.002 (−0.138, 0.148) | +$4 |
| sens-balanced, all legs at once, passive exit | 582 | 0% | 1% | −$0.061 (−0.114, −0.010) | −$110 |
| sens-balanced, take primary, quote hedges, passive exit | 1,051 | 9% | 51% | −$0.063 (−0.191, 0.069) | −$113 |
| naive, all legs at once, passive exit | 585 | 0% | 2% | −$0.064 (−0.108, −0.020) | −$115 |
| sens-balanced, hedges first | 530 | 0% | 0% | −$0.074 (−0.121, −0.022) | −$134 |
| single leg, patient 600 s bid, passive exit | 311 | 17% | 17% | −$0.117 (−0.199, −0.034) | −$211 |
| sens-balanced, all legs, taker hedge completion + taker exit | 582 | 0% | 1% | −$0.113 (−0.131, −0.095) | −$204 |
| LP-optimised, all legs at once, passive exit | 811 | 1% | 16% | −$0.270 (−0.451, −0.094) | −$486 |
| LP-optimised, inventory-aware re-solve every 15 s | 796 | 0% | 11% | −$0.347 (−0.519, −0.172) | −$624 |
| single leg, taker in and out | 1,215 | 57% | 59% | −$0.258 (−0.319, −0.195) | −$465 |
| sens-balanced, taker in and out | 1,051 | 46% | 51% | −$0.577 (−0.648, −0.511) | −$1,038 |
| LP-optimised, taker in and out | 1,714 | 52% | 83% | −$2.347 (−2.547, −2.141) | −$4,222 |
| no trade | – | – | – | 0 | 0 |

CONS and OPT leave every conclusion unchanged (`out/REPORT_tables.md` T4). Every strategy, threshold, scenario and split
is in `out/leaderboard.csv`.

**Fills and adverse selection (passive entry fills, mark-out = mid after the fill minus the fill price):**

| orders | primary fill | hedge fill | mark-out 30 s | mark-out 120 s |
|---|---|---|---|---|
| team-total bid, signal episodes (35 fills) | 2% | – | +1.3¢ | +3.3¢ |
| team-total bid, random times (62 fills) | 3% | – | −2.8¢ | −2.9¢ |
| sens-balanced legs, signal (806 fills, almost all hedges) | 1% | 36% | −1.2¢ | −1.3¢ |
| sens-balanced legs, random times (1,311 fills) | 3% | 46% | −1.5¢ | −1.5¢ |
| LP-optimised legs, signal (1,259 fills) | 16% | 23% | −1.0¢ | −0.7¢ |

The residual does identify good team-total fills (+3.3¢ against −2.9¢), and signal episodes lose less than control
episodes in every strategy. But the good fills are 35 in 1,799 episodes: when the bid is cheap, nobody sells to it.
A bid left for 600 s fills 17% of the time and loses, because it is filled after the price has moved through it.
Total and margin fills cost 1.2–1.5¢ each in adverse selection plus the maker fee.

### Example baskets (sensitivity-balanced, all legs quoted at once, passive exit; all in the viewer)

| game, clock | what filled | exit | net |
|---|---|---|---|
| MIA @ GSW 11-05, Q4 5:14 | all three: NO `MIA106` ×10 @42, YES `TOTAL 225` ×7 @45, NO `SPREAD GSW13` ×6 @42 | all sold passively at 41 / 56 / 59 | **+$1.58**, from the hedges; the mispriced leg lost 1¢ |
| HOU @ SAS 10-23, Q4 3:14 | all three: NO `SAS113` ×10 @33, YES `TOTAL 228` ×12 @50, YES `SPREAD SAS2` ×14 @37 | hedges sold at 51 / 21, primary settled a winner | **+$4.38** |
| PHX @ POR 10-21, Q1 1:51 | all three | total sold at 52; the rest settled | **+$0.90** |
| PHX @ POR 10-21, Q3 12:00 | primary unfilled; hedges YES `TOTAL 224` ×6 @47, NO `SPREAD POR34` ×6 @50 | no exit fill, settled | **−$5.87** |
| BOS @ DET 10-20, Q4 8:36 | primary unfilled; NO `TOTAL 229` ×7 @49, NO `SPREAD DET2` ×11 @82 | total sold at 47, spread settled a loser | **−$9.25** |
| TOR @ MIN 10-25, Q3 11:28 | YES `TOR98` ×10 @74 and one hedge | hedge sold at 36, primary settled a loser | **−$8.04** |

## 7. Validation

Chronological split by game (the v1 split). The four games of 2026-11-10 that were in the shared data directory
without settled results are excluded from every development table.

| frozen on train + validation (BASE) | dev n | dev | test n | test CONS | test BASE | 6 unseen games (BASE) |
|---|---|---|---|---|---|---|
| best maker-only: sens-balanced, all legs, passive exit @ 2.0 pt | 311 | +0.032 (−0.070, 0.131) | 45 | +0.111 (0.000, 0.308) | +0.063 (−0.102, 0.298) | −0.098, n = 9, 1 traded |
| best mixed: sens-balanced, take primary, taker hedge, settle @ 2.0 | 311 | +0.151 (−0.107, 0.452) | 45 | +0.044 (−0.516, 0.649) | +0.046 (−0.527, 0.693) | −0.347, n = 9 |
| best taker entry: single leg, take, passive exit @ 2.0 | 311 | +0.063 (−0.141, 0.265) | 45 | +0.107 (−0.459, 0.875) | +0.107 (−0.465, 0.873) | −0.126, n = 9 |
| declared: sens-balanced, all legs, passive exit @ 1.0 | 1,457 | −0.072 (−0.130, −0.012) | 342 | −0.037 (−0.174, 0.095) | −0.017 (−0.121, 0.091) | −0.077 (−0.290, 0.241), n = 57 |
| declared: LP-optimised, all legs, passive exit @ 1.0 | 1,457 | −0.284 (−0.495, −0.085) | 342 | −0.254 (−0.658, 0.209) | −0.209 (−0.579, 0.155) | −0.167 (−0.809, 0.377), n = 57 |
| declared: take primary, taker hedge, passive then taker exit @ 1.0 | 1,457 | −0.485 (−0.544, −0.430) | 342 | −0.480 (−0.580, −0.372) | −0.461 (−0.566, −0.356) | −0.363 (−0.552, −0.057), n = 57 |

* 93 strategy × threshold cells were compared on the development games. The three "best" rows are the top of a
  noisy ranking; none has a CI above zero. The mixed row's +0.151 is one +$31 outlier in 311 episodes (a basket with
  an oversized hedge from a degenerate late-game fit).
* All 137 development games were already used by the v1 study for other hypotheses. The 6 unseen games are
  too few to confirm or reject anything on their own; they agree in sign with the declared strategies.
* Specification: `out/frozen_spec.json` (sha256 `b9005bbe…0733`). Success criterion written before the forward run:
  CI lower bound above zero under BASE and CONS on at least 60 unseen games and 150 episodes.

## 8. The central hypothesis, point by point

| question | finding |
|---|---|
| Do relative-value discounts exist? | Yes. ≥ 1 pt and significant about 5% of the time per team |
| Do they exceed estimation uncertainty? | Yes for the mean (z ≥ 2 by construction). No for anything that needs ρ or σ_H/σ_A |
| Can all legs be filled? | No. Complete basket in < 1% of episodes; the mispriced leg fills 1–2% |
| Does convergence produce portfolio gains? | Yes at mid: +$0.45, 90% positive |
| Can the residual converge without a gain? | In 10% of baskets |
| Does the basket stay hedged in scoring shocks? | Partly: 12–16% less variance than the single leg; settlement sd $3.76 on $11.68 |
| Can exits be completed? | Passive exits on the team-total leg rarely fill; the position is carried to settlement |
| Do profits survive fees, slippage, inventory? | No |
| A. exact arbitrage | exists, small, a race for one stale quote; losing when incomplete |
| B. statistical convergence | real, about 4¢ per contract, inside a 4–8¢ spread |
| C. hedge route | taker completion of the hedge costs more than the risk it removes (−$0.11 against −$0.06) |

## 9. What cannot be established from this archive

* True queue position, cancellations ahead of us, and how other makers react to a quote of ours. The three
  scenarios bracket the first two; the third is unknown.
* Fills of an order that improves the touch are inferred from prints at the old touch.
* Depth beyond the best level was not used. Displayed size at the touch is taken as executable only at the price
  and time checked, and only up to that size.
* Market impact. Fee rounding on small orders (both exact and rounded-up fees are reported).
* Late-game joint fits can degenerate (σ_H → 0) and oversize a hedge: 1 of 1,073 baskets at 1.0 pt.

## 10. Next falsifiable experiment

A standing two-sided quote on team-total strikes near the money, present before the residual appears, with the
quote skewed toward the joint fit and hedges taken only on a fill. It needs order-level data or a live shadow
with real resting orders, because its edge is exactly the queue position this archive cannot show. Pre-registered
test: net per quoted hour above zero at the CI lower bound under the conservative fill rule, on games after
2026-11-11. Break-even needs the team-total mark-out on fills to stay above the −1.3¢ paid on each hedge fill.
