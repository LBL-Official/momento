# NCAAB totals market maker: paper replay and paired evaluation

PAPER-ONLY, read-only. Local archive only (`~/MomentoArchive/ncaab/h2pace`); no network, no orders, no production. Code `momento-ncaab/replay_mm/`, machine-readable results `hist/replay_mm_results.json`. Not committed.

**Coverage.** 833 games replayed (all eligible), schedule dates 2026-11-03..11-23. Excluded: 2026-11-02 (118 games, the archive holds no totals quotes that day), 9 without a final total, 2 with a settlement mismatch. DEV = 11-03..11-17 (15 schedule days, 580 eligible games), EVAL = 11-18..11-23 (6 days, 253 eligible games; **EVAL was already spent by earlier studies for other rules**; here it is used once, for a new policy comparison, never for selection). The frozen holdout (11-25+) is untouched except the single UVAMARQ fixture, which feeds no aggregate.

## 1. Bottom line

- **V1 (E0+X0, TTL 30 s) loses money in this replay under the conservative fill bound**: DEV -0.56 $/eligible game, EVAL -0.88 (optimistic bound: -0.16 and -0.64).
- **Chosen on DEV only** (rule: best DEV net $/eligible game, conservative bound, among 75 challengers): `E1-join4|X0|adverse` = join the best NO bid or fair-4c, whichever is lower; V1 exit; cancel when the neighbour fair falls >=2c. DEV 0.02 $/game (paired +0.58 vs V1, 95% CI [0.28, 0.88]); **EVAL -0.42 $/game vs V1 -0.88, paired +0.45 [-0.01, +0.92]**. Optimistic bound: DEV 0.26, EVAL 0.09.
- **Supported: an execution improvement** (the same maker quoting loses fewer dollars when it bids deeper and fills less, because it avoids adverse fills). **Not supported: a repeatable round-trip edge.** The chosen policy is about break-even on DEV (a best-of-75 number, optimistically biased) and negative on EVAL under the conservative bound; its fills still have negative 15/30/60 s executable markouts; net cents per contract flips sign between DEV and EVAL; after fees, the spread captured and the resale drift are roughly cancelled by the loss on the ~16% of contracts that never resell (settlement carry).

## 2. Paired table: V1 vs challengers (qty 25, latency 1.0 s, conservative fill bound unless stated)

Net $ per eligible game on the executable-liquidation basis (residual valued at the L1 NO bid after the taker fee at game end; unsupported part valued 0). Paired delta = challenger minus V1 on the same games, game-clustered bootstrap 95% CI (2000 reps). Fill rate = games with an entry fill / eligible games. Resold = % of acquired contracts sold before settlement.

