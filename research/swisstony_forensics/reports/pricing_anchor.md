# What does SwissTony think a contract is worth?

Phase V. Code: `src/price_anchor_inference.py`, `src/cross_venue_anchor.py`,
`src/mean_reversion_analysis.py`, `src/model_validation.py`,
`src/selection_skill.py`. Results: `data/normalized/{anchor_results,cross_venue,mean_reversion,model_validation,selection_skill}.json`.

## The test

For every buy of token k at price p, edge versus a candidate reference R is
R_k − p. Every past-only R is computed strictly before the fill's block
second, from the public taker tape. No book depth exists publicly, so the
order-book microprice (Strategy D) **cannot be tested**. The test has two parts:

1. **Separation.** Does the edge distinguish his taker buys from 1.5M random other-wallet taker buys in the same markets (AUC)?
2. **Selectivity.** An out-of-sample threshold rule: θ is the 10th percentile of his edge on the first 70% of games. On the last 30%, what share of his buys and of crowd buys clear θ?

Hindsight anchors (later prices, resolution) are included only as information benchmarks. They are not tradable rules.

## Result: no Polymarket-tape anchor explains his entries

Taker buys. Edge is the notional-weighted mean in ¢/share; AUC is SwissTony taker vs crowd taker.

| Anchor | World Cup edge | AUC | NBA edge | AUC | NFL edge | AUC |
|---|---|---|---|---|---|---|
| Trade-implied mid (pre) | −0.33 | 0.559 | −0.59 | 0.492 | −0.45 | 0.490 |
| Last trade | −0.19 | 0.497 | −0.32 | 0.500 | −0.38 | 0.492 |
| VWAP 60 s | −0.25 | 0.537 | −0.39 | 0.532 | −0.38 | 0.519 |
| VWAP 300 s | −0.70 | 0.517 | −0.48 | 0.544 | −0.50 | 0.526 |
| VWAP 900 s | −1.43 | 0.505 | −0.94 | 0.546 | −1.00 | 0.508 |
| EWMA 30 s | −0.36 | 0.576 | −0.52 | 0.527 | −0.39 | 0.541 |
| EWMA 120 s | −0.81 | 0.552 | −0.58 | 0.541 | −0.50 | 0.531 |
| EWMA 600 s | −1.96 | 0.535 | −1.63 | 0.540 | −1.29 | 0.496 |
| *Hindsight:* mid +10 s | −0.06 | 0.626 | −0.04 | 0.555 | −0.08 | 0.577 |
| *Hindsight:* mid +60 s | +0.06 | **0.662** | +0.74 | **0.595** | +0.45 | **0.660** |
| *Hindsight:* mid +300 s | +0.21 | 0.637 | +1.07 | 0.578 | +0.68 | 0.581 |
| *Hindsight:* mid +30 min | +0.37 | 0.575 | +1.40 | 0.537 | +1.05 | 0.554 |
| *Hindsight:* resolution | +1.64 | 0.514 | +1.32 | 0.514 | +0.40 | 0.513 |
| Kalshi mid (pre), NBA moneylines | — | — | +0.26 | 0.549 | — | — |

Reading the table:

- **His taker entries are at or above every past anchor.** He pays up to the current price and above slow averages. Versus a 10-minute EWMA he pays 1.3–2.0¢ above it: he buys what has been rising.
- **No past-only anchor separates him from an ordinary taker** (AUC 0.49–0.58).
- **No threshold rule built on one is selective out of sample.** Swiss share clearing θ is 0.86–0.95, against 0.91–0.97 for the crowd.
- **The price 60 s later separates him best** (AUC 0.60–0.66).

**What makes his taker buys different is information the Polymarket tape
acquires about a minute later.**

**Maker fills** are bought below every past anchor (+0.4 to +1.4¢ vs mid and
EWMA30): resting bids. They are adversely selected (−28 bps at 60 s in the
World Cup, −103 bps in the NBA).

## Mean reversion (Strategy C): rejected

The table shows the pre-trade move of the token he buys over 5 min, and what follows (notional-weighted, ¢):

