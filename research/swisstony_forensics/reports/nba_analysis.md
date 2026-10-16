# NBA (2025-26 season, Oct 2025 – Jun 2026)

Scope: **1,354 games** (preseason, regular season, play-in, playoffs, Finals),
10,275 markets, 436,559 fills, **$39.5M bought**. By dollars he trades
moneylines ($22.7M), spreads ($10.2M) and totals ($6.6M); no player props.
Public taker tapes: 10,275 markets, 11.7M taker trades. 1,230 markets have
Gamma `volume = 0` despite full tapes (Gamma metadata gap, see
`data_completeness.md`).

## Result

| | Value |
|---|---|
| Gross | $1.07M (pair $0.82M, directional $0.25M) |
| Fees, net of refunds | $0.08M |
| **Net** | **$0.99M** (Polymarket's realized P&L for `nba-*`: $0.99M) |
| Taker net / maker net | $0.95M / $0.04M |
| Live net / pregame net | $0.95M / $0.03M |
| Net-winning games | 746 of 1,354 |
| Game-bootstrap 95% CI of net | **[+$0.35M, +$1.21M]**, P(≤ 0) < 0.1% |
| Peak capital per game | median $23.9k, max $425k (Spurs–Knicks, 2026-06-08, June 2026 Finals series) |

| Market type | Bought | Pair | Directional | Net | Net bps |
|---|---|---|---|---|---|
| Spreads | $10.2M | $0.25M | $0.21M | $0.43M | 419 |
| Moneyline | $22.7M | $0.50M | −$0.18M | $0.29M | 129 |
| Totals | $6.6M | $0.08M | $0.22M | $0.27M | 411 |

In the NBA, **pairs are most of the P&L (77%)**. Two-way trading where the
second leg is bought after the price has moved his way:

- Mean pair cost 0.977; p10 / p50 / p90 0.77 / 0.98 / 1.18.
- Median 38 minutes between legs; 70% of pairs completed within an hour.
- Only 17% of pairs were merged, because merging started on 2026-03-17.

## A short-horizon information edge

Markouts in bps of notional:

| | Bought | Spread vs pre-mid | +10 s | +60 s | +5 min | +30 min | To resolution |
|---|---|---|---|---|---|---|---|
| SwissTony taker | $31.3M | −98 | +100 | **+257** | +320 | +387 | +313 |
| SwissTony maker | $6.3M | +257 | −102 | −103 | −112 | −123 | +27 |
| Crowd taker (619k random buys, same markets) | $143.3M | −139 | +78 | +98 | +130 | +184 | +275 |

| 60 s markout (spread + move) | SwissTony | Crowd |
|---|---|---|
| Taker | **+160 bps** | −41 bps |

His NBA taker buys are followed within a minute by a price move two and a
half times the crowd's. That is the signature of information that reaches
him before the Polymarket book.

**Timing relative to official scoring actions** (NBA liveData `timeActual`; live moneyline taker buys):

| Time since last score | His $ | Share on the scoring team | 60 s move after his buy | Crowd share on scorer | Crowd 60 s move |
|---|---|---|---|---|---|
| 0–2 s | $0.76M | 62% | +296 bps | 50% | +255 bps |
| 3–5 s | $0.86M | 69% | +405 bps | 69% | +215 bps |
| **6–10 s** | **$3.29M** | **86%** | **+477 bps** | 78% | +394 bps |
| 11–20 s | $2.12M | 58% | +171 bps | 67% | +193 bps |
| 21–40 s | $3.32M | 72% | +244 bps | 64% | +155 bps |
| > 80 s | $2.95M | 56% | +189 bps | 59% | +151 bps |

His taker buying peaks **6–10 s after a basket is logged**, overwhelmingly on
the team that scored, and the price then moves ~4.8% his way.

**Out-of-sample direction model** (live team/totals fills, chronological 70/30 split by game, 102,663 test fills):

| Model | Market features only | + game state | Game state only |
|---|---|---|---|
| Taker AUC | 0.568 | **0.696** | 0.658 |
| Maker AUC | 0.607 | 0.606 | 0.575 |

**Game state measurably explains which side he takes; it explains nothing
about his maker fills.** On average the side he buys has scored +1.64 points
in the previous 60 s, against +0.41 for the side he does not buy.

**Cross-venue, Kalshi KXNBAGAME** (1,341 of 1,354 moneylines matched, 832k aligned 10 s points):

- **Kalshi leads Polymarket by about 10 s.** Correlation of 10 s changes: 0.39 at lag 0, 0.57 when Polymarket is 10 s behind, 0.04 when Polymarket leads by 10 s.
- **Kalshi is not his anchor.** His taker buys are only weakly separated from the crowd's by the Kalshi−Polymarket gap (AUC 0.55).
- **His buys lead Kalshi too.** Kalshi moves +0.55¢ his way in the next 60 s, against +0.17¢ after crowd buys.

Whatever he is reading is faster than both prediction markets: a live
scoring feed or a sportsbook in-play line.

## Speed is the whole edge

Fill-by-fill copy at the next public taker buy of the same token, with fees and no price impact:

| Copy delay | 0 s | 2 s (one block) | 5 s | 10 s | 60 s | 10 min |
|---|---|---|---|---|---|---|
| Copy net | $177k | −$47k | −$264k | −$366k | −$557k | −$514k |

His own net on the same fills was $0.98M. **One Polygon block of delay
erases it.** With the more liquid "outcome ask" variant (complement sells
allowed) the copy keeps $733k at 0 s, $402k at 2 s, $152k at 10 s and $63k
at 60 s. Same conclusion.

## Selection beyond price (to resolution)

Against crowd buys matched on market type, phase and 5¢ price bucket:

- **Taker:** +0.69¢/share (95% CI [−1.0, +2.4]¢).
- **Maker:** −0.83¢/share.

The resolution-level edge is small and noisy. The money is made in the first
minute.

## Case studies

**Kings vs Bucks, 2025-11-01. Largest loser: −$42,106.**

- **Activity:** 221 fills, all taker. The game came early in the season, before he had a meaningful maker presence.
- **Pregame:** he bought 80,016 "Bucks" at an average 0.673, mostly in 70 pregame taker fills ($46.6k at 0.726).
- **Live:** some "Kings" as well (22,358 at 0.473).
- **Outcome:** the Kings won. The Bucks residual lost $38,786, and pairs at 1.146 cost $3,262.
- **Takeaway:** a pregame directional loss. Pregame is not where his NBA edge is: pregame NBA nets only $27.7k on $5.2M.

**Rockets vs Trail Blazers, 2026-01-09. Largest winner: +$37,136.**

- **Activity:** 496 fills, 276 of them maker, across 7 markets.
- **Live:** he bought 57,088 "Trail Blazers" at an average 0.219 (Portland trailing), as maker and taker. He also bought 11,266 "Rockets" at 0.688, which make pairs at 0.907.
- **Outcome:** Portland came back to win. The directional residual paid $35,787.

**Grizzlies vs Spurs, 2025-12-02. Median game: +$336.** Two-way trading in
the moneyline and three totals lines. Pairs at 1.036 lost $693, offset by the
Spurs residual (+$2,902) and the totals.

**Spurs vs Knicks, 2026-06-08. Largest peak capital: +$18,434.**

- **Activity:** $469k bought and peak capital $425k across 67 markets (alternate spreads and totals). 4,513 fills, 1,433 of them maker.
- **Merging:** 248k shares merged.
- **P&L:** pairs +$5,391, directional +$17,562, fees $4,518.