| policy | DEV net $/game | DEV paired vs V1 [95% CI] | DEV fill rate | DEV resold % | EVAL net $/game | EVAL paired vs V1 [95% CI] | EVAL fill rate | EVAL resold % | DEV net $/game (optimistic) |
|---|---:|---|---:|---:|---:|---|---:|---:|---:|
| `E0\|X0\|ttl30` (V1) | -0.56 | - | 77% | 82 | -0.88 | - | 92% | 90 | -0.16 |
| `E1-join4\|X0\|adverse` (**chosen**) | 0.02 | +0.58 [+0.28, +0.88] | 50% | 84 | -0.42 | +0.45 [-0.01, +0.92] | 65% | 86 | 0.26 |
| `E1-join4\|X0\|ttl30` | -0.01 | +0.54 [+0.25, +0.84] | 52% | 85 | -0.46 | +0.41 [-0.04, +0.87] | 68% | 87 | 0.22 |
| `E1-join4\|X0\|none` | -0.02 | +0.54 [+0.25, +0.83] | 52% | 85 | -0.48 | +0.40 [-0.05, +0.85] | 68% | 87 | 0.25 |
| `E1-improve4\|X0\|none` | -0.03 | +0.53 [+0.28, +0.77] | 62% | 83 | -0.47 | +0.41 [+0.04, +0.78] | 78% | 88 | 0.26 |
| `E1-improve4\|X0\|adverse` | -0.03 | +0.53 [+0.27, +0.78] | 59% | 82 | -0.46 | +0.42 [+0.02, +0.81] | 75% | 87 | 0.27 |
| `E1-improve4\|X0\|ttl30` | -0.06 | +0.49 [+0.25, +0.73] | 62% | 83 | -0.47 | +0.41 [+0.04, +0.78] | 77% | 88 | 0.22 |
| `E1-join3\|X0\|adverse` | -0.21 | +0.35 [+0.09, +0.62] | 54% | 84 | -0.48 | +0.40 [-0.03, +0.84] | 75% | 88 | 0.11 |
| `E1-join3\|X0\|ttl30` | -0.24 | +0.31 [+0.06, +0.58] | 58% | 84 | -0.55 | +0.32 [-0.10, +0.75] | 77% | 88 | 0.10 |
| `E1-join3\|X0\|none` | -0.25 | +0.31 [+0.06, +0.57] | 58% | 84 | -0.56 | +0.31 [-0.10, +0.73] | 77% | 88 | 0.12 |
| `E1-improve3\|X0\|adverse` | -0.30 | +0.26 [+0.07, +0.46] | 68% | 82 | -0.64 | +0.24 [-0.06, +0.54] | 86% | 88 | 0.04 |
| `E0\|X1\|ttl30` | -1.01 | -0.45 [-0.74, -0.17] | 77% | 76 | -1.78 | -0.90 [-1.47, -0.37] | 92% | 78 | -0.93 |
| `E0\|X2\|ttl30` | -1.06 | -0.50 [-0.80, -0.18] | 77% | 78 | -1.66 | -0.78 [-1.35, -0.22] | 92% | 80 | -1.20 |
| `E0\|X3\|ttl30` | -1.17 | -0.62 [-0.92, -0.31] | 77% | 81 | -1.84 | -0.96 [-1.51, -0.43] | 92% | 84 | -1.36 |
| `E0\|X0\|adverse` | -0.52 | +0.04 [-0.06, +0.16] | 75% | 82 | -0.79 | +0.09 [-0.03, +0.25] | 91% | 90 | -0.12 |
| `E0\|X0\|none` | -0.55 | +0.00 [-0.06, +0.07] | 77% | 82 | -0.88 | +0.00 [-0.00, +0.01] | 92% | 90 | -0.14 |
| `E2\|X0\|ttl30` | -1.95 | -1.39 [-1.85, -0.89] | 85% | 86 | -2.90 | -2.02 [-2.77, -1.31] | 94% | 89 | -1.76 |
| `E2\|X2\|ttl30` | -2.16 | -1.60 [-2.09, -1.08] | 85% | 76 | -3.04 | -2.16 [-2.98, -1.35] | 94% | 74 | -2.20 |

12 of 75 challengers have a DEV paired CI above zero; all of them are deeper-bid E1 variants with the V1 exit. Rows other than the top-10 and the listed controls are in the JSON.

### Exit and entry families (mean DEV net $/eligible game, conservative bound; each cell = mean over the 3 cancel rules)

| entry | X0 (V1) | X1 maker +1.25c | X2 +taker TP | X3 +aging/flatten |
|---|---:|---:|---:|---:|
| E0 | -0.54 | -1.01 | -1.05 | -1.17 |
| E1-improve3 | -0.32 | -0.68 | -0.71 | -0.85 |
| E1-improve4 | -0.04 | -0.48 | -0.48 | -0.58 |
| E1-join2 | -0.41 | -0.90 | -0.93 | -1.03 |
| E1-join3 | -0.23 | -0.61 | -0.64 | -0.76 |
| E1-join4 | -0.00 | -0.44 | -0.41 | -0.50 |
| E2 | -1.95 | -2.20 | -2.16 | -2.37 |

Every alternative exit (X1/X2/X3) is worse than V1's own exit, for every entry. X1 sells winners at +1.25c net instead of near fair+2c; X2/X3 pay a 1.8c taker fee and still often cannot get supported size; X3 additionally realises forced-exit losses. E2 (reactive bid after a withdrawal) is the worst entry: consistent with bids placed after a visible bid collapse being filled while the move continues.