| | Prior 5 min | Next 5 min | Next 30 min | Share bought after a drop |
|---|---|---|---|---|
| World Cup, SwissTony taker | +0.99 | +0.53 | +0.70 | 48% |
| World Cup, crowd taker | +1.65 | +0.70 | +1.71 | 45% |
| NBA, SwissTony taker | +0.16 | **+1.66** | **+1.99** | 54% |
| NBA, crowd taker | +0.90 | +0.74 | +0.96 | 46% |
| NBA, SwissTony maker | −0.21 | −0.45 | −0.53 | 58% |

- **NBA taker buys show no dip pattern.** Whether the token fell ≥ 3¢, was flat, or rose ≥ 3¢ in the prior 5 minutes, it rises +1.2 to +2.1¢ in the next 5 minutes. What predicts the move is not the prior move.
- **World Cup taker buys** lean slightly toward tokens that have been rising.
- **Maker fills do skew toward dips** (58% after a drop in the NBA). But those are passive bids being hit, and they are followed by further drops (adverse selection), not reversion.
- **The market's 60 s mid changes** have small negative autocorrelation (−0.04 to −0.06): bid-ask bounce, not a harvestable reversion signal at his scale.

## External anchors (Strategy F)

- **Sportsbooks and exchanges** (Pinnacle, Betfair, OpticOdds, which Polymarket links fixtures to via `marketMetadata.opticOddsFixtureId`): **untestable here.** Historical in-play odds are not publicly available, and current odds were not substituted.
- **Kalshi, NBA** (the one synchronized external venue): Kalshi leads Polymarket by about 10 s. His taker buys are only weakly separated by the Kalshi−Polymarket gap (AUC 0.55), and they also lead Kalshi (+0.55¢ in 60 s vs +0.17¢ for the crowd). **Kalshi is not his anchor;** his source is faster than both.

## Game state (Strategy G / H6)

Out-of-sample direction models, chronological 70/30 split by game. The label is which token he bought; all features are strictly pre-fill.

| Fills | Market only (AUC) | Market + game state | Game state only |
|---|---|---|---|
| World Cup taker | 0.680 | **0.739** | 0.692 |
| World Cup maker | 0.679 | 0.753 | 0.711 |
| NBA taker | 0.568 | **0.696** | 0.658 |
| NBA maker | 0.607 | 0.606 | 0.575 |

Game state adds a large, out-of-sample improvement for taker direction in
both leagues:

- **NBA:** he buys the team that just scored (+1.64 vs +0.41 points in the prior 60 s). His buying peaks 6–10 s after the basket is logged.
- **World Cup:** score margin and match time carry the signal, because he goes quiet during goal repricings.

## Most plausible anchor

The evidence points to a **fair value that is a function of live game state
(or of a feed that encodes it, i.e. an in-play sportsbook or odds aggregator),
arriving before Polymarket and Kalshi reprice**. The evidence:

1. No Polymarket-tape anchor explains his entries, and neither does Kalshi.
2. Game state predicts his taker direction out of sample.
3. In the NBA the edge is gone within one Polygon block of copy delay.
4. In the World Cup his trading stops for exactly the ~30 s after every goal that sportsbooks suspend in-play markets. In the first 5 s he still trades at the pre-goal value (stale anchor).

**Candidate rule, consistent with all of the above but not identified exactly:**

```
F_k(t)  = de-vigged in-play probability of outcome k from an external live feed
taker:  buy k  when  ask_k(t) <= F_k(t) - theta_T(fee_k, p)        (cross the spread)
maker:  rest bids on both tokens at  F_k(t) - theta_M              (buy-only inventory)
pause:  when F is suspended (score event), cancel bids, stop taking (~30-35 s in soccer)
size:   small clips (median fill 27 shares, $12), many per minute
exit:   none by selling; merge YES+NO pairs; hold the residual to resolution
```

**θ is not identifiable,** because F is unobserved. Measured against the
Polymarket price 60 s later as a noisy proxy for F, his World Cup taker
buys clear F by about 0.06¢ on average and NBA by 0.74¢. That is enough to
cover fees only when held to resolution or when the information is strong.
**Inventory skew is not identified either.** There are no quotes, and the
direction models above contain no inventory features. The only inventory
evidence is the residual lean in `world_cup_analysis.md`.
