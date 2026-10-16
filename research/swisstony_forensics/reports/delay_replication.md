# Delayed replication (WiseQuant tests, reproduced on World Cup / NBA / NFL)

Code: `src/delay_replication.py`. Rows: `data/normalized/delay_fill_copy.parquet`.
Summary: `data/normalized/delay_summary.json`.

## Method

**Test 2 — fill-by-fill copy.** For each SwissTony fill (token k, size s,
block time t) and delay d, the copier buys s shares of k at the price of the
first public taker BUY of k at or after t + d.

- SwissTony's own taker rows are excluded, since a copier cannot take the liquidity he took.
- Copies are held to resolution.
- Copies pay the nominal taker fee: 0 before 2026-02-20, 0.03·C·p(1 − p) until 2026-07-09, 0.05 after.
- No price impact, which makes every result an upper bound.
- A fill with no later qualifying trade is UNFILLED and excluded, never priced.
- Delays: 0, 2, 5, 10, 30, 60, 600, 3600 s. 1 s is not separable from 2 s at block resolution.
- Variant `outcome_ask` also accepts a taker SELL of the complement at q as an ask of 1 − q (a YES buy can mint against a NO bid).

**Test 1 — position copy.** For each new position (SwissTony's first buy of a
token), spend $100 at the first public taker buy at or after t + d (d = 60 s,
10 min, 1 h), with fees, held to resolution.

- **Baseline:** 1,000 random wallets (≥ 5 positions) from the same markets' taker tapes, copied identically.
- **CI:** market-cluster bootstrap, 2,000 resamples.

## Test 2 results (same-token variant)

SwissTony's own net on the same fills: World Cup $9.19M, NBA $0.98M, NFL $35.8k.

| Delay | World Cup copy net | Unfilled | NBA copy net | Unfilled | NFL copy net |
|---|---|---|---|---|---|
| 0 s | $5,848,683 | 1,107 | $177,074 | 2,976 | $18,206 |
| 2 s | $4,946,983 | 1,668 | −$47,118 | 3,076 | $10,218 |
| 5 s | $4,468,078 | 1,981 | −$263,532 | 3,314 | $1,638 |
| 10 s | $4,233,620 | 2,197 | −$366,468 | 3,544 | −$1,729 |
| 30 s | $3,956,733 | 2,701 | −$519,407 | 4,231 | −$9,111 |
| 60 s | $3,987,825 | 3,586 | −$557,238 | 4,748 | −$15,938 |
| 10 min | $2,944,161 | 36,958 | −$513,963 | 12,854 | −$22,490 |
| 1 h | $1,011,199 | 235,485 | −$488,070 | 131,462 | −$30,747 |

**Copier fees** at 0 s were $3.85M in the World Cup, against $2.98M
SwissTony actually paid net of refunds. His maker fills paid nothing.

**`outcome_ask` variant** (more available liquidity):

| Delay | World Cup | NBA | NFL |
|---|---|---|---|
| 0 s | $8.13M | $733k | $38.6k |
| 2 s | $6.94M | $402k | $26.5k |
| 10 s | $6.69M | $152k | $15.2k |
| 60 s | $6.80M | $63k | $5.9k |
| 10 min | $5.84M | $148k | −$2.5k |

## Test 1 results (position copy, $100 per new position, all three leagues pooled)

| Delay | SwissTony positions | Mean P&L per $100 | 95% CI | Random-wallet median | SwissTony's percentile among 1,000 wallets |
|---|---|---|---|---|---|
| 60 s | 28,035 | −$2.47 | [−3.92, −0.93] | −$4.61 | 54th |
| 10 min | 27,766 | −$3.11 | [−4.59, −1.49] | −$5.63 | 56th |
| 1 h | 26,079 | −$4.04 | [−5.71, −2.25] | −$9.71 | 57th |

**Copying SwissTony's entries ("which market, which side") is worth nothing**
after fees. It is roughly a median wallet's. His edge is in when and at
what price, not in what.

## Comparison with the creator's benchmark

| | Creator (whole wallet, all sports) | This study |
|---|---|---|
| Original P&L | ~$15.35M (2026) | World Cup $9.19M / NBA $0.98M / NFL $0.04M |
| 10 s delay | ~$1.5M (−90%) | World Cup −54% · NBA −137% · NFL −105% |
| 1 min | ~$1.03M | World Cup −57% · NBA −157% · NFL −145% |
| 10 min | ~$331k | World Cup −68% · NBA −152% · NFL −163% |
| 1 h | negative | World Cup +$1.0M (on 68% of fills) · NBA and NFL negative |

**The creator's qualitative claim is reproduced for NBA and NFL**: the edge
is speed-dependent, and replacing his prices with ordinary taker prices
destroys most of it even at 0 delay (NBA −82%).

**The World Cup is the exception.** About 46% of his World Cup profit
survives a 10 s to 1 min delay. Two facts explain it:

1. Taker buying in general made money to resolution in this tournament: crowd taker buys returned +445 bps to resolution.
2. His World Cup edge was more about which side and how much than about seconds.

This is consistent with the World Cup positions being large and directional
(88% of World Cup gross is the directional residual).

**Why delayed copies lose.** A copy pays:

- the spread SwissTony avoided on maker fills (19% of his dollars),
- the full taker fee on everything (he paid nothing as maker and received $2.12M of taker-tier rebates plus $2.22M of fee refunds), and
- in the NBA and NFL, the price after it has already moved (+100 bps within 10 s in the NBA).

The no-impact assumption hides a fourth cost: his clips were small, but at
the World Cup's $370M of taker volume the copier's own impact would not be
negligible.
