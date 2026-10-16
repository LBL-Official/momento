# Sources and methodology

## 1. Wallet identity

| Check | Result |
|---|---|
| Gamma `/public-profile?address=0x204f…5e14` | `name: swisstony`, `proxyWallet` equals the address, profile created 2025-07-29 |
| Data API `/v2/leaderboard?user=` | `user_name: swisstony`, all-time P&L rank 2 overall and rank 1 in sports, volume rank 1 |
| Bio | "So long, and thanks for all the fish" (the account stopped trading on 2026-08-26) |

The address is the Polymarket proxy wallet that holds positions and signs
fills, so every Data API query is keyed on it. No attempt was made to identify
the person behind it.

## 2. WiseQuant / Algovibes lab

`https://lab.wisequant.app` returns HTTP 302 to
`https://www.skool.com/algovibes-research-lab-8444`. That page belongs to a
private, paid Skool community (US$39/month, 29 members when checked on
2026-10-15). It advertises "full notebooks + code" for members, but nothing on
it publicly describes:

- the downloader
- the wallet profit engine
- the copy-trading backtester
- the wallet tracker
- the SwissTony dataset

No repository or dataset is public. Nothing was purchased or accessed behind
the paywall. The creator's figures (45,283 markets, 459M fill records,
SwissTony's 1.6M fills, $15.35M, and the delay results) are therefore treated
as claims to verify, and the method was rebuilt from public endpoints. The
YouTube transcript mentioned in the brief was not supplied.

## 3. Endpoints actually used (probed 2026-10-15)

| Purpose | Endpoint | Notes verified by probing |
|---|---|---|
| Wallet fills | `GET data-api.polymarket.com/v2/trades?user=&taker_only=false&start=&end=&limit=1000` | Keyset cursor. **Filters are not in the cursor and must be restated on each page.** A cursor sent with `user` alone silently drops `start` and walks into older days. The v1 `/trades` offset cap is 10,000, so it cannot reach full history. |
| Fill role | same endpoint with `taker_only=true` | Each taker transaction carries exactly one wallet row (the aggregated taker fill). A maker transaction carries one row per resting order hit. No transaction mixes roles (0 in 3.48M). |
| Non-trade ledger | `/v2/activity?type=SPLIT,MERGE,REDEEM,CONVERSION,REWARD,MAKER_REBATE,TAKER_REBATE,YIELD,DEPOSIT,WITHDRAWAL,TIP` | `REBATE`, `FEE_REFUND`, `REFERRAL` and `TRANSFER` are rejected as unknown types. `TIP` is opt-in. |
| Polymarket's own ledger | `/v2/positions?status=CLOSED`, `OPEN&include_archived=true`, `REDEEMABLE_LOST` | `total_size` = lifetime acquired shares; `realized_pnl` is per token. |
| Aggregates | `/v2/user-pnl?interval=max&fidelity=1d`, `/v2/user-stats`, `/v2/user-volume?start=&end=`, `/v2/leaderboard?user=` | `user-pnl` gives cumulative fees charged, refunds, rebates and P&L on a daily grid. |
| Metadata | `gamma-api.polymarket.com/events?slug=` and `/markets?condition_ids=…&condition_ids=…&closed=true` | `condition_ids` must be repeated, not comma-joined. `closed=true` is needed for resolved markets. |
| Market tapes | `/v2/trades?condition=&taker_only=true` | Each fill once, on its taker side, with the taker wallet. |
| Game state | ESPN `site.api.espn.com/apis/site/v2/sports/{soccer/fifa.world, football/nfl}/{scoreboard,summary}`; NBA liveData (local archive) | ESPN soccer `wallclock` = kickoff wallclock + match clock. |

**Not reachable from this environment:**

- Public Polygon RPCs (`polygon-rpc.com`, publicnode, drpc, llamarpc, blastapi) fail with a TLS protocol alert from a filtering IP, and ankr requires a key.
- The Goldsky Polymarket subgraphs return `ENDPOINT_DEPRECATED` after the V2 migration.
- Goldsky Edge requires an API key.

