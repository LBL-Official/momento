# Final strategy reconstruction: SwissTony (Polymarket)

Data:

- 6,060,177 wallet fills, of which 0 are sells.
- 208,315 non-trade ledger rows.
- 340,891 Polymarket position-ledger rows.
- 23,763,076 public taker trades in the 15,416 World Cup / NBA / NFL markets he traded.
- 835,577 game events.
- 40.5M Kalshi KXNBAGAME trades.

Each claim below is labelled with its evidence, size and confidence. The
detailed reports are linked at the end.

## Summary

SwissTony is an automated, always-on, **buy-only** sports trader. It runs
live, mostly as a **taker**, in thousands of markets. It gets two-way
exposure by buying the complement token instead of selling, and it recycles
the matched pairs through MERGE. In NBA and NFL its money comes from **acting
on game-state information seconds before Polymarket reprices**: the edge is
gone after one 2 s block of delay. In the World Cup the money came from
**large directional positions held to resolution.** Those positions were
mostly on the high-probability "No / Under / favourite-cover" side, entered
cheaply relative to the crowd, and with a hard trading pause after every
goal. That pattern fits an engine anchored to an external in-play odds feed.

**Riskless complementary-token arbitrage, passive market making and mean
reversion do not explain the profits.**

## The 15 questions

**1. What is SwissTony actually trading?**

- Live game-state information against a slow venue, plus directional inventory carried to resolution. By dollars it is a taker (81% of USDC); maker fills are 42.5% of rows.
- *Evidence:*
  - World Cup taker net $8.08M vs maker $1.10M; NBA $0.95M vs $0.04M.
  - Taker buys are followed by price moves of +257 bps (NBA) and +70 bps (World Cup) within 60 s.
- *Confidence:* high for "taker on information", high for "not outcome prediction from pregame models" (pregame NBA nets $28k on $5.2M).

**2. Why does he systematically acquire both outcomes?**

