# P&L attribution

Engine: `src/pnl_engine.py`. Tables: `data/normalized/condition_pnl.parquet`
(one row per market), `pair_matches.parquet` (FIFO view), and
`data/games/game_summary.parquet`.

## The accounting identity

SwissTony never sells. Every fill is a buy of an outcome token, so per binary
market and with H_k shares of token k at average cost c_k:

- **pair** = Q (1 − c₀ − c₁), where Q = min(H₀, H₁). These are completed YES+NO sets. Each pays exactly $1, by merge or at resolution.
- **directional** = D (payout_j − c_j), where D = |H₀ − H₁| on side j. This is unpaired inventory held to resolution.
- **gross** = pair + directional. This is exact and enforced by `tests/test_accounting.py` on every resolved market.

The two categories are mutually exclusive, and there is no third
"round trip" category because there are no sells. Buying outcome 1 at q is
economically selling outcome 0 at 1 − q, so **the pair term is the wallet's
round-trip trading P&L in outcome-0 space**. "Spread capture" is not a
separate bucket: it shows up inside these two terms through the prices paid,
and is measured by markouts in `market_making_analysis.py`.

Fees are allocated per taker fill at the day's net-of-refund rate and sum to
the wallet's true net fee bill. Rebates and rewards ($2.59M) stay at the wallet
level and are not split by league.

## By league (resolved target-league markets)

| League | Markets | Bought (USDC) | Pair | Directional | Gross | Net fees | **Net** | Net / bought | Polymarket realized, same markets |
|---|---|---|---|---|---|---|---|---|---|
| World Cup | 4,827 | $450.8M | $1.41M | $10.76M | $12.17M | $2.98M | **$9.19M** | 2.04% | $9.23M |
| NBA | 10,275 | $39.5M | $0.82M | $0.25M | $1.07M | $0.08M | **$0.99M** | 2.51% | $0.99M |
| NFL | 314 | $2.08M | $0.01M | $0.02M | $0.04M | $0.0002M | **$0.04M** | 1.72% | — |

Observed cash (merge + redeem − cost) matches the model's gross for the
World Cup to $46 and NFL exactly. The ledger agrees with Polymarket's own
per-sport realized P&L to within 0.5%.

### By role (fills held to resolution, net of allocated fees)

| League | Taker bought | Taker net | Maker bought | Maker net | Maker share of net |
|---|---|---|---|---|---|
| World Cup | $370.8M | $8.08M (218 bps) | $80.0M | $1.10M (138 bps) | 12% |
| NBA | $32.8M | $0.95M (288 bps) | $6.6M | $0.04M (54 bps) | 4% |
| NFL | $1.85M | $0.01M | $0.23M | $0.03M | — |

**Most of the money is made on fills where SwissTony crossed the spread.**

### By phase

| League | Pregame bought | Pregame net | Live bought | Live net |
|---|---|---|---|---|
| World Cup | $222.3M | $2.83M (127 bps) | $228.5M | $6.36M (278 bps) |
| NBA | $5.2M | $0.03M | $34.2M | $0.95M (279 bps) |
| NFL | $0.45M | $0.02M | $1.63M | $0.02M |

### World Cup by market type

| Type | Bought | Pair | Directional | Net | Net bps |
|---|---|---|---|---|---|
| Moneyline (3-way) | $123.4M | $1.55M | $4.51M | $5.07M | 411 |
| Spreads | $74.0M | −$0.77M | $3.54M | $2.32M | 314 |
| Exact score | $103.7M | −$0.29M | $1.02M | $0.52M | 50 |
| First-half totals | $9.9M | $0.04M | $0.49M | $0.46M | 461 |
| Totals | $89.7M | $0.62M | $0.54M | $0.37M | 41 |
| BTTS | $16.2M | $0.16M | $0.30M | $0.34M | 207 |
| Half-time result | $10.2M | −$0.05M | $0.36M | $0.23M | 229 |
| Team totals | $21.7M | $0.16M | −$0.05M | −$0.13M | −62 |