## 3. Chosen policy vs V1: full metrics

| metric | DEV V1 cons | DEV V1 opt | DEV chosen cons | DEV chosen opt | EVAL V1 cons | EVAL V1 opt | EVAL chosen cons | EVAL chosen opt |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| eligible games | 580 | 580 | 580 | 580 | 253 | 253 | 253 | 253 |
| opportunities | 6616 | 6616 | 6616 | 6616 | 2656 | 2656 | 2656 | 2656 |
| entered games | 447 | 486 | 288 | 393 | 232 | 241 | 164 | 217 |
| fully closed games | 292 | 338 | 213 | 283 | 173 | 190 | 122 | 179 |
| P(entry fill given eligible game) | 0.77 | 0.84 | 0.50 | 0.68 | 0.92 | 0.95 | 0.65 | 0.86 |
| E[net $ given entry fill] | -0.72 | -0.19 | 0.04 | 0.38 | -0.96 | -0.67 | -0.65 | 0.10 |
| net $ / eligible game (liquidation) | -0.56 | -0.16 | 0.02 | 0.26 | -0.88 | -0.64 | -0.42 | 0.09 |
| net $ / eligible game (settlement carry) | -0.53 | -0.16 | 0.02 | 0.26 | -0.88 | -0.64 | -0.42 | 0.09 |
| net $ / week (liquidation) | -150.63 | -44.08 | 5.92 | 69.18 | -259.03 | -189.09 | -124.90 | 26.47 |
| net c / acquired contract (liq) | -2.27 | -0.43 | 0.16 | 1.09 | -2.17 | -1.08 | -1.98 | 0.25 |
| % acquired resold | 82.26 | 89.10 | 83.96 | 87.81 | 90.16 | 94.83 | 86.02 | 92.61 |
| median s to first exit | 943.49 | 632.31 | 524.42 | 515.67 | 650.24 | 455.34 | 409.66 | 380.23 |
| median s to full exit | 956.21 | 636.94 | 669.00 | 564.05 | 510.82 | 299.13 | 431.16 | 305.79 |
| markout 15 s (c) | -3.25 | -2.44 | -1.77 | -1.71 | -2.87 | -2.29 | -2.61 | -1.61 |
| markout 30 s (c) | -3.12 | -2.50 | -1.40 | -1.53 | -2.74 | -2.20 | -1.99 | -1.19 |
| markout 60 s (c) | -2.92 | -2.32 | -1.22 | -1.13 | -2.49 | -2.13 | -1.90 | -1.11 |
| mean max adverse excursion (c) | -23.27 | -22.48 | -19.58 | -18.83 | -22.68 | -22.65 | -20.13 | -18.64 |
| worst game $ | -15.13 | -14.60 | -14.36 | -12.73 | -17.02 | -15.25 | -12.30 | -9.89 |
| net $ excl. largest winner | -339.39 | -120.08 | -7.19 | 124.45 | -240.28 | -183.04 | -124.14 | 2.43 |
| forced-exit loss $ | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 | 0.00 |
| games with liquidation shortfall | 155 | 147 | 75 | 110 | 59 | 51 | 42 | 38 |

`opportunities` = distinct (game, target strike) pairs the V1 strike rule offered inside the 5..32 min window (not orders). E[net $] = P(entry fill given eligible game) x E[net $ given entry fill] per eligible game: both factors are shown.

Round trips (maker entry / exit kind) and attribution, DEV and EVAL, conservative bound:

| | maker/maker | maker/taker | taker/maker | other | held to settlement | spread capture $ | resale drift $ | settlement carry $ | fees $ |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| DEV `E0\|X0\|ttl30` | 601 | 4 | 0 | 6 | 133 | 458 | 238 | -889 | -115 |
| DEV `E1-join4\|X0\|adverse` | 333 | 1 | 0 | 2 | 67 | 420 | 117 | -460 | -64 |
| EVAL `E0\|X0\|ttl30` | 453 | 0 | 0 | 1 | 47 | 288 | -36 | -387 | -87 |
| EVAL `E1-join4\|X0\|adverse` | 217 | 0 | 0 | 1 | 37 | 248 | -24 | -286 | -45 |

