# Execution engine

Phase VI. Code: `src/execution_analysis.py`, `src/game_event_study.py`.

**What public data can and cannot establish.** A fill time is the Polygon
block timestamp (1 s resolution, ~2 s blocks). Order placement, cancels,
quote updates, connectivity (WebSocket or otherwise) and latency are **not
observable**. Statements about them below are labelled as hypotheses.

## Observed

| Property | Measurement |
|---|---|
| Fills | 6,060,177 over 378 active days (2025-08-09 → 2026-08-26 09:17:49 UTC) |
| Active minutes | 422,621, i.e. trading in ~78% of all minutes. Every hour of the UTC day is active, with a low of 102k fills at 08:00 UTC and a peak of 454k at 19:00 UTC |
| Concurrency per active minute | median 5 markets / 4 events; p90 16 / 11; max 90 markets / 59 events / 656 fills |
| Side | **BUY only. Zero sells.** Exits are MERGE (17,952, from 2026-03-17) and REDEEM |
| Role | 42.5% of fills maker, but **19.0% of USDC**. Mostly a taker by money |
| Fill size | median $12.47 / 27 shares; p90 $268 / 551 shares; max $344k |
| Common sizes | taker: 5, 10, 20, 9, 30, 8, 6, 7 shares; maker: 5, 10, 20, 2, 100, 30, 50, 25 |
| Price grid | 80% whole-cent, 3% tenth-cent, 22% sub-tick (taker sweeps averaged across levels) |
| Gap between consecutive fills in one market | World Cup median 7 s (12% same block, 55% ≤ 10 s); NBA median 16 s (13% same block, 46% ≤ 10 s) |
| Both sides | 96.6% of 2026 resolved markets with ≥ 250k volume (99% by dollars in the NBA, 94% in the World Cup) |
| Pair completion | not simultaneous: < 0.1% within 2 s; median 4.1 h (World Cup), 38 min (NBA) |

## Behaviour around information events

**World Cup goals (242 that moved the market ≥ 3¢).**

- The market half-reprices about 2 s before ESPN's pitch-clock wallclock: the fastest participants react essentially instantly.
- **SwissTony's taker fills go to zero from +5 s to +35 s after every goal repricing.** There was 1 fill in total, while the rest of the market kept trading about 20k taker trades per 5 s. He resumes at +35 s and reaches about 1.7× his pre-goal rate by +75 s.
- In the 0–5 s window his resting bids are filled almost entirely on the losing side (0.8% aligned by dollars) and his taker buys mostly lift the losing token (31% aligned). He is trading on a value that has not yet updated.
- After the pause, 72% (35–75 s) and 69% (75–300 s) of his dollars sit on the side that rose.

**NFL scoring plays.** Similar, with less resolution: an adverse first 5 s
(23% aligned) and a partial lull rather than a hard stop.

**NBA scoring actions** are continuous, so the cooldown is not visible there.
His taker buying peaks 6–10 s after the scorer logs a basket, with 86% of
dollars on the scoring team and a +477 bps price move in the following 60 s.

## Candidate state machine

This reproduces the observable sequence. Its internals are hypotheses.

```
loop over ~5-16 live markets per minute (24/7, all sports with an in-play feed):
  1. OBSERVE   external in-play fair value F_k (hypothesis: sportsbook / odds-feed / live-scores derived)
               + Polymarket book (not observable historically)
  2. GATE      if F suspended or just jumped (score event) -> cancel bids, no taking (~30-35 s soccer)
  3. TAKE      for each token k: if best ask <= F_k - theta_T  -> buy small clip (5-30 shares), repeat
  4. QUOTE     rest small bids on BOTH tokens below F (buy-only inventory; a NO bid is a YES offer)
  5. FILL      position update; no sells ever
  6. NET       when YES and NO are both held: MERGE pairs -> USDC (from 2026-03-17; ~4 days after
               first fill in World Cup markets)
  7. HOLD      residual to resolution; REDEEM
```

## Simulated replica of the sequence

Running this machine requires F, which is not observable. The two pieces that can be checked directly are:

1. **Gate.** The event study above shows the pause.
2. **Take on information.** The delay test shows that the same orders placed 2 s later, at real later taker prices, lose all of the NBA edge and about half of the World Cup edge. That is exactly what a take-on-fresh-information rule predicts.

A full backtest of the replica on Polymarket is **not executable with public
data**: there is no historical book, no queue position, and no F.

## Consistency with "a WebSocket-driven HFT bot"

| Evidence | Consistent? |
|---|---|
| 24/7 activity, up to 90 markets per minute, thousands of small clips | yes: automated |
| Taker buys peak 6–10 s after NBA baskets; edge gone after one block of delay | yes: event-driven, low latency relative to the Polymarket crowd |
| Hard 30 s pause after goals, stale fills in the first 5 s | yes: a gate keyed to an external feed state, not to Polymarket's own price |
| Being picked off in the first 5 s of goals | he is **not** the fastest participant on goals |
| Transport protocol (WebSocket vs REST), co-location, order latency | **not observable** |
