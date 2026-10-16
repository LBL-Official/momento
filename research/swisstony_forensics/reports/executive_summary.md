# SwissTony: executive summary

**Wallet** `0x204f72f35326db932158cba6adff0b9a1da95e14`, verified as Polymarket
user `swisstony` (Gamma profile + leaderboard). Active from 2025-08-09 to
2026-08-26 09:17 UTC.

**Lifetime figures:**

- 6,060,177 fills, all buys
- $1.007B bought across 203,391 markets
- Polymarket realized P&L $18.42M; economic P&L $21.03M
- 2026 realized P&L $15.31M (the creator's ~$15.35M)

**Study scope:** every World Cup, NBA and NFL market he traded. That is
15,416 markets with their full public taker tapes (23.8M trades), joined to
835k second-stamped game events and 40.5M Kalshi NBA trades.

## Findings

1. **He never sells.** All 6.06M fills are buys of an outcome token.
   - "Buying both sides" (96.6% of 2026 markets with ≥ 250k volume) is how a buy-only engine trades two ways: buying NO at q is selling YES at 1 − q.
   - $266M of matched YES+NO pairs were merged back to cash from March 2026.
2. **It is not riskless arbitrage.**
   - Pair legs are bought hours apart (median 4.1 h in the World Cup, 38 min in the NBA).
   - Only 55% of paired shares cost under $1.
   - A replica that buys both tokens whenever their prices sum below $1 loses about 2¢ per pair at real next prices.
3. **It is mostly taking, not market making.** Taker fills are 81% of dollars and earn most of the profit:
   - World Cup: taker $8.08M of $9.19M net.
   - NBA: taker $0.95M of $0.99M.
   - His resting bids earn the spread but are picked off.
4. **NBA and NFL: a speed edge on live game state.**
   - His NBA buying peaks 6–10 s after an official basket, 86% on the scoring team, followed by a +4.8% price move.
   - Game state lifts out-of-sample prediction of his side from AUC 0.57 to 0.70.
   - Copying his NBA fills one Polygon block (2 s) later turns $0.98M into −$47k.
   - NBA net is $0.99M with a 95% CI of [+$0.35M, +$1.21M].
5. **World Cup: big directional books.**
   - $450.8M bought, $9.19M net, with 88% of gross from unpaired positions held to resolution, mostly on the "No / Under / favourite-cover" side.
   - Only 46 of 104 matches were profitable, and the 95% CI across matches is [−$5.1M, +$24.4M].
   - About 46% of the profit survives a 10 s copy delay.
6. **His fair value is external.**
   - No anchor built from Polymarket's own trades, and not Kalshi either, distinguishes his buys from an ordinary taker's. The price 60 s later does.
   - After each of 242 World Cup goals his trading stops completely from +5 s to +35 s, while the market keeps trading. In the first 5 s he trades at the stale pre-goal value and loses.
   - This is what an engine anchored to a suspended-on-goal in-play odds feed would do. The exact feed cannot be identified from public data.
7. **The creator's numbers mostly reproduce.**
   - The 96% both-sides figure, ~14k markets, $15.3M 2026 P&L and the August 26 stop all check out.
   - The "maker + taker = 2 × volume" identity holds exactly in shares.
   - The 10 s delay collapse reproduces for NBA and NFL but not for the World Cup.
   - The claim that his edge came from others trading against his liquidity does not hold for these sports.
8. **Kalshi transfer is weak.**
   - At Kalshi's KXNBAGAME fees (taker 0.07, maker 0.0175), his NBA taker result falls from $899k to $95k.
   - Kalshi reprices NBA baskets faster than Polymarket (half-move at 5 s vs 12 s). A bot driven by the public NBA feed would arrive late.
   - The useful transfer is the engineering pattern: event-driven taker clips, a suspension gate, netting. It is not the P&L.

## Reproducibility and limits

- **Raw responses** are archived verbatim. Every table rebuilds with `src/run_pipeline.py`, and the accounting tests pass.
- **Reconciliation:**
  - per-token share totals match Polymarket's ledger for 90.75% of tokens;
  - per-sport net is within 0.5% of Polymarket's realized P&L;
  - wallet gross has an unexplained +1.5% residual (on-chain receipts were unreachable: Polygon RPCs are blocked here).
- **Not observable:** order book history, order placement, cancels, latency and the identity of the external fair value. None of these are inferred as facts.
- **WiseQuant / Algovibes:** the lab is a paid community with no public code. It was not accessed.

The trade explorer (`dashboards/`) shows every fill of every game with
inventory, pair cost, trade-implied reference price and a labelled
explanation.