Attribution is model-dependent (fair = neighbour-implied NO value at the fill, mid fallback). Spread capture is positive by construction (we bid below fair); the settlement carry on the lots that never resell more than offsets it.

## 4. Latency, cancel rule and fill-bound sensitivity (chosen entry and exit, qty 25)

| split | bound | cancel | latency 0.5 s | 1.0 s | 1.5 s | 3.0 s |
|---|---|---|---:|---:|---:|---:|
| DEV | cons | none | 0.02 | -0.02 | -0.01 | -0.12 |
| DEV | cons | ttl30 | 0.03 | -0.01 | -0.01 | -0.14 |
| DEV | cons | adverse | 0.05 | 0.02 | 0.02 | -0.08 |
| DEV | cons | V1 `E0\|X0\|ttl30` | -0.41 | -0.56 | -0.53 | -0.69 |
| DEV | opt | none | 0.36 | 0.25 | 0.24 | 0.13 |
| DEV | opt | ttl30 | 0.32 | 0.22 | 0.21 | 0.13 |
| DEV | opt | adverse | 0.37 | 0.26 | 0.21 | 0.16 |
| DEV | opt | V1 `E0\|X0\|ttl30` | -0.08 | -0.16 | -0.19 | -0.31 |
| EVAL | cons | none | -0.51 | -0.48 | -0.49 | -0.40 |
| EVAL | cons | ttl30 | -0.50 | -0.46 | -0.49 | -0.43 |
| EVAL | cons | adverse | -0.38 | -0.42 | -0.38 | -0.41 |
| EVAL | cons | V1 `E0\|X0\|ttl30` | -0.88 | -0.88 | -0.95 | -0.96 |
| EVAL | opt | none | -0.08 | 0.07 | -0.04 | -0.19 |
| EVAL | opt | ttl30 | -0.10 | 0.05 | -0.06 | -0.23 |
| EVAL | opt | adverse | -0.06 | 0.09 | 0.00 | -0.18 |
| EVAL | opt | V1 `E0\|X0\|ttl30` | -0.68 | -0.64 | -0.49 | -0.67 |

Paired effect of the adverse-neighbour cancel vs no cancel (same entry/exit), net $ per eligible game, 95% CI, conservative bound:

| split | latency 0.5 s | 1.0 s | 1.5 s | 3.0 s |
|---|---|---|---|---|
| DEV | +0.03 [-0.04, +0.11] | +0.04 [-0.02, +0.11] | +0.03 [-0.04, +0.10] | +0.04 [-0.00, +0.09] |
| EVAL | +0.13 [-0.02, +0.31] | +0.05 [-0.08, +0.22] | +0.11 [-0.04, +0.27] | -0.01 [-0.12, +0.09] |

The cancel rule is a second-order effect: the confidence intervals include zero at every latency. Cancels are credited only when the cancel's effective time (decision + latency) precedes the print by more than 1 s; ambiguous ordering gets no credit. The rule fires very often (dozens of cancel/re-post cycles per game), which would also run into the bot's order-rate limit.

Taker-depth variants (strict-print fills, qty 25, DEV): print-supported vs L1-assumed-sufficient taker exits change the chosen policy by -0.01 $/game and V1 by -0.01 $/game: V1 and the chosen exit rarely use takers, so depth uncertainty does not drive the result. The depth-sensitive policies are X2/X3 (see section 2), which lose either way.

## 5. Capacity (diagnostic only; same tape, so print support is the only limit)

