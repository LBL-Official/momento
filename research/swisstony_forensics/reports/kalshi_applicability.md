# Can the mechanism transfer to Kalshi (Momento NBA/NFL)?

> **Research and feasibility only.** This is not a deployment plan and
> authorizes nothing. Momento's rules stand:
>
> - `LIVE EXECUTION = FALSE`
> - NBA-001 has production orders compiled out
> - Strategy → Risk → Execution → Reconciliation, with no bypass
> - Any adapter build needs a resolved contract and explicit owner approval
>
> This section is kept separate from the Polymarket forensics.

Code: `src/kalshi_applicability.py`, `src/cross_venue_anchor.py`,
`src/score_reaction_speed.py`.

**Fee facts** come from `research/vital/bots/nba-001/strategy/execution_contract.json`
(KXNBAGAME, `quadratic_with_maker_fees`, multiplier 1):

- taker = ⌈0.07·C·P(1 − P)⌉
- maker = ⌈0.0175·C·P(1 − P)⌉
- rounded per order

**Kalshi prices** are 2025-26 KXNBAGAME tick trades from the local research
warehouse (read-only).

## 1. What would actually transfer

On Polymarket, the inferred mechanism is:

1. An external in-play fair value F.
2. Small taker clips when the Polymarket ask lags F.
3. Small resting bids on both tokens.
4. A hard pause while F is suspended (score events).
5. Never sell. Buy the complement, merge pairs, hold the residual.

On Kalshi:

| Polymarket element | Kalshi equivalent | Transfers? |
|---|---|---|
| Buy NO instead of selling YES, then MERGE | One YES/NO book. A NO bid at q *is* a YES offer at 1 − q, and opposite positions net automatically, releasing collateral with no merge step | Yes, natively and more simply |
| Complementary "pairs" | Ordinary round trips | Not an edge in itself on either venue |
| Taker on fresh in-play information | Same order types; REST + WS (`orderbook_delta`, `trade`, `ticker`) | Mechanically yes. Economically it depends on fees and on Kalshi's speed (below) |
| Resting bids on both sides | Maker orders, but **maker fees** on KXNBAGAME (Polymarket pays makers rebates) | Weakly |
| Pause on score events | Must be built from an external feed's state | Yes. It is a risk control, not an edge |

## 2. Fees: SwissTony's own fills re-priced at Kalshi fees

Same fills, same prices, same outcomes. Kalshi's per-order rounding is
ignored, which flatters small orders.

| League · role | Bought | Gross to resolution | Polymarket fee paid | Kalshi fee | Net to resolution, Polymarket | Net to resolution, Kalshi | 30-min markout net, Polymarket | 30-min markout net, Kalshi |
|---|---|---|---|---|---|---|---|---|
| NBA taker | $31.3M | $978k | $79k | **$883k** | $899k | **$95k** | $825k | **$21k** |
| NBA maker | $6.3M | $17k | $0 | $46k | $17k | −$29k | $85k | $39k |
| NFL taker | $1.74M | $17k | $0.2k | $48k | $17k | −$31k | $46k | −$3k |
| World Cup taker | $355.7M | $10.77M | $2.90M | $6.24M | $7.88M | $4.54M | −$0.24M | −$3.58M |
| World Cup maker | $75.8M | $1.09M | $0 | $0.45M | $1.09M | $0.65M | $0.37M | −$0.08M |

**At Kalshi's taker rate (0.07, versus Polymarket's 0.03–0.05 and his tier
rebates), the NBA edge he actually harvested is roughly break-even.** His
NBA taker information edge, +257 bps at 60 s, is about the size of Kalshi's
taker fee at typical prices (0.07·(1 − p) ≈ 280–420 bps of notional for
p = 0.4–0.6).

The only NBA slice that clears it in his data is the strongest signal:

- buys 6–10 s after a basket, on the scoring team
- +477 bps at 60 s
- $3.3M of volume: 21% of his live NBA moneyline taker dollars ($15.5M), and 10.5% of all his NBA taker dollars

