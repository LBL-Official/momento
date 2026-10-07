# Live microstructure 2026-27

Research only. Submits nothing. `LIVE EXECUTION = FALSE`. This folder explains the 2026-27 Kalshi
microstructure archive from a researcher's point of view: what exists, what does not, how to reproduce the
numbers, and the limits of what they prove. Operations are in `docs/operations/KALSHI_ORDERBOOK_ARCHIVE.md`;
formats are in `research/kalshi_archive/schemas/`.

## What is captured

| Source | Tape stream | Content | Tier |
|---|---|---|---|
| Kalshi WebSocket (collector `momento-tape`) | `kalshi` | verbatim `orderbook_delta` (snapshot + delta), `trade`, `ticker`, `market_lifecycle_v2` frames with local wall and monotonic receive times, connection generation, and collector quality events | 0 |
| Kalshi public REST (agent) | `rest` | order-book snapshots, market status, event/series metadata, and a final sweep (trades, 1-minute candles) per game, each with `request_start` and `response_receive` timestamps | 0 |
| ESPN (agent) | `espn` | raw scoreboard polls (about 5 s while live), play-by-play (30 s), full summary snapshots | 1 |
| Backfill (one-off) | `backfill` | the same REST/ESPN products for games that finished before capture | 0 |

Tapes (`MKTAPE01`) are immutable, zstd-blocked, CRC-checked and hash-chained. Per-game Parquet tables, candles,
top-of-book, first-touch events and virtual-maker rows are **derived** and can always be regenerated from tapes.

## What is NOT captured (and cannot be)

* **No historical order book exists at Kalshi.** `/historical/*` serves markets, candles and trades only, and the
  order book of a settled market is empty. Every orderbook probe for the 9 games played so far returned 0 levels.
  A game that finished before live capture started is at best `CANDLES_AND_TRADES_ONLY`; nothing is interpolated.
* The 4 Oct 6 preseason games (and every earlier one) were played **before the WebSocket collector had a credential**, so
  none has WebSocket book depth. This is not recoverable.
* Queue position. Kalshi does not publish it. The virtual-maker study brackets fills with conservative / central /
  optimistic rules and never claims an exact queue position.
* Candle path is not a fill. A virtual maker intent is a record, not an order.

## Which games have which data

See `index/season_index.csv` in the archive root (`momento-data archive missing` lists every game that is not
`COMPLETE`). At the time of writing: 9 played games, all `CANDLES_AND_TRADES_ONLY` (trades, 1-minute candles,
settlement, ESPN play-by-play; BKN@CHA also has live ESPN state at 100 % coverage). **0 games have a full or partial
WebSocket book.** The 2025 preseason (43 games) is retained under `legacy/2025-26-preseason/` with
`ORDERBOOK_HISTORY_AVAILABLE = NO` for every game.

## Reproduce

```bash
# 2026 preseason FIRST80 record, rebuilt from the archive (compares itself to research/preseason_compare)
ROLLER/.venv/bin/python research/live_microstructure_2026_27/reproduce_preseason.py
# retain + index the 43 games of the 2025 preseason (idempotent, copies with sha256)
ROLLER/.venv/bin/python research/live_microstructure_2026_27/retain_preseason_2025.py
# 2025 vs 2026 preseason macro comparison through one shared code path
ROLLER/.venv/bin/python research/live_microstructure_2026_27/compare_2025_2026.py
# archive health, missing games, verification, storage
bin/momento-data archive status
bin/momento-data archive missing
bin/momento-data nba verify
bin/momento-data archive storage
```

Results land in `reports/`. The reproduction matches `research/preseason_compare` on all 8 games it covered
(every compared field identical: team, timestamp, period, clock, bid/ask, lane, result): 6 Q2/Q3 lane candidates and
**5-1** on those 8 games. It also includes a ninth game it had not seen (BKN@CHA, a Q3-lane win), so the archive total is
6-1 on 7 lane games.

## FIRST80 / FIRST81 / FIRST82 shadow and the virtual maker

Defined in `research/kalshi_archive/schemas/shadow_v1.md`. Summary: for each threshold T in 77..83 the first in-game
top-of-book observation on either contract is recorded under two definitions (`BID_GE_T`, matching the hold study, and
`MID_GE_T`, matching `live_v1.rs`), with ESPN period, clock and score as of the touch and a certainty flag for whether the
book was continuously trusted from pre-game. A virtual BUY YES limit at T is then tracked against later trades and book
reductions and classified `CERTAIN_FILL`, `HIGH_CONFIDENCE_FILL`, `POSSIBLY_FILLED`, `DEFINITELY_NOT_FILLED`,
`UNDETERMINED` or `WOULD_CROSS`. Reductions that merely reflect trades are never double-counted, and cancels alone
never fill. These tables exist only for games with a WebSocket book; none has been captured yet.

## What has been verified against the real Kalshi exchange

The collector has run against the Kalshi **demo** exchange (the same API as production, with a demo credential): signed
handshake, subscriptions, `add_markets` / `delete_markets`, in-place `get_snapshot`, heartbeats and a clean seal all
work. That run corrected two assumptions (one sid per channel per connection, so per-game subscriptions cannot exist; and
`ok` replies consume a sequence number) and exposed one bug (a `get_snapshot` reply is the snapshot itself, not an `ok`).
A real recording is kept as a golden fixture (`research/kalshi_archive/schemas/fixtures/demo_real/`). Delta, `trade` and
`ticker` payloads were not exercised because the demo markets were static; those remain unverified.

## Next study

`CAPITAL_ALLOCATION_INTERFACE.md` fixes the read-only data interface (`momento_archive.allocation_feed`) the future
2026-27 capital-allocation study will consume. It sizes nothing and changes no production sizing.

## Limitations

* 1-minute candles are a proxy (PROXY_NOT_EXACT). Eight to nine games say very little statistically.
* The live path has been exercised against a scripted mock exchange (including a real `SIGKILL` mid-stream, sequence gaps, a
  corrupt delta and abrupt drops) and against the demo exchange, but **not against a production game**. Delta,
  `trade` and `ticker` payload shapes, the real connection and market caps, and sustained operation are unverified until the
  first live capture.
* Isolation between markets is logical (separate generations and trust per market). All markets on a connection share one
  sid and one sequence, so a gap affects all of them until each is re-snapshotted (in place, usually without a reconnect).
* The collector runs on a MacBook Air. A closed lid on battery sleeps the machine whatever `caffeinate` does; each such
  interval is recorded as a gap, never repaired.