- Because buying NO at q is selling YES at 1 − q. He never sells; all two-way trading goes through complement buys, and MERGE turns matched pairs back into USDC.
- *Evidence:*
  - 0 sells in 6.06M fills.
  - $266M merged from 2026-03-17.
  - 97% of World Cup pairs were merged before resolution.
  - Pair legs are bought hours apart (median 4.1 h World Cup, 38 min NBA), not simultaneously.
  - 96.6% of 2026 resolved markets with ≥ 250k volume had both sides bought (confirms the creator's ~96%).
- *Confidence:* high.

**3. Does he primarily make markets or take liquidity?**

- Takes. Makers are 19% of dollars and 4–12% of target-league net.
- His maker fills earn the spread (+93 bps World Cup, +257 bps NBA vs pre-trade mid) but are adversely selected (−28 / −103 bps at 60 s).
- *Confidence:* high. This contradicts the creator's emphasis on "others trading against his liquidity" for these three sports.

**4. Is complementary-token arbitrage responsible for his profits?**

- No.
- **As held:** pair costs are dispersed (p10 0.78 / p50 0.99 / p90 1.21) and only 55% of paired shares cost under $1.
  - Pairs contribute 12% of World Cup gross and are net negative on the 188k non-target markets (−$2.9M).
- **As a strategy:** buying both tokens at the next prints after a sub-$1 signal costs 1.009–1.014 on average (replica A).
- *Confidence:* high.

**5. Does mean reversion explain his trade timing?**

- No. His taker buys follow neutral-to-rising paths (+0.99¢ over the prior 5 min in the World Cup) and are followed by continuation in every prior-move bucket (NBA +1.2 to +2.1¢).
- A dip-buying replica loses 1.0–1.9¢/share out of sample (replica C).
- *Confidence:* high.

**6. What is his most plausible mathematical price anchor?**

- A live fair value F derived from game state or from an external in-play line, which reaches him before Polymarket (and before Kalshi) reprices.
- **Polymarket-tape anchors are ruled out:** no past anchor (mid, last, VWAP 60/300/900 s, EWMA 30/120/600 s) separates his buys from the crowd's (AUC 0.49–0.58). Kalshi does not either (AUC 0.55).
- **The 60 s-ahead price separates best** (AUC 0.60–0.66).
- **Game state raises out-of-sample direction AUC** from 0.57 to 0.70 (NBA taker) and from 0.68 to 0.74 (World Cup taker).
- *Confidence:* medium-high that F is external and event-driven. **The exact source cannot be identified** (see 15).

**7. What are his likely entry, exit and inventory rules?**

- **Entry:** take small clips (median 27 shares) when the ask is below F by a threshold. Rest small bids on both tokens.
- **Pause:** trading stops completely while F is suspended. In the World Cup, 1 fill across 242 goals in the +5 to +35 s window.
- **Exit:** none by selling. Merge pairs, redeem the rest.
- **Inventory:** the residual leans to the high-probability side in the World Cup ("No" $108M, Under $89M, exact-score "No" $102M, vs "Yes" $42M, Over $34M). Peak capital per match: median $1.9M, max $14.9M.
- The threshold and skew parameters are not identifiable without quotes or F.
- *Confidence:* high for the observable parts, low for parameter values.

**8. Does he need sports statistics or game-state data?**

- Yes, for the taker side.
- *Evidence:*
  - NBA buying peaks 6–10 s after an official basket, 86% on the scorer, followed by a +477 bps move.
  - Game state adds +0.13 AUC (NBA) and +0.06 AUC (World Cup) out of sample.
  - The World Cup goal pause.
- He does not need them for maker fills (no AUC gain).
- *Confidence:* high.

**9. Why do delayed replicas lose so much profitability?**

- Three costs, which vary by league:
  - The copier pays the spread he avoided as maker and the full taker fee he partly avoided through refunds ($2.22M) and taker-tier rebates ($2.12M).
  - In NBA and NFL the price has already moved: $0.98M becomes −$47k at 2 s.
  - The 0 s "ordinary buyer price" copy alone loses 82% in the NBA.
- **In the World Cup, 46% survives 10 s.** Copying his new positions (not fills) at +60 s is worth −$2.47 per $100, which is the 54th percentile of 1,000 random wallets.
- *Confidence:* high (upper-bound method, no price impact).

**10. What share of profit comes from spread capture, pairing, direction and other mechanisms?**

| Mutually exclusive accounting | World Cup | NBA | NFL |
|---|---|---|---|
| Pairing (round trips) | $1.41M | $0.82M | $0.01M |
| Direction (residual to resolution) | $10.76M | $0.25M | $0.02M |
| Net fees | −$2.98M | −$0.08M | −$0.00M |
| **Net** | **$9.19M** | **$0.99M** | **$0.04M** |

- **Wallet-level additions:** maker rebates $0.36M, taker rebates $2.12M, rewards $0.11M.
- **Causal overlay:** maker fills contribute $1.10M / $0.04M / $0.03M. "Spread capture" is inside these numbers, not additive.
- *Confidence:* accounting high (reconciles to Polymarket's per-sport realized P&L within 0.5%). Wallet gross has a +1.5% unexplained residual.

**11. What changes between World Cup, NFL and NBA?**

| | World Cup | NBA | NFL |
|---|---|---|---|
| Bought | $450.8M | $39.5M | $2.1M |
| Markets per game | 46 | 7.6 | 1 (moneyline only) |
| Net (bootstrap 95% CI) | $9.19M [−5.1, +24.4]M | $0.99M [+0.35, +1.21]M | $0.04M [−0.07, +0.13]M |
| Main P&L term | directional (88%) | pairs (77%) | mixed |
| Pregame share of buying | 49% | 13% | 21% |
| Edge after 10 s copy delay | 46% kept | gone | gone |
| Around score events | hard 30 s pause | buys 6–10 s after baskets | partial lull |
| Peak capital per game (median) | $1.92M | $23.9k | $4.6k |

- The NBA is a statistically clean, speed-dependent information edge.
- The World Cup is a large, outcome-exposed book (P(net ≤ 0) = 10.5% across 104 matches).
- The NFL is too small to tell.
- *Confidence:* high on the description, medium on whether the World Cup edge is skill. The matched selection test gives +1.65¢/share with CI [−1.3, +4.7]¢.

**12. Which observations are consistent with a WebSocket-driven HFT bot?**

- *Consistent:*
  - 24/7 activity in about 78% of all minutes.
  - Up to 90 markets per minute.
  - Thousands of small clips.
  - A trading response 6–10 s after NBA baskets.
  - An edge that dies in one block.
  - An exact, repeatable post-goal gate.
- *Not established by public data:* the transport (WebSocket vs REST), order latency, cancels and quotes.
- *Counter-evidence to "fastest bot":* he is picked off in the first 5 s of goals, and Kalshi and other Polymarket traders reprice NBA baskets earlier than he trades.
- *Confidence:* medium. The automation is certain; the "HFT" label is relative.

**13. What would be required to build a comparable strategy?**

- A sub-10 s in-play fair value: a licensed live data or odds feed.
- A multi-market taker engine with a suspension gate.
- Buy-only inventory logic with merge.
- Collateral of about $2–15M per big match for World-Cup-scale books.
- A venue whose prices lag the feed and whose fees are around 0.03 · p(1 − p) or lower.
- **Public-tape replicas:** buying the NBA scorer 1 s after the official log earns +1.2¢/share out of sample on Polymarket (replica G, 43,713 test trades), and the Kalshi-lead ≥ 5¢ rule +6.7¢ (n = 609).
- *Confidence:* medium. These are upper bounds with no queue or impact.

**14. Can its economic mechanism transfer to Kalshi?**

- Mechanically yes: one YES/NO book, native netting, no merge needed.
- Economically, barely:
  - Kalshi's KXNBAGAME taker fee (0.07) turns his NBA taker result from $899k into $95k.
  - The maker fee makes his NBA maker leg negative.
  - Kalshi is the faster venue: half-repriced 5 s after an official basket vs 12 s on Polymarket, and it leads Polymarket by about 10 s.
- A Momento taker driven by public liveData would arrive after most of the move. See `kalshi_applicability.md`.
- *Confidence:* medium-high.

**15. Which parts of the algorithm remain unidentifiable?**

- **The source of F:** sportsbook feed, OpticOdds, Sportradar, or an in-house model on a fast scores feed. They are observationally equivalent here: no historical in-play odds, and Kalshi is the only synchronized external venue.
- **Thresholds, quote offsets and inventory skew:** no quotes, no F.
- **Order placement latency, cancels, transport.**
- **Why the World Cup residual leaned "No/Under":** model view vs flow vs risk limit.
- **The source of the +1.5% wallet-gross residual:** on-chain receipts would settle it, but RPC is blocked here.
- **What would distinguish the F sources:** historical Pinnacle/Betfair in-play odds at second resolution, or Polymarket order-book snapshots.

## Simplest explicit system consistent with the data

```
state:   F_k(t)  external in-play fair value of token k, with suspension flag S(t)
taker:   if not S(t) and ask_k(t) <= F_k(t) - theta_T(p, fee): buy clip_k   (clip ~ 5-30 shares, repeat)
maker:   if not S(t): bid_k = F_k(t) - theta_M on BOTH tokens (small size)
gate:    on S(t) (score event) or |dF| large: cancel bids, stop taking until feed resumes (~30-35 s soccer)
netting: when min(YES, NO) > 0: MERGE -> USDC
exit:    hold residual to resolution; REDEEM
```

## The strongest falsifiable hypothesis

> **SwissTony's taker orders are triggered by a live fair value that updates
> before Polymarket's book. Its suspension after score events causes the
> observed 5–35 s silence.**

It would be falsified by:

1. Historical in-play odds showing no lead over Polymarket at his trade times.
2. Finding his post-goal silence also in markets or matches where sportsbooks do not suspend.
3. Order-book snapshots showing his quotes did not move until Polymarket's own price moved.

## Research replicas (Phase X)

These are public tapes only. Execution is at the first real print 2 s after
the signal, with fees, no queue and no impact. Parameters were chosen on the
first 70% of games and the results below are for the last 30%.

| Replica | Out-of-sample result | Verdict |
|---|---|---|
| A. Buy both tokens when combined prints < $1 | pair cost 1.009–1.014; net −1.9 to −2.5¢/pair | Not harvestable |
| C. Buy a token after a ≥ 3¢ drop in 5 min (live) | −1.0¢/share (140,748 trades, 529 games) | Rejected |
| E. NBA: buy the Polymarket side Kalshi says is cheap by ≥ 5¢ | +6.7¢/share to resolution, +4.1¢ at 60 s (609 trades, 159 games) | Promising, small sample |
| G. NBA: buy the scoring team 1 s after the official log | +1.2¢/share to resolution, +0.84¢ at 60 s (43,713 trades, 382 games); +0.7¢ at a 6 s trigger | Stable train → test; speed-decaying |
| B. Passive two-sided market making | Not executable without a book or queue. SwissTony's own maker fills: +65 / +154 bps at 60 s before fees (World Cup / NBA), with adverse selection −28 / −103 bps | Upper bound only |

## Creator's (WiseQuant / Algovibes) claims, verified

| Claim | Finding |
|---|---|
| ~1.6M fills | 1.47M (2026) / 1.73M (all-time) fills in resolved markets with ≥ 250k Gamma volume; 6.06M fills overall |
| ~14,000 markets in 2026 | 11,340 first traded in 2026 (14,138 all-time) at ≥ 250k volume; 183,419 markets overall in 2026 |
| ~$15.4M 2026 profit | $15.31M realized in 2026 (`/v2/user-pnl`); $17.89M economic |
| ~96% of markets both sides | 96.6% (2026, ≥ 250k) |
| World Cup exceptionally profitable | yes: $9.13M realized in the World Cup window; $9.19M net in `fifwc` markets |
| Stopped ~2026-08-26 | last fill 2026-08-26 09:17:49 UTC |
| Maker + taker ≈ 2 × volume | true in shares, exactly (median gap 0.0000% on 60 markets); false in USDC (maker/taker 0.95) |
| Leaderboard agreement ~0.1% | our per-sport ledger vs Polymarket within 0.5%; wallet gross +1.5% |
| 10 s delay → ~$1.5M (−90%) | NBA / NFL: edge gone at 2–10 s. World Cup: 46% kept at 10 s. Creator's whole-wallet figure not re-run (non-target sports' tapes not downloaded) |
| Edge mostly from others hitting his liquidity | not for these sports: makers are 4–12% of net |

## Detailed reports

[source_methodology](source_methodology.md) · [data_completeness](data_completeness.md) ·
[pnl_attribution](pnl_attribution.md) · [world_cup_analysis](world_cup_analysis.md) ·
[nba_analysis](nba_analysis.md) · [nfl_analysis](nfl_analysis.md) ·
[game_by_game](game_by_game.md) · [pricing_anchor](pricing_anchor.md) ·
[execution_engine](execution_engine.md) · [delay_replication](delay_replication.md) ·
[kalshi_applicability](kalshi_applicability.md)
