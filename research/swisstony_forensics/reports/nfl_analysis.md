# NFL

Scope: **314 games**, one market each (the game moneyline; he traded no NFL
spreads, totals or props), 8,976 fills, **$2.08M bought**:

| Segment | Games | Bought | Net |
|---|---|---|---|
| Regular season 2025 | 265 | $1.80M | +$40.6k |
| Playoffs + Super Bowl | 13 | $0.26M | −$6.3k |
| Preseason 2025 | 7 | $175 | +$40 |
| Preseason / Week 1 2026 (traded before 2026-08-26) | 29 | $12.2k | +$1.5k |

NFL was a minor venue for this wallet: 0.2% of its dollar volume.

## Result

| | Value |
|---|---|
| Gross | $35,958 (pair $13,547; directional $22,411) |
| Fees | $174 (most NFL markets were fee-free) |
| **Net** | **$35,784** |
| Net-winning games | 163 of 314 |
| Game-bootstrap 95% CI | **[−$68k, +$134k]**. Not distinguishable from zero |

By role and phase:

| | Bought | Net |
|---|---|---|
| Taker, pregame | $432k | +$19.0k |
| Taker, live | $1.41M | −$9.4k |
| Maker, live | $216k | +$26.8k |
| Maker, pregame | $16k | −$0.6k |

**Pairs:** 1.33M paired shares, mean cost 0.987, median 51 min between legs.
77.5% of pairs are taker-taker. None were merged.

## Microstructure

| | Spread vs pre-mid | +10 s | +60 s | +30 min | To resolution |
|---|---|---|---|---|---|
| Taker ($1.74M) | −86 bps | +77 | +195 | +349 | +97 |
| Maker ($0.23M) | +220 bps | −35 | +31 | +616 | +1,148 |
| Crowd taker ($24.9M) | −130 bps | +62 | +101 | +20 | −475 |

His taker buys are followed by larger short-horizon moves than the crowd's,
as in the NBA. The sample is small and the resolution results are noisy.

**Scoring plays** (ESPN NFL play wallclock; 2,357 scoring plays, 1,390 that moved the moneyline ≥ 3¢):

- The market's half-repricing comes a median 13 s after ESPN's play wallclock (p10 −44 s, p90 +62 s). ESPN's NFL clock is play time, which is coarser than soccer's.
- SwissTony traded around 749 of them.
- He keeps some activity in the +5 to +35 s window (59 taker fills across 32 events), so there is no hard pause as in the World Cup.
- In the first 5 s after repricing, 23% of his dollars were on the side that rose (adverse, as in the World Cup).

**Delayed copy** (same token, fees, no impact): his net $35.8k becomes
$18.2k at 0 s, $10.2k at 2 s, $1.6k at 5 s, −$1.7k at 10 s and −$15.9k at
60 s. **The NFL edge, like the NBA's, is speed-dependent.**

## Case studies

**Rams vs Bears, 2026-01-18 (divisional playoff). Largest loser: −$15,359.**

- **Activity:** 94 fills.
- **Live:** he bought 42,433 "Bears" (60 live taker fills at 0.421) and 6,025 "Rams" at 0.655.
- **Outcome:** the Rams won. The Bears residual lost $14,962.
- **Scoring plays:** around each of the five, he made no fills in 0–5 s or 5–35 s after the repricing.

**49ers vs Eagles, 2026-01-11 (wild card). Largest winner: +$10,735.**

- **Positions:** long 27,276 "49ers" at 0.368 (largely live taker buys at 0.373), and 10,338 "Eagles" at 0.630, which make pairs at 0.998.
- **Outcome:** San Francisco won. The 49ers residual paid $10,713.

**Bengals vs Commanders, 2025-08-18 (preseason). Median game: +$9.** Seven
fills, $14 bought.

**Colts vs Texans, 2026-01-04. Largest peak capital ($46.8k): +$9,857.**

- **Positions:** 26 live taker buys of "Texans" at 0.802 ($42.5k) and a small "Colts" leg at 0.195. The pairs cost 0.997.
- **Outcome:** Houston won. The residual paid $9,837.
- **Scoring plays:** none of the nine drew a fill within 35 s of the market's repricing. Fills came 35–120 s after.

The NFL behaviour matches the NBA template: live, mostly taker, short-horizon
information, pairs as a by-product. But the volume is far too small for the
P&L to be statistically meaningful.
