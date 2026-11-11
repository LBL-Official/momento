# Inventory, hedging, settlement and capital

133 research-exposed games, conservative fill rule, post-only orders only. Size 5 contracts per quote, soft limit
5 and hard cap 15 net contracts per strike, quoting band 20–80¢, no new exposure in the last two minutes.
Source: `ALPHA_LEADERBOARD.csv`, `out/results.json`.

## Answer

* **Inventory is where the money is lost.** Every policy loses on what it still holds after the first minute
  (carry), and none can close its book passively: 57–65 contracts per game go to settlement.
* **Passive hedging in total and margin contracts makes it worse**: −$3.98 per game (−7.03, −1.09) for a 17%
  cut in the standard deviation of game P&L, and it more than doubles the capital tied up.
* **Inventory as its own hedge works better than baskets**, in the limited sense that a book spread over a team's
  strikes and both sides has 80–88% of its fills matched into locked pairs. The unmatched remainder is the risk.
* Q4: a portfolio-level maker avoids the simultaneous-fill problem, and still does not make money.

## 1. What is held and what it costs

| per game | S0 ordinary | S1 residual-aware | S3 with maker hedges | S4 combined | one-sided | touch-joiner, no limits (probe) |
|---|---|---|---|---|---|---|
| contracts filled | 508 | 401 | 401 + 143 hedge fills | 288 + 134 | 152 | 555 |
| share of fills matched into YES+NO pairs | 88% | 84% | 84% | 77% | 92% | 74% |
| average open team-total contracts during play | 44 | 48 | 48 | 40 | 8 | 91 |
| open at settlement | 63 | 65 | 65 (+ hedges) | 67 (+ hedges) | 13 | 145 |
| peak capital tied up | $35 | $39 | $99 | $91 | $11 | $75 |
| carry after the first minute | −$5.23 (−7.39, −3.03) | −$3.97 (−6.86, −1.09) | −$7.96 (−10.20, −5.76) | −$9.46 (−11.64, −7.35) | −$1.15 (−2.02, −0.35) | −$8.68 (−15.98, −1.46) |
| net | −$6.75 | −$0.92 | −$4.90 | −$7.77 | −$0.86 | −$8.14 |
| return on peak capital, per game | −19% | −2.4% | −5.0% | −8.6% | −7.8% | −10.8% |

Carry is negative in all 36 policies under all three fill rules, and its interval excludes zero in 107 of the 108
cells. Positions that a passive order acquires are, on average, on the wrong side for longer than a minute.

## 2. Risk

| per game | S0 | S1 | S3 hedged | one-sided |
|---|---|---|---|---|
| standard deviation of net | $14.0 | $18.3 | $15.2 | $5.4 |
| worst game | −$64.78 | −$45.17 | −$58.88 | −$19.11 |
| 5th / 95th percentile | −$27.67 / +$12.87 | −$26.00 / +$33.12 | −$27.54 / +$14.80 | −$9.85 / +$7.37 |
| median intra-game drawdown / worst | $17.35 / $67.44 | $16.80 / $64.88 | $15.72 / $72.30 | $4.68 / $23.04 |
| games with a profit | 35% | 47% | 36% | 50% |
| cumulative over 133 games | −$898 | −$123 | −$652 | −$114 |

The residual-aware maker has a **wider** distribution than the ordinary one (it stops selling into a move it
believes in, so it carries more of one side), with a much better centre. The one-sided policy is the low-risk
version: a third of the fills, a third of the drawdown, the same net.

## 3. When maker-only liquidation is impossible

The policy is fixed and simple, and it is the only one consistent with the execution rule:

1. Inside the quoting band: the side that adds inventory steps back one tick at 5 net contracts and is switched
   off at 15; the reducing side steps in one tick.
2. Outside the band (the contract has moved below 20¢ or above 80¢) and in the last two minutes: only the
   reducing quote is posted, at the touch.
3. Whatever is left settles. There is no taker order, no marketable limit, no emergency hedge.

Consequences measured: 63–65 contracts per game settle; the hard cap bounds the exposure at 15 contracts per
strike, about 14 quoted strikes per game; the worst single game cost $45–65. **The risk limit has to be set on the
assumption that every open contract settles against you**: peak capital ($35–40 per game at this size) is the
honest bound, not the mark-to-mid drawdown.

## 4. Hedging (Hypotheses E and H)

Passive hedges were allowed only after a team-total fill: post-only quotes in the at-the-money total and margin
contracts, sized to cancel the home-mean and away-mean deltas, withdrawn when no longer needed.

| | residual-aware | + maker hedges | difference |
|---|---|---|---|
| net per game | −$0.92 | −$4.90 | −$3.98 (−7.03, −1.09) |
| standard deviation | $18.3 | $15.2 | −17% |
| hedge fills per game | – | 143 | |
| maker fees | 0 | $1.92 | |
| peak capital | $39 | $99 | ×2.5 |

Why it loses: hedge contracts carry a maker fee (team totals do not), their passive fills are adversely selected
like any other (the earlier study measured −1.3¢ per fill), and the hedge itself must be unwound passively or
settled. The same result holds on the combined policy: −$3.12 (−5.54, −0.69).

Total and spread contracts are not worth quoting for their own spread either: real makers there earn +0.39¢ per
contract at 300 s on 490,000 contracts per game, and the maker fee at 50¢ is 0.44¢.

## 5. Strike selection

| quoting | ordinary maker | residual-aware |
|---|---|---|
| all strikes 20–80¢ | −$6.75 | −$0.92 |
| at the money (35–65¢) | −$4.65 (difference +2.10, CI 0.96 to 3.14) | −$0.86 |
| wings (20–35¢, 65–80¢) | −$4.05 (difference +2.70, CI 1.13 to 4.36) | −$2.34 |

Narrowing the strike set reduces the loss of the ordinary maker in proportion to the volume removed. It does not
change the sign. The residual adds most at the money (+$3.79, CI 1.76 to 5.86) and least in the wings (+$1.71).

## 6. Limits of this analysis

* Mark-to-mid understates risk in books 7¢ wide; settlement P&L is the figure to trust.
* Size was fixed at 5 contracts. Capacity was not explored: real team-total flow is about 39,000 contracts per
  game in the band, of which the simulated maker receives 400–500.
* Per-strike caps were used. A cap on the team-level points exposure was not needed at this size and was not tested.
