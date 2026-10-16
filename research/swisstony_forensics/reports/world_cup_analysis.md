# 2026 FIFA World Cup

Scope: SwissTony traded **all 104 matches**: 4,827 of the 5,957 markets on
those events, 742,274 fills, **$450.8M bought** (45% of his lifetime USDC
volume). Activity runs from 2026-04-08 (pre-tournament) to the final on
2026-07-19. The public taker tapes cover all 4,827 markets: 12.06M taker
trades, reconciling to Gamma's reported volume within 0.0001%.

## Result

| | Value |
|---|---|
| Gross P&L (pair + directional) | $12.17M (= observed merge + redeem cash, to $46) |
| Pair (completed YES+NO sets) | $1.41M (12%) |
| Directional (unpaired, held to resolution) | $10.76M (88%) |
| Fees, net of refunds | $2.98M (all on taker fills) |
| **Net** | **$9.19M** (Polymarket's realized P&L for `fifwc-*`: $9.23M) |
| Taker net / maker net | $8.08M / $1.10M |
| Pregame net / live net | $2.83M / $6.36M |
| Net-winning matches | 46 of 104 (median match −$49k) |
| Game-bootstrap 95% CI of net | [−$5.1M, +$24.4M]; P(≤ 0) = 10.5% |
| Peak capital per match | median $1.92M, max $14.9M (final) |

### By tournament stage

| Stage | Matches | Winners | Bought | Net |
|---|---|---|---|---|
| Matchday 1 | 24 | 7 | $47.5M | +$0.24M |
| Matchday 2 | 24 | 9 | $76.8M | +$1.48M |
| Matchday 3 | 24 | 11 | $76.7M | +$1.32M |
| Round of 32 | 16 | 10 | $80.7M | −$0.63M |
| Round of 16 | 8 | 5 | $68.1M | +$2.24M |
| Quarter-finals | 4 | 2 | $44.8M | +$1.79M |
| Semis, 3rd place, final | 4 | 2 | $56.2M | +$2.74M |

Size grew through the tournament: the final alone was $17.2M bought. Five
knockout matches made $8.8M. The result is real money but statistically
fragile: 104 matches, with outcome risk concentrated in a few large
positions.

## What he bought

Notional by side, World Cup:

| Side | Bought | Avg price | Net to resolution |
|---|---|---|---|
| "No" on win / draw / BTTS / half-time | $107.8M | 0.59 | +$4.33M (+401 bps) |
| Exact score "No" | $102.1M | 0.89 | +$0.58M (+57 bps) |
| Under | $88.9M | 0.59 | +$1.28M (+144 bps) |
| Spread, price ≥ 0.5 | $63.3M | 0.79 | +$1.36M (+214 bps) |
| "Yes" on win / draw / BTTS / half-time | $42.1M | 0.39 | +$1.31M (+312 bps) |
| Over | $34.3M | 0.38 | −$0.57M (−167 bps) |
| Spread, price < 0.5 | $10.7M | 0.28 | +$0.96M |
| Exact score "Yes" | $1.7M | 0.19 | −$0.07M |

He mostly buys the high-probability side ("No", "Under", favourite
covers). But he buys both sides of nearly every market: 83% of World Cup
markets, and 94% of their dollar volume, had buys of both tokens. These
are two-way positions whose net lean changes during the match.

## Pairs are not arbitrage

- 186.6M paired shares, mean pair cost 0.990.
- Pair-cost p10 / p50 / p90: 0.78 / 0.99 / 1.21.
- 54.8% of paired shares cost less than $1.
- Pairs completed within 2 s: 0.01%. Median wait between legs: **4.1 hours**.
- 97.2% of completed pairs were merged back to USDC before resolution, recycling collateral for the next match.

## Maker vs taker, and what the market did next

All figures are trade-implied markouts, in bps of notional:

| | Bought | Spread paid vs pre-trade mid | +10 s | +60 s | +5 min | +30 min | To resolution |
|---|---|---|---|---|---|---|---|
| SwissTony taker | $355.7M | −52 | +46 | +70 | +99 | +127 | +303 |
| SwissTony maker | $75.8M | +93 | −36 | −28 | −23 | −44 | +145 |
| Crowd taker (random 732k buys, same markets) | $130.3M | −109 | +73 | +77 | +115 | +275 | +445 |

- **Price paths:** the price path after his taker buys is not better than after an ordinary taker's.
- **Execution cost:** his execution cost is about half the crowd's.
- **Matched selection test:** against crowd buys in the same market type, phase and 5¢ price bucket, his to-resolution return is +1.65¢/share better as taker ($10.3M), with 95% CI [−1.3, +4.7]¢. Positive, but not significant across 104 matches.

## Around goals (242 goals that moved the market at least 3¢)

| Window vs the market's half-repricing | SwissTony fills | His $ on the side that rose | Net vs price 5 min later |
|---|---|---|---|
| −30 s to −5 s | 3,509 | 46% | −453 bps |
| −5 s to 0 | 782 | 59% | +883 bps |
| 0 to +5 s | 764 (34% taker) | **29%** (maker fills 0.8%) | −984 bps |
| **+5 s to +35 s** | **1 (a $22 fill)** | — | — |
| +35 s to +75 s | 2,177 (88% taker) | 72% | +71 bps |
| +75 s to +300 s | 38,062 | 69% | +33 bps |

Notes on these windows:

- **The market reprices goals almost instantly.** The median half-move lands 2 s before ESPN's pitch-clock wallclock.
- **Across all 242 goals, his taker fills drop to zero from +5 s to +35 s.** The rest of the market keeps trading about 20k taker trades every 5 s.
- **In the first 5 s,** his resting bids are filled on the wrong side (99% wrong by dollars) and his taker buys mostly lift the losing token.
- **After the pause he returns,** mostly as a taker, at about 1.7× his pre-goal rate.

This pattern is what an engine priced off an external in-play odds feed would show. Sportsbooks suspend in-play markets after a goal and reopen them 30–60 s later. Polymarket's own tape does not show the pause (see `pricing_anchor.md`, `execution_engine.md`).

## Delayed copies

Fill-by-fill copy at the next public taker buy of the same token, with taker fees and no price impact:

| Copy delay | 0 s | 2 s | 10 s | 60 s | 10 min | 1 h |
|---|---|---|---|---|---|---|
| Copy net | $5.85M | $4.95M | $4.23M | $3.99M | $2.94M | $1.01M* |

*At 1 h, 235k fills had no later trade.

SwissTony's own net on the same fills was $9.19M. In the World Cup **much of
the edge survives a one-minute delay.** That disagrees with the creator's
whole-wallet result (~90% gone at 10 s) and with the NBA (gone in 2 s).

## Case studies (deterministic selection: biggest loser, biggest winner, median match, largest peak capital)

**Argentina vs Austria, 2026-06-22. Largest loser: −$1,030,437.**

- **Activity:** 5,921 fills across 39 markets, $4.47M bought, peak capital $3.60M.
- **Positions:** his largest positions were against Argentina covering:
  - Austria +1.5: 1.70M shares at 0.619.
  - "Argentina win? No": 985,601 at 0.283, against 231,550 "Yes" at 0.821.
- **Outcome:** Messi scored at 17:39 UTC and again at 18:58. Argentina won 2-0 and covered −1.5.
- **Spread market:** the directional residual lost $978,976.
- **Under 2.5:** won $177,915, which partly offset it.
- **First goal:** at the first goal (lead move +26¢) he had 1 fill in the first 5 s, none from +5 to +35 s, and 26 from +35 to +120 s.

**England vs Ghana, 2026-06-23. Largest winner: +$2,869,091.**

- **Activity:** 8,591 fills across 55 markets, $4.74M bought, peak capital $3.80M.
- **Positions:** long "England win? No" (1.39M shares at 0.347), Ghana +1.5 (1.49M at 0.465) and Under 2.5 / Under 1.5.
- **Outcome:** England failed to win. The directional book made $2.71M, and pairs bought at an average 0.858 added $197k.

**Panama vs England, 2026-06-27. Median match: −$45,639.**

- **Activity:** 5,788 fills, $3.39M bought.
- **Positions:** two-way trading with average pair cost 1.029 (pair P&L −$64,766).
- **England −1.5:** pairs at 1.18 lost $107,823.
- **Goals:** Bellingham and Kane scored at 22:20 and 22:25 UTC. Each time he had 4–5 fills in the first 5 s, none from +5 to +35 s, then 47 and 58 fills from +35 to +120 s.

**Spain vs Argentina (final), 2026-07-19. Largest peak capital: +$2,343,183.**

- **Activity:** $17.2M bought and peak capital $14.9M. $11.3M of it was pregame taker buys of outcome-1 tokens at an average 0.871, for example "Argentina win? No" (1.36M shares at 0.762), BTTS No and Argentina +1.5.
- **Outcome:** the match was level after 90 minutes, so "draw" resolved Yes. The large "draw? No" position lost $338,812, but BTTS No (+$407k), Argentina +1.5 (+$371k) and Argentina-win No (+$304k) carried the match.

The game-by-game table (all 104 matches) is in `game_by_game.md`. Every fill
can be inspected in the trade explorer.
