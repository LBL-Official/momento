# Archive tables v1 (`tables-v1.1.0`)

Status: **v1, written by `momento_archive/{replay,compact,derive}.py`**. The declarations in
`python/momento_archive/tables.py` are the source of truth; this file is generated from them and annotated.
Replay semantics are in `replay_v1.md`, tape layout in `tape_v1.md`.

Files: `<archive_root>/games/<sport>/<schedule_date>/<game_key>/kalshi/<table>.parquet` (Tier 1, written by
compaction, only non-empty tables) and `.../derived/v1/<table>.parquet` (Tier 2, regenerable).
`kalshi/_compact.json` records per-table row count, `content_hash`, file `sha256` and byte size.

## Conventions

* **Integers only.** Prices are `*_e4` (USD x 10 000: `0.5100` -> `5100`, one cent = 100). Quantities are
  `*_h` (hundredths of a contract: `"12.50"` -> `1250`). Timestamps are integer nanoseconds (`wall_ns` =
  `CLOCK_REALTIME` of the collector, `mono_ns` = monotonic since the incarnation started) or milliseconds
  (`src_ts_ms`, the exchange timestamp when the frame carries one). Raw source strings are kept next to the
  parsed integers (`price_raw`, `qty_raw`, `delta_raw`, `raw_msg_json`); nothing is rounded.
* **Provenance** columns on rows derived from one tape record: `rec_idx` (global tape record index),
  `conn_gen` (WebSocket connection generation), `wall_ns`, `mono_ns` (never compared across incarnations),
  `incarnation` (hex of the segment header `incarnation_id`), `seg_seq` (segment sequence number).
* **Sentinels:** `deltas.sid` / `deltas.seq` are `-1` when the frame lacked an integer sid/seq.
* **Tie-break columns** added to the brief: `item_idx` (position inside one tape record: a REST response can
  yield many trades/status rows, one record can yield several quality rows), so every sort key is unique.
* **Sorting.** Every table is stored sorted by its declared key (a stable row-order tie break is applied
  before writing). `content_hash` is defined over rows in this order.

## Canonical `content_hash`

`content_hash(table)` = SHA-256 over a row-major serialization, rows in the table's sort order, columns in
the declared order above. Each value is:

* a 1-byte null flag (`0x00` present, `0x01` NULL), applied to **every** column (also non-nullable ones); then,
  only when present:
* integers: fixed-width little-endian two's complement (`int32` = 4 bytes, `int64` = 8 bytes);
* bool: one byte, `0x01` / `0x00`;
* string: `u32` little-endian UTF-8 byte length, then the UTF-8 bytes.

File layout, compression, row groups, pyarrow version and `created_by` do not enter the hash, so a pyarrow
upgrade never changes it. An empty table hashes to `SHA-256("")`. Reference implementation:
`parquet_io.content_hash`; the tests pin the bytes by hand (`test_parquet_io.py`).

`REPLAY_HASH` = SHA-256 over `REPLAY_ALGO_VERSION` (ASCII) followed by the three raw 32-byte digests
`content_hash(topbook)`, `content_hash(book_generations)`, `content_hash(quality_events)` (in that order) of
the game's tables as written.

## Parquet writer (pinned)

`pyarrow.parquet.ParquetWriter`, zstd level 3, row group size 131 072, dictionary encoding on, statistics on,
format version 2.6, data page v2, the exact Arrow schema above (nullability included), no pandas metadata,
written to `<file>.tmp.<pid>`, `fsync`ed, atomically renamed, directory `fsync`ed. Two writes of the same rows
with the same pyarrow version are byte-identical (`archive_checksum` records the pyarrow version); across
versions only `content_hash` is guaranteed.

## Tables


### `snapshots`

One row per price level of every applied `orderbook_snapshot`. `reason` is the generation start reason (`SUBSCRIBE` / `RESYNC`; `REST` is reserved and never emitted in v1). `src_ts_ms` is `sending_ts_ms` (frame level, else message level, else `msg.ts_ms`). A snapshot with both sides empty has no rows here; its generation is in `book_generations`. Levels with quantity 0 are not stored.

