# Microstructure: order flow, queue behaviour and adverse selection on Kalshi NBA team totals

Sources: `out/audit.json` (15 hour-files, 1,256,629 prints, 94 million book rows), `out/micro.json`,
`out/real_fill_checks.json`. All games research-exposed. Intervals game-clustered.

## Answer

* Simulated fills, cancellations and the 0.5 s replay **do use event-level receipt timestamps**. Two flaws were
  found in the earlier optimistic fill rule and in the earlier controls; neither changes a conclusion (§1).
* **Queue position cannot be recovered**: the feed has no order ids, and on team totals 99.8% of the size that
  leaves an unchanged best level is cancelled, not traded (§1).
* **Real resting orders earned +1.75¢ per contract in the five minutes after being filled**, on 39,000 contracts
  per game. Almost all of it belongs to fills made **after the maker had already moved its quote**; fills at the
  displayed touch earned +0.3¢ (§2, §3).
* A quote is hit **4.6 times as often when the cross-market residual is against it**. That is the adverse
  selection a maker faces, and the residual sees it coming (§4).

## 1. Execution audit (Part 4: what exists and what does not)

| item | finding |
|---|---|
| Exchange timestamps | On trades only (`src_ts_ms`). Book rows carry the collector's receipt time only |
| Receipt minus exchange time | median 12.3 ms, 95th percentile 17 ms, 99th 24–29 ms, never negative, the same on every ladder |
| Book updates | Best bid / ask and size after every change; trust flag (0.0014% of rows untrusted); no crossed rows |
| Displayed size changes | Yes, at the best level. Deeper levels only in the raw tape (not used here) |
| Public trade prints | Yes: price, size, taker side, unique id (0 duplicates, 0 block trades) |
| Aggressor | Yes (`taker_side`). Against the preceding book row 63% of team-total prints sit at or through the touch on the taker's side and 6% on the wrong side; 27% look "inside" only because that row is already post-trade (see tape order) |
| Order identifiers, cancel / replace | **Not in the feed.** A size decrease does not say whose order left |
| Market status | Yes (activation, deactivation, determination) |
| Tape order | The book row that reflects a trade arrives a median 0.1 ms **before** the print (87% of prints have a book row of the same ticker within the previous 50 ms) |
| What removes size at an unchanged best level | Team totals: prints explain **0.2%** of it. Total and spread: 2.0–2.7%. Winner: 14–17% |
| Prints that take the whole displayed size | Team totals 19.5%, total 16.4%, spread 13.8% |
| Print sizes | 59.6% are fractional contract sizes; 6.6% are under one contract |
| Team-total trading | 13.7 prints per traded strike per hour; 844 prints and 40,500 contracts per game in the 20–80¢ band |

Consequences for the simulators:

* **Fills** are decided by comparing each print's price and taker side with the *order's* price, using the
  print's receipt time. Correct in both studies.
* **The 0.5 s arbitrage replay** in `joint_distribution_v1` re-priced each basket on the book as of receipt time
  + 0.5 s. Event-level, correct. It assumed the displayed size was available to us; competing takers were not
  modelled (that study's 19 "completed" baskets are therefore an upper bound).
* **Flaw 1.** The earlier optimistic rule treated a size drop as a cancellation ahead of us and then subtracted
  the print as well; because the book row precedes the print, that double-counts. Optimistic results there are
  too optimistic. Conservative and base results are unaffected. Fixed here.
* **Flaw 2.** The earlier matched-control episodes were seeded with Python's salted `hash()`; they change from
  run to run. Signal rows are unaffected. Here placebos are seeded with crc32.
* **Not verifiable with this archive:** our position among orders at a price; whether an order inside the
  touch keeps the touch; reaction of other makers; market impact; whether large or fractional prints are
  negotiated trades a resting order cannot reach.

The three queue rules bracket less than they appear to. With 99.8% of displayed size cancelling rather than
trading, "nobody ahead cancels" (BASE) and "trade-through only" (CONS) give almost the same fills, and both are
pessimistic about position. A fourth rule (SHARE: a proportional share of every trade at our price) was added as
the opposite assumption.

## 2. What real makers earned (no fill model)

Every print is a maker's fill. Maker result = mid `h` seconds later minus the trade price (mirrored for a maker
who sold), contracts-weighted, 20–80¢ band, more than two minutes left. 133 games, 109,887 prints.

| horizon | all maker fills, ¢ per contract |
|---|---|
| 60 s | +1.65 (1.42, 1.88) |
| 300 s | +1.75 (1.30, 2.23) |
| settlement | +1.48 (−1.10, 4.26) |

By the residual aligned with the maker's side (139 games including the six late ones):

| residual | contracts per game | 60 s | 300 s | settlement |
|---|---|---|---|---|
| strongly against (≤ −3¢) | 4,861 | −0.40 (−1.14, 0.30) | +0.26 (−1.13, 1.71) | +0.4 (−4.0, 4.8) |
| against | 5,684 | +0.57 (0.14, 0.99) | +0.56 (−0.32, 1.43) | −2.2 (−6.8, 2.3) |
| neutral | 22,148 | +1.85 (1.60, 2.13) | +1.80 (1.27, 2.36) | +1.5 (−2.0, 5.0) |
| favourable | 4,685 | +2.42 (1.90, 3.02) | +2.64 (1.13, 4.10) | +5.0 (−1.6, 11.8) |
| strongly favourable (≥ 3¢) | 2,995 | **+4.70 (3.75, 5.81)** | **+5.67 (3.84, 7.60)** | +3.6 (−3.5, 11.5) |

