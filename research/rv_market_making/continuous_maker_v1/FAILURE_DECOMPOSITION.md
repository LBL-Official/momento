# Why the strategies failed, and which change matters most

All games research-exposed. Dollar figures are per game unless stated; conservative fill rule (CONS) unless
stated; intervals game-clustered. Sources: `out/results.json`, `ALPHA_LEADERBOARD.csv`, `out/micro.json`,
`out/real_fill_checks.json`, and the earlier `joint_distribution_v1/REPORT.md`.

## Answer to "signal too weak, or wrong mechanism?"

Both, in a specific way.

* The **signal is real and worth money to a maker**: it moves an ordinary quoting business from −$6.75 to −$0.92
  per game (difference +$5.83, CI 3.03 to 8.80; placebos give no improvement).
* The **mechanism was wrong before** (orders placed after the residual appeared, baskets that had to complete)
  and is better now, but the corrected mechanism ends at break-even, not profit.
* What is left is not signal strength. It is that **the fills a new passive order receives are the adverse ones**,
  and the inventory they leave cannot be closed passively before it loses.

## 1. The continuous maker, term by term

`net = spread captured + mid move over the next 60 s + everything after (carry) − fees`

| per game | ordinary maker (S0) | residual-aware (S1) | change |
|---|---|---|---|
| contracts filled | 508 | 401 | −21% |
| spread captured | +$16.96 (3.34¢ each) | +$13.35 (3.33¢) | −$3.61 |
| adverse move, first 60 s | −$18.47 (−3.64¢) | −$10.30 (−2.57¢) | **+$8.17** |
| carry after 60 s to exit or settlement | −$5.23 (−7.39, −3.03) | −$3.97 (−6.86, −1.09) | +$1.26 |
| maker fees (team totals have none) | 0 | 0 | 0 |
| **net** | **−$6.75 (−9.07, −4.46)** | **−$0.92 (−3.92, 2.32)** | **+$5.83 (3.03, 8.80)** |

* Spread capture and the first minute's adverse move cancel almost exactly for a maker who joins the touch.
* The residual removes a third of the adverse move per contract (−3.64¢ → −2.57¢) by not quoting the side about
  to be run over. That is its whole contribution.
* Carry is negative for every one of the 36 policies. Positions acquired passively keep losing after the first
  minute, and 63–65 contracts per game are still open at settlement because maker-only exits do not complete.

## 2. The eleven causes, ranked by dollars

| # | cause | evidence | size |
|---|---|---|---|
| 6 | **Adverse selection of fills** | Fills arrive 4.6× faster when the residual is against the quote (24.3 vs 5.3 contracts per order-hour); a touch-joiner's fills lose 3.6¢ in a minute | −$18.5 per game, the largest term |
| 5 | **Queue disadvantage** | Real fills at the displayed touch earn +0.3¢; a new order behind 100–300 displayed contracts mostly sees the trades that go through the level | Decides whether item 6 applies to us. Not measurable here |
| 8, 11 | **Failed passive exits and inventory** | Carry −$4 to −$10 per game, intervals exclude zero; 63+ contracts unsettled per game | −$4.0 (S1) |
| 2 | **Bid/ask spread** as a cost | Only for the earlier taker designs: $0.76 per basket | Not a cost for a maker; it is the revenue |
| 4 | **Low fill probability** | Earlier episodic design: 1–2% on the mispriced leg. Continuous design: 44 strongly-favourable contracts per game filled out of about 3,000 that traded | Limits scale, not sign |
| 7 | **Hedge-leg imbalance** | Maker hedges in total and margin: −$3.98 per game (−7.03, −1.09) | Removing hedges is a gain |
| 3 | **Maker fees** | Zero on team totals. On total and spread, 0.44¢ at 50¢ eats the whole realised spread of real makers there (+0.39¢ at 300 s) | Rules out quoting total and spread for spread capture |
| 1 | **Insufficient midpoint edge** | Drift is 0.2–0.8¢ per minute for typical residuals against a 2.2¢ half-spread | Rules out taking; not binding for a maker |
| 9 | **Model error** | Fair-value quoting from a model lost more than joining the touch (−$10.48) | Use the residual as a filter, not as a price |
| 10 | **Wrong architecture** | Episodic baskets: −$0.06 per episode, about −$0.8 per game; continuous quoting with the same signal: −$0.9 | Fixed, without reaching profit |
| – | Reaction time | 5 s decisions instead of 1 s: −$1.3 to −$2.0 per game | Small |