| split | policy | bound | 25 contracts $/game | 100 | 800 | net c/contract 25 | 100 | 800 |
|---|---|---|---:|---:|---:|---:|---:|---:|
| DEV | `E0\|X0\|ttl30` | cons | -0.56 | -2.09 | -15.52 | -2.27 | -2.50 | -6.02 |
| DEV | `E0\|X0\|ttl30` | opt | -0.16 | -1.30 | -12.04 | -0.43 | -1.01 | -2.93 |
| DEV | `E1-join4\|X0\|adverse` | cons | 0.02 | -0.59 | -6.33 | 0.16 | -1.40 | -4.50 |
| DEV | `E1-join4\|X0\|adverse` | opt | 0.26 | 0.05 | -5.22 | 1.09 | 0.06 | -2.32 |
| EVAL | `E0\|X0\|ttl30` | cons | -0.88 | -3.61 | -19.89 | -2.17 | -2.76 | -4.73 |
| EVAL | `E0\|X0\|ttl30` | opt | -0.64 | -2.95 | -19.49 | -1.08 | -1.56 | -3.20 |
| EVAL | `E1-join4\|X0\|adverse` | cons | -0.42 | -1.94 | -15.39 | -1.98 | -2.69 | -6.12 |
| EVAL | `E1-join4\|X0\|adverse` | opt | 0.09 | -0.30 | -12.91 | 0.25 | -0.26 | -3.30 |

Size makes it worse, not better: the chosen policy goes from about break-even at 25 contracts to a loss at 100 (conservative bound; about zero under the optimistic bound) and a clear loss at 800 under both bounds. Larger lots add inventory that cannot be resold and shortfall on liquidation; 800 is not a tradable size on this evidence. These replays cannot show market impact (our own order does not move the tape), so the true large-size result is worse than shown.

## 6. Fixture: Virginia-Marquette (KXNCAAMBTOTAL-26NOV25UVAMARQ), execution check only

Frozen-holdout game: used only to look for the tape candidates of the known account round trip; nothing fitted; not in any aggregate. Our own fill records are not on this Mac. Only the 19:00-20:00Z hour was downloaded locally.

- Fee check: cost $124.00 and sales $174.00 reproduce exactly; gross +$50.00; net $47.48 implies $2.52 of fees. Modelled all-maker fees (`calc.fee`, ceil per leg: 200@47c = 0.88, 100@30c = 0.37, 300@58c = 1.28) = $2.53, one cent above the implied $2.52 (per-fill rounding). Consistent with a pure-maker round trip; all-taker would be $10.08.
- Strike candidates in the 19Z hour (NO-price prints; contracts):

| strike (suffix) | prints | contracts <=30c | in 29-32.5c | >=56c | >=58c |
|---|---:|---:|---:|---:|---:|
| 117 | 21 | 2037.5 | 166.8 | 0.0 | 0.0 |
| 121 | 86 | 1705.5 | 62.5 | 0.0 | 0.0 |
| 125 | 448 | 1080.3 | 3092.3 | 0.0 | 0.0 |
| 129 | 296 | 4.0 | 390.1 | 5166.8 | 4614.9 |
| 133 | 290 | 0.0 | 0.0 | 13465.5 | 13451.9 |

Strike 129 is the only one that trades both near 30c (first at about 3085 s into the hour, 390 contracts in 29-32.5c) and later at 58c or above (4,615 contracts), and has about 1,614 contracts near 47c; but only 4 contracts traded at or below 30c, so 100 contracts at 30c is not supported by strict-through prints. Strike 125 supports a 30c buy (1,080 contracts at or below 30c) but never trades at 56c or higher inside this hour, so a 58c sale would have to fall after 20Z (not downloaded). **The tape does not make the strike unambiguous; no strike is asserted.** The 47c and 58c legs have ample print size on strikes 125/129/133.

## 7. How the replay works (short)