Sort key: `(rec_idx, ticker, side, price_e4)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `ticker` | string | no |
| 3 | `gen` | int32 | no |
| 4 | `conn_gen` | int32 | no |
| 5 | `sid` | int64 | no |
| 6 | `seq` | int64 | no |
| 7 | `wall_ns` | int64 | no |
| 8 | `mono_ns` | int64 | no |
| 9 | `incarnation` | string | no |
| 10 | `seg_seq` | int32 | no |
| 11 | `src_ts_ms` | int64 | yes |
| 12 | `side` | string | no |
| 13 | `price_e4` | int32 | no |
| 14 | `qty_h` | int64 | no |
| 15 | `price_raw` | string | no |
| 16 | `qty_raw` | string | no |
| 17 | `reason` | string | no |

### `deltas`

One row per `orderbook_delta` frame for a materialized ticker, applied or not. `applied=false` rows carry `reject_reason` in `DELTA_BEFORE_SNAPSHOT | NEGATIVE_QTY | DUPLICATE | REORDER | MALFORMED | QUARANTINED`. `gen` is the market's latest generation counter at that frame (0 before the first snapshot). `trust` is the market state after the frame (`TRUSTED` / `UNCERTAIN`). `price_e4`/`delta_h` are NULL when not parsed.

Sort key: `(rec_idx)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `ticker` | string | no |
| 3 | `gen` | int32 | no |
| 4 | `conn_gen` | int32 | no |
| 5 | `sid` | int64 | no |
| 6 | `seq` | int64 | no |
| 7 | `wall_ns` | int64 | no |
| 8 | `mono_ns` | int64 | no |
| 9 | `incarnation` | string | no |
| 10 | `seg_seq` | int32 | no |
| 11 | `src_ts_ms` | int64 | yes |
| 12 | `side` | string | yes |
| 13 | `price_e4` | int32 | yes |
| 14 | `delta_h` | int64 | yes |
| 15 | `price_raw` | string | yes |
| 16 | `delta_raw` | string | yes |
| 17 | `applied` | bool | no |
| 18 | `reject_reason` | string | yes |
| 19 | `trust` | string | no |

### `trades`

`source` is `ws` or `rest`. WS rows come from `trade` frames, REST rows from `/markets/trades` responses (deduplicated by `trade_id`; `item_idx` is the position in the response, `sid`/`seq` are NULL). `taker_side` and `side_raw` are the raw `taker_side` / `side` strings. Price fields come from `yes_price_dollars` / `no_price_dollars` strings, else `yes_price` / `no_price` integer cents x 100; `count_h` from `count_fp`, else `count` x 100; `src_ts_ms` from `ts_ms`, else `ts` x 1000, else REST `created_time`. A field that cannot be parsed exactly is NULL (and a `MALFORMED_FRAME` quality row exists); the row is never dropped. `raw_msg_json` is the canonical JSON (sorted keys, no whitespace, JSON numbers kept as written) of the whole message.

Sort key: `(wall_ns, rec_idx, item_idx)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `item_idx` | int32 | no |
| 3 | `source` | string | no |
| 4 | `ticker` | string | no |
| 5 | `conn_gen` | int32 | no |
| 6 | `sid` | int64 | yes |
| 7 | `seq` | int64 | yes |
| 8 | `wall_ns` | int64 | no |
| 9 | `mono_ns` | int64 | no |
| 10 | `incarnation` | string | no |
| 11 | `seg_seq` | int32 | no |
| 12 | `src_ts_ms` | int64 | yes |
| 13 | `trade_id` | string | yes |
| 14 | `yes_price_e4` | int32 | yes |
| 15 | `no_price_e4` | int32 | yes |
| 16 | `count_h` | int64 | yes |
| 17 | `taker_side` | string | yes |
| 18 | `side_raw` | string | yes |
| 19 | `is_block_trade` | bool | yes |
| 20 | `raw_msg_json` | string | no |

### `ticker_updates`

`ticker` channel frames. Money fields from `*_dollars` strings else integer cents; volumes from `*_fp` else integer x 100. `raw_msg_json` as for trades.

Sort key: `(rec_idx)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `ticker` | string | no |
| 3 | `conn_gen` | int32 | no |
| 4 | `sid` | int64 | yes |
| 5 | `wall_ns` | int64 | no |
| 6 | `mono_ns` | int64 | no |
| 7 | `incarnation` | string | no |
| 8 | `seg_seq` | int32 | no |
| 9 | `src_ts_ms` | int64 | yes |
| 10 | `price_e4` | int32 | yes |
| 11 | `yes_bid_e4` | int32 | yes |
| 12 | `yes_ask_e4` | int32 | yes |
| 13 | `volume_h` | int64 | yes |
| 14 | `open_interest_h` | int64 | yes |
| 15 | `raw_msg_json` | string | no |

### `status`

Market status evidence. `source` is `ws_lifecycle` (`market_lifecycle_v2`: `event_type`, optional `status`/`result`) or `rest_market` (`/markets` responses: `event_type='rest_poll'`, `status`, `result`; an empty result is stored as the empty string).