## 3. The earlier strategies

| strategy (joint_distribution_v1) | result | lost to |
|---|---|---|
| Sensitivity-balanced basket, all legs quoted after the signal | −$0.061 per episode | The primary leg filled in 1% of episodes (cause 4, 5); the hedges filled alone and were adversely selected (7, 6) |
| Take the mispriced leg, quote the hedges | −$0.063 | Half-spread and fee on entry (2), then failed passive exits (8) |
| Single leg, join, passive exit | +$0.013 (−0.006, 0.033), 33 fills in 1,799 episodes | Nothing lost per fill (about +7¢ per contract when it filled). No volume (4) |
| Taker in and out | −$0.58 | $0.76 of spread and $0.61 of fees against $0.45 of gross edge (1, 2, 3) |
| Model-optimised basket | −$0.27 | Bought deviations from a misfitting curve (9) |
| Exact arbitrage | $1.44 in 137 games | Fractional quotes; the scarce leg gone within 0.5 s (5) |

## 4. If only one thing could change

Tested changes, same games, same risk limits:

| change | effect on net $ per game |
|---|---|
| Cancel the side the residual says is exposed | **+6.29 (4.06, 8.62)** |
| Rest one tick behind the touch instead of joining | +4.77 (3.29, 6.24) |
| Skew quotes by the residual (no cancellation) | +4.50 (2.20, 6.81) |
| Quote wing strikes only / at-the-money strikes only | +2.70 / +2.10 |
| Pause 10 s after a score change | +0.14 (−0.79, 1.01) |
| Give up queue priority every 10 s | +0.02 (no effect: orders rarely keep a price for 10 s) |
| Quote one tick inside the touch | −5.67 (−8.77, −2.38) |
| Add maker hedges | −3.98 (−7.03, −1.09) |
| Price from the fair-value model | −3.73 against the ordinary maker |

The single most valuable change that was tested is **residual-conditioned cancellation**. It is already in the
residual-aware policy, and the result is break-even.

The change that would matter most and **cannot be tested on this archive** is the composition of our fills:
receiving trades at the touch (real makers: +0.3¢ on average, +2.4¢ when the residual favours them, +3.5¢ in books
7¢ wide or more) instead of mostly trades through it. That is queue position (cause 5). See
`MICROSTRUCTURE_REPORT.md` §3 and the proportional-share sensitivity in `MAKER_POLICY_REPORT.md`.

## 5. Break-even requirements

| policy | net now | per contract | to break even, any one of |
|---|---|---|---|
| S1 residual-aware | −$0.92 | −0.23¢ | adverse move in the first 60 s −2.34¢ instead of −2.57¢; or carry −$3.05 instead of −$3.97; or spread captured 3.56¢ instead of 3.33¢ |
| S0 ordinary | −$6.75 | −1.33¢ | adverse move −2.31¢ instead of −3.64¢ |
| One-sided on the residual | −$0.86 | −0.56¢ | carry −$0.29 instead of −$1.15 |

For profit of $5 per game (the smallest effect 60 games can detect, section 6 of `FORWARD_PROTOCOL.md`) S1 needs
1.5¢ more per contract than it earns now. A touch fill in a favourable state is worth about 2.4¢ at 300 s on real
data. So the requirement is concrete: **more than half of S1's fills would have to be touch fills in favourable
states rather than trade-throughs.** Whether a resting order can obtain that mix is the queue question.