- Time: 1 s grid of RECEIPT-time state. Quotes from `panel/quotes` (top-of-book only, about 1 Hz snapshots), prints from `ext/trades` (block trades dropped), game minute from ESPN `first_seen_ns`. Decisions every 4 s (the V1 loop) or every second for reactive logic; a decision reaches the exchange after the latency (default 1.0 s).
- Fair value: leave-one-out neighbour fit (`calc.neighbor_fair`) on strikes whose last quote update is <=60 s old; mid fallback as in V1; zero model tilt.
- Fills (print-only): conservative = prints strictly through our price; optimistic = at-or-through. Partial fills = sum of print counts after arrival and before expiry/cancel; each print is consumed once. Fee = `calc.fee` per fill (ceil to the cent), maker 0.0175, taker 0.07.
- Taker exits (reduce-only IOC) execute at the L1 NO bid observed at arrival (limit = the decision bid). Print-supported (conservative): quantity limited to prints in the following 5 s at prices >= the bid. L1-assumed-sufficient (optimistic): full size. Bound labels travel together: `cons` = strict prints + print-supported takers; `opt` = at-or-through + L1-sufficient (a separate run crosses them).
- Residual inventory is never valued at the last trade: (i) liquidation = L1 NO bid at game end net of the taker fee, quantity limited by trailing 30 s of prints at >= bid (shortfall valued 0 and flagged), (ii) settlement carry from the true result (final total incl. overtime; NO wins iff final < strike suffix).
- One open lot per game at a time; after a full exit the policy may re-enter while the 5..32 min window is open. Budget ($50) never binds at 25 contracts. V1's inventory skew on bids is not applied (partial lots are small).
- Policies, constants and hashes: `hist/replay_mm_results.json` (`policies`, `constants`, `constants_hash`). E1 improve-2c is identical to E0 and is not run twice. 76 policies x 2 bounds x all games.

## 8. Limitations (all of them)

- Print-only fills: queue position is unknowable. Conservative and optimistic bounds bracket it but are not exact; the gap between them is large (about 0.2-0.4 $/game), so the sign of the chosen policy's result depends on the bound.
- Quotes are top-of-book prices only (sizes dropped, about 1 Hz snapshots); displayed depth is unknown, so taker size is bounded only by prints. A bid that exists in the snapshot may be gone at arrival (we do not model reject/self-trade).
- Receipt-time ordering: quotes, prints and ESPN polls carry our receipt time, not exchange time; the cancel race uses a 1 s ambiguity band. Our own order/ack timestamps are not available. ESPN clock is up to ~15 s stale.
- Our orders do not move the tape: no impact, no self-competition. Capacity numbers are therefore an upper bound on what size could do.
- Fees are charged per print fill with ceil to the cent, slightly overstating fees when a lot fills in many small pieces (fixture: 1 cent over per round trip).
- Coverage: Kalshi KXNCAAMBTOTAL games captured by the archive 2026-11-03..11-23 (833 eligible games); 2026-11-02 has no totals quotes; games with a missing final total or settlement mismatch are excluded. Not a statement about all D-I games or any other week. DEV 15 days, EVAL 6 days: about 2 and 1 weeks, so $/week figures are very noisy.
- EVAL was spent by earlier studies for other rules; it is a fair out-of-sample check for the policy chosen here (chosen on DEV only) but not a pristine holdout. The chosen policy is best-of-75 on DEV, so its DEV number is biased upward; the CI on EVAL (conservative) just touches zero.
- Strike choice is V1's (widest spread, mid 25-75); eligibility and 'opportunity' are defined on that rule. The reactive E2 uses the replay_scalp withdrawal rule with a pre-drop bid band of 20-80c, which I set after seeing the detector fire on wing strikes in one game; it is the one parameter chosen with a look at data.
- V1 here is autobot.py's `plan` as read on 2026-11-26 (30 s expiry, requote >=1c, fair+2c offer with inventory skew, IOC at +5c). The live params file also has an exit controller (tp 1.25c, aging, flatten) that autobot.py does not yet implement; X1-X3 are the predeclared stand-ins, not the engineer's code.
- Residual inventory is valued at the game-end L1 bid; because the market is almost settled by then, liquidation and settlement carry nearly coincide, so this does not test mid-game liquidation depth.
- No hedging, no other strikes held, no cross-strike inventory, no budget interaction between games, no rate limits (the adverse-cancel rule would hit them).

## 9. Reproduce

```
cd momento-ncaab; PY=graphento/backend/.venv/bin/python
$PY -m pytest replay_mm/tests -q          # 15 tests
cd replay_mm; $PY run_eval.py main        # ~30 min, one schedule date at a time, 3 forked workers
$PY -m replay_mm.analysis                 # DEV selection
$PY run_eval.py extra "E1-join4|X0|adverse"
$PY -m replay_mm.report "E1-join4|X0|adverse" && $PY make_md.py > ../REPLAY_MM.md
```