The gradient is monotone at 60 s and 300 s. At settlement nothing is distinguishable from zero.

Other cuts: spread ≤ 2¢ +0.0¢, 3–4¢ +1.3¢, 5–6¢ +2.1¢, ≥ 7¢ +4.8¢ (60 s). Fourth quarter +2.6¢, earlier quarters
1.0–1.4¢. Train / validation / test: +1.6 / +2.2 / +1.3¢. 71% of games positive at 300 s. The top 1% of prints carry
34% of the absolute dollars.

## 3. The finding that survives, and the one that does not

Splitting the same prints by where the trade price sat against the book **one second earlier**:

| trade price vs the touch a second before | share of volume | 60 s | 300 s | settlement |
|---|---|---|---|---|
| at the touch | 46% | +0.35 (0.10, 0.58) | +0.29 (−0.18, 0.76) | +0.2 (−2.7, 3.1) |
| **through it** (worse for the taker: the touch had already gone) | 46% | **+2.99 (2.59, 3.41)** | **+3.37 (2.65, 4.06)** | +2.9 (−0.2, 5.9) |
| inside the spread | 8% | +1.33 (0.63, 2.01) | +0.88 (−0.20, 1.92) | +0.9 (−2.9, 4.8) |

Fills at the touch, by state:

| at the touch | contracts per game | 60 s | 300 s |
|---|---|---|---|
| residual against (≤ −1.5¢) | 4,542 | −1.10 (−1.55, −0.68) | −1.64 (−2.66, −0.64) |
| neutral | 10,151 | +0.53 (0.28, 0.78) | +0.47 (−0.12, 1.00) |
| residual favourable (≥ 1.5¢) | 3,178 | +1.82 (1.20, 2.62) | +2.40 (1.06, 3.73) |
| spread ≤ 2¢ | 7,133 | −0.83 (−1.12, −0.55) | −1.02 (−1.62, −0.37) |
| spread ≥ 7¢ | 2,894 | +3.41 (2.72, 4.13) | +3.54 (2.06, 4.80) |

* **Does not survive:** "resting at the touch on team totals is profitable". On average it is worth +0.3¢.
* **Survives:** makers are paid by takers who trade *after a price move*, at the makers' new, wider quotes; and
  the residual separates good touch fills (+2.4¢) from bad ones (−1.6¢).
* Maker fees: none on team totals. On total and spread ladders real makers earn +0.39¢ and +0.43¢ per contract at
  300 s at the money, and the fee at 50¢ is 0.44¢. Liquidity provision there is priced to zero.

## 4. Fill hazard and fill-conditioned value for a new order (simulated)

A probe that quotes both sides of every strike in the band all the time, joining the touch, with no inventory
limit; 133 games; conservative rule. Order-hours are hours of one resting order.

| residual aligned with the order | order-hours per game | contracts per order-hour | mark-out 60 s | value at settlement | $ per game |
|---|---|---|---|---|---|
| strongly against | 4.1 | **23.9** | −7.12¢ | −6.52¢ | −6.33 |
| against | 8.2 | 10.2 | −4.40¢ | −1.09¢ | −0.91 |
| neutral | 52.2 | 5.2 | −2.69¢ | −1.22¢ | −3.32 |
| favourable | 8.2 | 7.1 | −2.14¢ | +1.71¢ | +0.99 |
| strongly favourable | 4.1 | 10.6 | −1.84¢ | +3.32¢ | +1.43 |

`P(fill | state)`: a resting order is hit 4.6 times as often when the residual is strongly against it as when it
is neutral, and twice as often as when it is strongly in its favour. `E[value | fill, state]` runs from −6.5¢ to
+3.3¢. The product is what matters: the strongly-against state is 5% of quoting time and 78% of the loss.

Queue level (same probe, all states):

| placement | contracts per order-hour | edge at 300 s (mid) |
|---|---|---|
| one tick behind the touch | 4.3 | +1.48¢ |
| at the touch | 7.2 | +0.66¢ |
| one tick inside | 14.0 | +0.26¢ |

Closer to the touch means more fills and less per fill. The total is negative at all three once settlement is
counted (`MAKER_POLICY_REPORT.md` §2).

Pre-positioning: favourable fills from orders that were already resting before the residual formed: 13 contracts
per game (1.1 per order-hour). From orders placed after it formed: 88 (7.2 per order-hour). **An order placed
early does not keep its place**: the touch has moved by the time the residual appears.

Under the SHARE rule the same probe trades 1,071 contracts per game instead of 555 and loses $16.87 instead of
$8.14. More touch fills are more inventory, not more profit.

## 5. How favourable quotes become unfillable and fills become toxic

* A quote on the favoured side sits where the next taker does not want to trade: takers hit the side the residual
  says is wrong. The favoured side gets 7–11 contracts per order-hour; the exposed side 10–24.
* A fill arrives through the level (the market has already moved) far more often than at it. Such a fill is at
  a stale price by construction.
* What the maker then holds can only be sold to a taker who wants the other side at the maker's price. For one
  contract in six that taker never comes, and those contracts settle 19–24¢ below cost.

## 6. Data still needed

1. Per-level book deltas in the normalized layer (they are in the raw tape).
2. Whether the trade message distinguishes negotiated or multi-leg executions.
3. Exchange timestamps on book messages, if the feed has them.
4. Real resting orders. Nothing passive reveals queue priority (`FORWARD_PROTOCOL.md` §5).