## 3. Speed: Kalshi is the faster venue

- **Lead-lag** (1,341 matched NBA moneylines, 832k 10 s points): Kalshi leads Polymarket by ~10 s. The correlation of 10 s changes is 0.57 when Polymarket is 10 s behind Kalshi, and 0.39 at lag 0.
- **Reaction to official NBA scoring actions** (~158k events, liveData `timeActual`): the average 60 s move toward the scoring team is 1.8¢ on Kalshi and 1.7¢ on Polymarket. The half-reaction points differ:

| Seconds after the logged basket | 0 | 2 | 4 | 6 | 8 | 10 | 15 | 30 |
|---|---|---|---|---|---|---|---|---|
| Kalshi, share of 60 s move done | 9% | 28% | 46% | 57% | 66% | 72% | 78% | 89% |
| Polymarket, share done | 0% | 2% | 5% | 11% | 24% | 40% | 62% | 81% |

- **Kalshi is half-repriced 5 s after the official log; Polymarket 12 s.**
- **SwissTony's Polymarket buying peaks at 6–10 s,** when Polymarket has moved 11–40% and Kalshi 57–72%.

**A Momento taker driven by the public NBA liveData feed would reach Kalshi
after most of the move.** Momento's current sources are the NBA liveData S3
mirror (`research/nba_rotations`), ESPN, and BetOnline pregame only
(`roller.ontologic_x.betonline`; it exposes no in-play lines). To be early on
Kalshi it would need a licensed, sub-second in-play data feed (official
league or sportsbook data). That is an operational and cost question this
study cannot answer.

## 4. Liquidity and collateral

**Volume (2025-26).**

- Kalshi KXNBAGAME: 40.5M trades, 11.3B contracts, ~$5.35B notional, 1,362 events.
- Polymarket NBA moneylines (1,343 games): 3.52B taker shares, $1.86B taker USDC.

Kalshi's NBA game books traded about 2.9× Polymarket's notional, so
liquidity is not the binding constraint.

**Collateral.** Both venues fully collateralize: a YES at p ties up p, and a
NO ties up 1 − p.

- SwissTony recycled collateral by merging ($266M of merges).
- On Kalshi, netting is automatic, so two-way trading ties up only the net position.
- His peak capital per NBA game was small (median $23.9k), but per World Cup match it was $1.9M.

**Adverse selection** is the main risk of the maker leg:

- his NBA maker fills lost 103 bps within 60 s;
- Kalshi adds a 0.0175 maker fee;
- **a two-sided resting-bid component is not supported by his own data at Kalshi fees.**

## 5. Regulatory and operational

- Kalshi is a CFTC-regulated DCM, with API rate limits and member rules on automated trading.
- Polymarket's global venue is a different regime. The forensic findings do not imply anything about what is permissible on Kalshi.
- The event pause is a risk control Momento would need in any live sports engine, with or without SwissTony.
- Momento's NBA-001 execution contract still has six `UNRESOLVED_OWNER_INPUT` fields (entries blocked).

## 6. Verdict and the cheapest next research step

**SwissTony's edge was fresh in-play information applied to a slow venue
(Polymarket) with cheap fees and rebates.** The parts that would transfer to
Kalshi are:

- the event-driven taker logic
- small clips
- the pause on events

But Kalshi is the faster venue and charges roughly twice the taker fee and a
maker fee. **On his own fills, the NBA edge nets to about zero at Kalshi
fees.**

The cheapest falsifiable next step needs no new infrastructure: run the
`score_reaction_speed.py` curve on the 2026-27 Kalshi book capture
(`research/kalshi_archive`, `momento-tape`) with **ask** (not trade) prices.
Then ask whether a liveData-triggered taker at +1 s, +2 s and +4 s would have
paid an ask below the 60 s mid by more than 0.07·(1 − p). If not, the
mechanism does not transfer without a faster data source.