So per-fill on-chain receipts (log index, fee field) were not used. All fills come from Polymarket's indexer.

## 4. Volume conventions (verified)

On the Ecuador-win market (`0x44e2…4f93`), with all 42,600 maker and taker rows:

| | Shares | USDC |
|---|---|---|
| Taker rows | 10,670,888 | 4.73M |
| Maker rows | 10,670,888 | 6.56M |
| Gamma `volume` | 10,670,888.38 | — |

So **Gamma's reported volume is the taker-side share count**, and the
creator's identity "maker + taker = 2 × volume" holds exactly in shares. It
does not hold in USDC, because a mint match pairs a YES buyer at p with a NO
buyer at 1 − p. On a 55-market sample across the three leagues, the median
|maker − taker| share gap is 0.0000% (max 2.06%) and the median |taker −
Gamma| gap is 0.0000% (max 2.01%) (`data/normalized/maker_taker_identity.json`).

## 5. Economic accounting

- **No sells.** All 6,060,177 wallet fills are BUYs (`side='SELL'` count = 0). Inventory leaves only through `MERGE` (17,952 merges, $266.35M, first on 2026-03-17) or `REDEEM` ($764.98M). There are no `SPLIT` or `CONVERSION` rows.
- **Gross P&L** = −buy cost + merge cash + redeem cash + mark of held tokens.
- **Fees.** The wallet's daily charged fees from `/v2/user-pnl` equal exactly 0.03 × Σ C·p·(1 − p) over its taker fills from 2026-05-01 to 2026-07-09, and 0.05 × Σ from 2026-07-10. Maker fills pay nothing. Between 2026-02-20 (first fee day) and 2026-04-30 the effective rate varied, and $2.22M of the $2.54M charged in that window was refunded. Fees are allocated to fills in proportion to C·p·(1 − p) at each day's net-of-refund rate, so the allocation sums to the wallet's net fee bill exactly. Maker rebates, taker rebates and rewards stay at the wallet level.
- **Per-market attribution** (exact identity for a resolved binary market with no sells): pair = Q(1 − c₀ − c₁), directional = D(payout − c), with Q = min(H₀, H₁) and D = |H₀ − H₁|. Because buying outcome 1 at q is economically selling outcome 0 at 1 − q, the pair term is the round-trip trading P&L, and the directional term is the net position carried to resolution.
- **FIFO pairing** (`complementary_arbitrage.py`) gives the timing view of the same flows: wait between legs, cost of each pair, and role of each leg.

## 6. Market state without an order book

Polymarket publishes no historical book. For each market the public taker tape
is mapped into outcome-0 space:

| Taker trade | Outcome-0 interpretation |
|---|---|
| BUY token 0 at p | buyer-initiated at p |
| SELL token 0 at p | seller-initiated at p |
| BUY token 1 at q | seller-initiated at 1 − q |
| SELL token 1 at q | buyer-initiated at 1 − q |

"Ask/bid" are the last buyer-/seller-initiated prints. "Mid" is their average
when both are at most 300 s old, otherwise the last trade. Every reference
derived from this (mid, VWAP, EWMA, order-flow imbalance) is labelled
trade-implied. Pre-trade state is taken strictly before the fill's block
second (`state_pre_ts < ts`, enforced by test).

## 7. Delayed replication

This follows the creator's rule: the next real taker BUY of the same token at
or after t + d, held to resolution, with no price impact. SwissTony's own taker
rows are excluded, because a copier cannot take the liquidity he took.

- **Fees:** nominal taker fees of 0 before 2026-02-20, 0.03 until 2026-07-09, and 0.05 after.
- **Delays:** 0, 2, 5, 10, 30, 60, 600 and 3,600 s. A 1 s delay is not separable from 2 s at block resolution.
- **Unfilled copies:** a copy with no qualifying trade is reported as UNFILLED, never priced.
- **Variant `outcome_ask`:** also accepts the economically identical route of a taker SELL of the complement token.

Position-copy uses $100 per new position, with 1,000 random wallets from the
same tapes as the baseline and a market-level bootstrap (2,000 resamples).
