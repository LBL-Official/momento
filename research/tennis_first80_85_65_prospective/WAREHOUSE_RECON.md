# Warehouse reconnaissance - what tennis data already exists (requirement 17)

Measured 2026-10-06 from the repository and its data directories. Facts, not a plan. Nothing was downloaded to produce this.

## Verdict

The Momento warehouse **cannot answer the study's questions**: it holds ATP / WTA *tour* match-winner **one-minute candles and last-trade series** only. There is no L2 order book, no quote / ticker events, no sub-minute trade tape with taker side, and no Challenger or ITF series at all. The study's central object (was an 80c bid filled before the market escaped?) is not recoverable from one-minute candles - that is precisely the false-win mechanism it must prevent. Missing data therefore triggered **ingestion** (this study's collector), not silent sample loss.

## What exists

| item | location | content | coverage | resolution | complete enough? |
|---|---|---|---|---|---|
| canonical games | `ROLLER/data/tennis/2025_2026/canonical/games.csv` | **9,098** match events (ATP 4,628 / WTA 4,470), `event_ticker`, p1/p2 names, tour; tournament / round / surface / best-of mostly empty (only MCP-matched rows ~688) | 2025-06-18 -> **2026-09-12** | match | no (stale since 2026-09-12; metadata sparse) |
| markets | `.../canonical/kalshi_markets.csv` | **18,196** tickers, `result`, settlement, close / expiration | same | market | metadata only |
| 1-minute candles | `.../canonical/kalshi_candles/` (+ `Backtesting Suite/Data/TENNIS/2025-2026/warehouse/`) | **13,806,248** rows, 18,182 tickers; yes bid/ask OHLC + last-trade OHLC + volume | same | **1 minute** | no (no sequence inside the minute) |
| last-trade series | `.../canonical/kalshi_last_trade/` | **4,108,644** rows | same | per print price series, **no taker side, no book** | no |
| play-by-play | `.../canonical/pbp/` | 123,804 point rows, 689 matches (MCP, CC BY-NC-SA research only) | partial | **sequence-only, no timestamps** (`pit_joinable = false`) | no |
| order book / L2 | - | **ABSENT** (`SOURCE_UNAVAILABLE`) | - | - | no |
| Challenger / ITF / other series | - | **ABSENT**: only `KXATPMATCH` / `KXWTAMATCH` | - | - | no |
| downloader | `apps/tennis-data` (`momento-tennis-data`) | historical REST candles + trades; **paused 2026-09-11** (`logs/tennis/PAUSED.json`) | - | - | n/a |
| warehouse desk | `ROLLER/roller/tennis/`, `ROLLER/docs/tennis/` | identity, crosswalk, PBP snap / state, observability; Confirm & Run stays CSV | - | - | not for this question |

Known holes: 14 ATP/WTA markets without a candle file; 2026-09-13 -> today not ingested; Challenger / ITF never ingested; historical L2 is `SOURCE_UNAVAILABLE` and can never be backfilled (Kalshi does not retain it), which is why the prospective order-book history is valuable and is stored raw and uncompressed-lossless.

## Existing infrastructure reused (read-only)

* `research/kalshi_archive/` - the Rust `momento-tape` collector (WebSocket frames verbatim, hash-chained append-only tapes, sequence-gap detection, resnapshot, reconnect, heartbeat) and the deterministic Python replay (vendored at `replay-v1.2.0` since amendment 2; `ok` replies are sequenced: snapshots, deltas, trades, top-of-book, generations, quality events). It is NBA/NCAAB-specific only in its Python agent; the collector and the replay are sport-agnostic (registry v1). **Not modified.** A pinned copy of the Python modules is vendored (`src/vendor/`, `VENDOR_SOURCE.sha256`); the collector source hash is `COLLECTOR_SOURCE.sha256`.
* Kalshi fee implementation: `strategies/nba/src/fees.rs` + `research/vital/bots/nba-001/FEES.md` (verified); reference values are pinned in `tests/test_units.py`.
* Sibling convention study: `research/basketball_first80_85_65_engine/` (conventions only).

## Existing tennis FIRST80 definition?

None. `grep` over the repository finds tennis only in the warehouse desk (state model, crosswalk, PBP) where FIRST80 is explicitly *not* a tennis default (`TENNIS_PLAN.md`). The canonical definition for this study is therefore written fresh (PREREGISTRATION section 7) following the repository's basketball convention; there is no tennis discrepancy to reconcile. The earlier 11-0 observation used an undocumented definition and is excluded.

## Historical backfill vs prospective capture

Never mixed. Any backfilled completed market (REST candles / trades) is stored under `backfill/` with provenance `HISTORICAL_BACKFILL`, is candle-only (no L2 exists to fetch), and is never part of the prospective sample or any inference number (`tools/backfill.py`, optional).

## What the live public API provides (and the study records)

`/events` (nested markets: tickers, player names, `product_metadata.competition`, `rules_primary` with round), `/series/{ticker}` (`fee_type`, `fee_multiplier`), `/milestones?related_event_ticker=` (tour, tournament, round, best-of, gender, status), `/live_data/batch` (status, scores, server, winner), WebSocket market data. `occurrence_datetime` is recorded but **not** a start time.