### NBA by market type

| Type | Bought | Pair | Directional | Net | Net bps |
|---|---|---|---|---|---|
| Spreads | $10.2M | $0.25M | $0.21M | $0.43M | 419 |
| Moneyline | $22.7M | $0.50M | −$0.18M | $0.29M | 129 |
| Totals | $6.6M | $0.08M | $0.22M | $0.27M | 411 |

## Pair construction, FIFO timing view

| League | Paired shares | Mean pair cost | p10 / p50 / p90 cost | Share of pairs under $1 | Completed ≤ 2 s | ≤ 60 s | ≤ 1 h | Median wait | Taker-taker pairs | Paired shares merged |
|---|---|---|---|---|---|---|---|---|---|---|
| World Cup | 186.6M | 0.990 | 0.78 / 0.99 / 1.21 | 54.8% | 0.01% | 0.6% | 31.7% | 4.1 h | 60.7% | 97.2% |
| NBA | 28.1M | 0.977 | 0.77 / 0.98 / 1.18 | 55.4% | 0.09% | 3.7% | 70.0% | 38 min | 67.1% | 17.4% |
| NFL | 1.33M | 0.987 | 0.80 / 0.99 / 1.16 | 48.0% | 0.02% | 2.7% | 55.8% | 51 min | 77.5% | 0% |

Pairs are **not** bought simultaneously and are **not** locked under $1.
Nearly half of all paired shares cost more than $1. On non-target sports
(188k other markets) the pair term is net negative (−$2.9M after fees). A pair
is the closing leg of a two-way position, not an arbitrage.

## Risk, capital and concentration

**Peak capital per game** is cumulative buy cost minus merge cash returned,
before resolution:

- World Cup: median $1.92M, maximum $14.9M (Spain–Argentina final).
- NBA: median $23.9k.

**World Cup game outcomes.**

- Only **46 of 104 matches were net profitable**. The median match lost **$49k**.
- The five best matches made 126% of the total.
- A game-cluster bootstrap of total net gives a 95% CI of **[−$5.1M, +$24.4M]**, with P(≤ 0) = 10.5%.

**NBA.** 733 of 1,354 games were profitable. The 95% CI is **[+$0.35M, +$1.21M]**, with P(≤ 0) < 0.1%.

**NFL.** The 95% CI is [−$68k, +$134k], which is not distinguishable from zero.

**Wallet-level economic P&L.** Daily maximum drawdown was **−$1.67M**
(2026-06-09 → 06-13). The worst day was −$1.32M (2026-07-07) and the best day
+$2.83M (2026-07-04). 60.6% of active days were positive.

**Merging** recycles collateral: 17,952 merges ($266M) starting on
2026-03-17, with 6,850 merges ($125M) in June alone. In the World Cup, 97% of
completed pairs were merged before resolution, typically about 4 days after
the market's first fill.

## Answer: where the money came from

| Category (mutually exclusive) | World Cup | NBA | NFL |
|---|---|---|---|
| Completed pairs (round trips) | $1.41M (12%) | $0.82M (77%) | $0.01M (38%) |
| Directional to resolution | $10.76M (88%) | $0.25M (23%) | $0.02M (62%) |
| Fees (net of refunds) | −$2.98M | −$0.08M | −$0.0002M |
| Net | $9.19M | $0.99M | $0.04M |

The wallet-level layer adds:

- Maker rebates $0.36M
- Taker rebates $2.12M (taker-tier program, from 2026-06-19)
- Rewards $0.11M
- Unreconciled residual +$0.35M (1.5% of gross), discussed in `data_completeness.md`

**Overlapping causal views are kept separate from this table:**

- *How* the prices were obtained (maker vs taker, before vs after information) is in `delay_replication.md` and `pricing_anchor.md`.
- *When* the positions were opened relative to game events is in `execution_engine.md`.