Sort key: `(rec_idx, item_idx)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `item_idx` | int32 | no |
| 3 | `ticker` | string | yes |
| 4 | `source` | string | no |
| 5 | `conn_gen` | int32 | no |
| 6 | `wall_ns` | int64 | no |
| 7 | `mono_ns` | int64 | no |
| 8 | `incarnation` | string | no |
| 9 | `seg_seq` | int32 | no |
| 10 | `event_type` | string | no |
| 11 | `status` | string | yes |
| 12 | `result` | string | yes |
| 13 | `raw_msg_json` | string | no |

### `quality_events`

Data-quality rows. `source='collector'`: QUALITY tape records carried through (`detail_json` = the original payload without `ev`). `source='replay'`: findings of the replay: `SEQ_GAP SEQ_REORDER DUPLICATE_FRAME DELTA_BEFORE_SNAPSHOT NEGATIVE_QTY MALFORMED_FRAME SNAPSHOT_MISMATCH REST_RECONCILE_MISMATCH CLOCK_STEP CONN_GEN_CHANGE INCARNATION_CHANGE WS_CONNECT WS_DISCONNECT WS_SID_INFERRED WS_ERROR WS_CTL_ERROR WS_UNSUBSCRIBED COLLECTOR_START WRITER_RECOVERED REC_IDX_HOLE REC_IDX_ORDER SEGMENT_CORRUPT TORN_TAIL_UNRECOVERED`. `SEQ_GAP` detail is `{sid, seq, expected, missing, frame_type}` plus, when a backpressure drop explains it, `explained_by`, `drop_rec_idx`, `dropped`. Collector rows keep whatever name and fields the collector wrote (any name is carried); a collector payload that is not a JSON object with an `ev` becomes `UNPARSEABLE_QUALITY`. `CHECKPOINT` records produce no rows. `ticker` is NULL for connection-level rows. `detail_json` is canonical JSON. Per-game files keep a row when it names a game ticker, lies between the game's first and last mentioned `rec_idx`, sits at the `end_rec_idx` of one of the game's fault-ended generations, or is `SEGMENT_CORRUPT` / `TORN_TAIL_UNRECOVERED`.

Sort key: `(rec_idx, item_idx)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `item_idx` | int32 | no |
| 3 | `wall_ns` | int64 | no |
| 4 | `mono_ns` | int64 | no |
| 5 | `conn_gen` | int32 | no |
| 6 | `incarnation` | string | no |
| 7 | `seg_seq` | int32 | no |
| 8 | `ticker` | string | yes |
| 9 | `source` | string | no |
| 10 | `ev` | string | no |
| 11 | `detail_json` | string | no |

### `book_generations`

One row per generation (a snapshot plus the deltas applied on it for one market). `start_*` is the snapshot record; `end_*` is the record that ended it (a fault, a disconnect, the next snapshot, or the last record read for `END_OF_DATA`). `completeness` is `EXACT_COMPLETE | REPAIRED_RESYNC | GAP_CONTAINING` (rules in `replay_v1.md` Clarifications). `verified_rec_idx` / `verified_wall_ns` (added to the brief) are the last in-sequence frame on the generation's sid while it was active: the book is proven exact up to there, which is the coverage evidence consumers must use (not `end_wall_ns`, which for a disconnect may be much later than the last frame). `end_explained_by` is `DROPPED_BACKPRESSURE` when the gap that ended the generation lies within 64 records of a collector drop record (the generation stays `GAP_CONTAINING`; an explanation is not a repair), else NULL. `n_deltas_rejected` counts rejected deltas attributed to this generation number, including `QUARANTINED` ones that arrive after it ended and before the next snapshot.

