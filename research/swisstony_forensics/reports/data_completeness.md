# Data completeness

All counts below come from `data/normalized/*.json`. They are reproducible
with `src/volume_validation.py` and `src/pnl_engine.py`.

## Wallet fills

| Check | Result |
|---|---|
| Rows downloaded (`taker_only=false`, 444 UTC days 2025-07-29 → 2026-10-15) | **6,060,177** |
| Taker-pass rows (`taker_only=true`) | 3,482,046 (57.5% of rows). Every taker row is also in the full pass |
| Transactions mixing maker and taker roles | **0** |
| Taker transactions with >1 wallet row | **0** |
| SELL rows | **0** (the wallet only ever bought) |
| Identical (tx, token, side, size, price) keys | 560 keys / 1,139 rows. Kept: separate maker orders with equal size and price filled in one transaction |
| Fills below 0.01 shares | Not served by the API (`filter_amount` floor). Economically negligible |
| First / last fill (UTC) | 2025-08-09 / 2026-08-26 09:17:49 |

**Daily counts vs `/v2/user-volume` trade_count.**

- 359 of 444 days match exactly.
- 36 days are short by 44 rows in total (all fills below the 0.01-share floor or rounding).
- 49 days have more rows than the aggregate: +22,108 rows in total, +0.37% of rows and +0.19% of USDC. They are concentrated on 2025-11-26 → 12-01 and 2026-05-26/27.

The tokens traded on those days match Polymarket's own per-token position
ledger exactly: 3,937 of 3,937 tokens for Nov 26 – Dec 1. So **the
`user-volume` aggregate is missing those fills; our download is not
over-counting.**

## Per-token reconciliation with Polymarket's position ledger

343,559 tokens traded. 311,777 (**90.75%**) match Polymarket's `total_size`
(lifetime acquired shares) to within 0.01 share. 2,669 tokens are absent from
`/v2/positions`. The mismatches are confined to two windows:

| First-trade month | Tokens | Mismatched | Our shares − Polymarket shares | Likely cause |
|---|---|---|---|---|
| 2025-08 → 2025-12 | 34,122 | 0 | ≈ 0 | — |
| 2026-01 → 2026-04 | 128,017 | 28,058 | −833k | Fee era with refunds (2026-02-20 → 04-30). Polymarket's ledger counts more acquired shares than the fill feed. Consistent with fees or refunds settled in shares |
| 2026-05 → 2026-07 | 110,467 | 6 | +525 | — |
| 2026-08 | 68,284 | 1,049 | +2.02M | Polymarket's ledger is short on the final trading weeks (V2 migration period). Our fills match `user-volume` for August |

## Wallet P&L reconciliation

| Item | Reconstructed | Polymarket | Difference |
|---|---|---|---|
| Gross trading P&L (before fees) | $23,871,440 | `trade_pnl` $23,525,942 | +$345,499 (+1.47%) |
| Fees charged | $7,272,318 (allocated to fills exactly) | $7,272,318 | 0 |
| Fees refunded | $2,220,210 | $2,220,210 | 0 |
| Maker rebate + taker rebate + rewards | $2,594,437 (activity rows) | wallet income $2,559,140 | +$35,297 |
| **Economic P&L** | **$21,413,769** | **$21,032,974** | **+$380,796 (+1.81%)** |
| Realized P&L (leaderboard) | sum of position `realized_pnl` $18,426,520 | $18,418,889 | +$7,631 |

**The unexplained residual is +$0.35M gross (1.5%).** The candidate sources are the two share-count windows above. On-chain receipts would settle it, but public Polygon RPCs are blocked from this environment.

**Cash identity.** Withdrawals − deposits = $19.33M, which is $1.70M below
economic P&L. The gap is the ending pUSD balance plus any collateral moved by
routes the API does not label as deposit or withdrawal; neither is observable
here.

**Resolution payouts.** For the target leagues, gross P&L from Gamma
resolutions equals observed merge + redeem cash to the dollar for the World
Cup ($12,170,443 vs $12,170,489) and NFL. NBA differs by $30k, from markets
redeemed under a split resolution or still unredeemed.

## Market tapes (public, all wallets)

The taker-side tapes cover all 15,416 target-league markets SwissTony traded:
**23,763,076 taker trades**, with zero download errors. The volume validation
against Gamma (`data/normalized/market_volume_validation.parquet`) is
summarized in the table below. Markets more than 3% short of reported volume
are flagged, the creator's exclusion rule, but not dropped.

| League | Markets | Status OK | Short >3% | Excess >3% | Gamma volume = 0 | Reported shares (checkable) | Reconstructed shares | Shortfall |
|---|---|---|---|---|---|---|---|---|
| World Cup | 4,827 | 4,827 | 0 | 0 | 0 | 4,958,079,692 | 4,958,073,621 | 0.0001% |
| NFL | 314 | 314 | 0 | 0 | 0 | 863,290,835 | 863,289,834 | 0.0001% |
| NBA | 10,275 | 8,960 | 74 | 11 | 1,230 | 4,170,084,438 | 4,154,321,602 | 0.38% |

The 1,230 NBA markets with Gamma `volume = 0` (mostly March 2026 games) have
696M taker shares on the public tape. **Gamma's volume field is missing for
them; the tape is not.** They are kept and labelled `NO_REPORTED_VOLUME`. The
85 flagged NBA markets hold 0.97% of NBA reported volume and are reported
separately, not excluded. Under the creator's rule (exclude markets more than
3% short), **0.9% of NBA volume and 0% of World Cup and NFL volume would be
excluded**, against ~1.5% in the creator's whole-platform sample.

**Maker/taker identity**, on 60 markets downloaded with `taker_only=false`:
maker shares equal taker shares (median gap 0.0000%, max 2.06%), and taker
shares equal Gamma volume (median gap 0.0000%, max 2.01%). In USDC, maker
volume is 0.95× taker volume, because a mint match prices YES at p and NO at
1 − p. **The identity holds in shares, not dollars.**

## Not observable from public data

These are never inferred or fabricated:

- **Order book:** historical depth, best bid/ask and microprice. The 1-min price history expires after about 7 days, and the World Cup ended 3 months ago.
- **Order lifecycle:** placement time, cancels, quote updates and WebSocket usage. Fills carry block timestamps (1 s resolution, about 2 s blocks).
- **Per-fill on-chain fee fields and log index:** RPC blocked. Fees are allocated from Polymarket's daily fee series instead.
- **Historical sportsbook or exchange odds** (Pinnacle, Betfair, OpticOdds). Not available without paid access. Kalshi tick data is the only synchronized external venue tested.