Sort key: `(ticker, gen)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `ticker` | string | no |
| 2 | `gen` | int32 | no |
| 3 | `start_rec_idx` | int64 | no |
| 4 | `end_rec_idx` | int64 | no |
| 5 | `start_reason` | string | no |
| 6 | `end_reason` | string | no |
| 7 | `completeness` | string | no |
| 8 | `n_deltas_applied` | int64 | no |
| 9 | `n_deltas_rejected` | int64 | no |
| 10 | `start_wall_ns` | int64 | no |
| 11 | `end_wall_ns` | int64 | no |
| 12 | `conn_gen` | int32 | no |
| 13 | `sid` | int64 | no |
| 14 | `verified_rec_idx` | int64 | no |
| 15 | `verified_wall_ns` | int64 | no |
| 16 | `end_explained_by` | string | yes |

### `topbook`

Top of book after each change. `best_ask_e4 = 10000 - best NO bid`, `ask_qty_h` = quantity at that NO level, `mid2_e4 = best_bid + best_ask` (twice the mid, no rounding), `spread_e4 = best_ask - best_bid`; NULL for an empty side. `depth_*_3/5_qty_h` = total quantity in the top 3 / 5 price levels of that side (the ask side counts NO levels), 0 for an empty side; depth at 1 level is `bid_qty_h` / `ask_qty_h`. A row is written when the tuple (best bid/qty, best ask/qty, the four depth columns, `trust`, `gen`) changes and at every generation boundary: this is a superset of the rows `replay_v1.md` asks for, so the depth columns are never stale. A fault writes one row with `trust='UNCERTAIN'` and the last known values (state unknown from there). `END_OF_DATA` writes no row.

Sort key: `(rec_idx, ticker, gen)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `ticker` | string | no |
| 3 | `gen` | int32 | no |
| 4 | `conn_gen` | int32 | no |
| 5 | `wall_ns` | int64 | no |
| 6 | `mono_ns` | int64 | no |
| 7 | `incarnation` | string | no |
| 8 | `seg_seq` | int32 | no |
| 9 | `best_bid_e4` | int32 | yes |
| 10 | `bid_qty_h` | int64 | yes |
| 11 | `best_ask_e4` | int32 | yes |
| 12 | `ask_qty_h` | int64 | yes |
| 13 | `mid2_e4` | int32 | yes |
| 14 | `spread_e4` | int32 | yes |
| 15 | `trust` | string | no |
| 16 | `depth_bid_3_qty_h` | int64 | no |
| 17 | `depth_bid_5_qty_h` | int64 | no |
| 18 | `depth_ask_3_qty_h` | int64 | no |
| 19 | `depth_ask_5_qty_h` | int64 | no |

### `rest_books`

One row per REST `/markets/<ticker>/orderbook` response for a materialized ticker. `parse_ok=false` rows (HTTP error or unknown body shape) carry only the status and the body hash. `matches_replay` compares best bid/ask and their quantities with the replayed book at that record position; NULL when the replayed market had no trusted generation. Mismatches are also written as `REST_RECONCILE_MISMATCH` quality rows saying whether the replayed book changed while the request was in flight (then it is not a defect).

Sort key: `(rec_idx, ticker)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `rec_idx` | int64 | no |
| 2 | `ticker` | string | no |
| 3 | `req_start_wall_ns` | int64 | yes |
| 4 | `resp_recv_wall_ns` | int64 | no |
| 5 | `http_status` | int32 | no |
| 6 | `parse_ok` | bool | no |
| 7 | `best_bid_e4` | int32 | yes |
| 8 | `bid_qty_h` | int64 | yes |
| 9 | `best_ask_e4` | int32 | yes |
| 10 | `ask_qty_h` | int64 | yes |
| 11 | `levels_yes` | int32 | yes |
| 12 | `levels_no` | int32 | yes |
| 13 | `body_sha256` | string | no |
| 14 | `matches_replay` | bool | yes |

### `candles_1m`

Derived, see `derive.py`. `period_end_ts` is the minute end in epoch seconds. Bid/ask OHLC use only TRUSTED book states; `price_*` is the yes-price OHLC of trades; `volume_h` sums trade `count_h`; `n_events` / `n_untrusted_events` count topbook rows in the minute.

Sort key: `(ticker, period_end_ts)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `ticker` | string | no |
| 2 | `period_end_ts` | int64 | no |
| 3 | `yes_bid_open_e4` | int32 | yes |
| 4 | `yes_bid_high_e4` | int32 | yes |
| 5 | `yes_bid_low_e4` | int32 | yes |
| 6 | `yes_bid_close_e4` | int32 | yes |
| 7 | `yes_ask_open_e4` | int32 | yes |
| 8 | `yes_ask_high_e4` | int32 | yes |
| 9 | `yes_ask_low_e4` | int32 | yes |
| 10 | `yes_ask_close_e4` | int32 | yes |
| 11 | `price_open_e4` | int32 | yes |
| 12 | `price_high_e4` | int32 | yes |
| 13 | `price_low_e4` | int32 | yes |
| 14 | `price_close_e4` | int32 | yes |
| 15 | `volume_h` | int64 | no |
| 16 | `n_trades` | int32 | no |
| 17 | `n_events` | int32 | no |
| 18 | `n_untrusted_events` | int32 | no |

### `candle_diff`

Derived: one row per (ticker, minute, field) that differs between archive and venue candles. `kind` is `DIFF`, `ARCHIVE_ONLY`, `VENUE_ONLY`, or for whole minutes (`field='*'`) `ARCHIVE_ONLY_MINUTE` / `VENUE_ONLY_MINUTE`.

Sort key: `(ticker, period_end_ts, field)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `ticker` | string | no |
| 2 | `period_end_ts` | int64 | no |
| 3 | `field` | string | no |
| 4 | `kind` | string | no |
| 5 | `archive_value` | int64 | yes |
| 6 | `venue_value` | int64 | yes |
| 7 | `delta` | int64 | yes |
