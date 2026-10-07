# Replay semantics v1 (canonical implementation: `momento_archive/replay.py`)

Python replay is the single canonical interpretation of a tape. The Rust collector keeps a
minimal integer book only to detect corruption live and to decide when to request a
snapshot; it never produces archive data.

## Units

* `price_e4`: integer, USD x 10 000 (`"0.6000"` -> 6000). A price string with more than 4
  decimals, or a quantity with more than 2, is a parse failure (never rounded).
* `qty_h`: integer hundredths of a contract (`"1.00"` -> 100, `"0.55"` -> 55).
* Raw strings are kept next to the integers in every table.
* Hashes are computed over integers and fixed-width fields only.

## Frames consumed (verbatim `WS_FRAME` payloads)

| `type` | fields used |
|--------|-------------|
| `orderbook_snapshot` | `sid`, `seq`, `msg.market_ticker`, `msg.market_id`, `msg.yes_dollars_fp`, `msg.no_dollars_fp` (arrays of `[price, count]` strings; either may be absent = empty), `sending_ts_ms` |
| `orderbook_delta` | `sid`, `seq`, `msg.market_ticker`, `msg.price_dollars`, `msg.delta_fp`, `msg.side` (`yes`/`no`), `msg.ts_ms` |
| `trade` | `sid`, `seq`(if present), `msg.*` (stored raw; see tables) |
| `ticker` | `sid`, `seq`(if present), `msg.*` |
| `market_lifecycle_v2` | `msg.*` (status changes, close/settle) |
| `subscribed`/`ok`/`error`/`unsubscribed` | maps command ids to sids; `error` is a quality event |

Unknown `type`s are kept in `raw_frames_unclassified` counts and never dropped from the
tape.

## Per-(conn_gen, sid) sequence rules

`seq` is per subscription id. For each `(conn_gen, sid)`:

1. The first sequenced frame sets the baseline.
2. `seq == last + 1` -> in order.
3. `seq == last` -> **DUPLICATE**: the frame is not applied; counted.
4. `seq < last` -> **REORDER**: not applied; counted; the sid is marked uncertain.
5. `seq > last + 1` -> **GAP**: every market seen on that sid becomes `UNCERTAIN` until
   its next `orderbook_snapshot`.

A `conn_gen` change (disconnect/reconnect) ends the current generation of **every**
market that was on the old connection with reason `DISCONNECT`.

## Book generations

A **generation** is a maximal run of deltas applied on top of one snapshot for one market.

* A snapshot for a market starts a new generation `gen = previous + 1` (first = 1).
* Generation start reason: `SUBSCRIBE` (first snapshot of a connection), `RESYNC` (a
  snapshot that follows a fault: GAP/CORRUPTION/REORDER/DISCONNECT in this market's
  prior generation, or a requested `get_snapshot`), `REST` (a snapshot reconstructed from a
  REST orderbook response, only used when no WS snapshot exists).
* End reason: `NEW_SNAPSHOT`, `DISCONNECT`, `GAP`, `REORDER`, `CORRUPTION`, `END_OF_DATA`.
* Trust inside a generation: `TRUSTED` until a GAP/REORDER/CORRUPTION, then `UNCERTAIN`.
* Completeness class per generation:
  * `EXACT_COMPLETE`: began with a snapshot and stayed `TRUSTED` until a clean end.
  * `GAP_CONTAINING`: became `UNCERTAIN` before it ended.
  * `REPAIRED_RESYNC`: began with a `RESYNC` snapshot and stayed `TRUSTED`.

Deltas before the first snapshot of a market on a connection are **not applied**
(`reject_reason = DELTA_BEFORE_SNAPSHOT`) and mark the market `UNCERTAIN`.
A delta that would drive a level negative is **not applied**
(`reject_reason = NEGATIVE_QTY`) and ends the generation with `CORRUPTION`.
A level reaching exactly 0 is removed.

## Top of book

* `best_bid` = highest YES bid price with qty > 0, `bid_qty` its quantity.
* `best_ask` = `10000 - (highest NO bid price)`, `ask_qty` = quantity at that NO bid level.
* Empty side -> `NULL` for that side's price and qty.
* `mid2_e4 = best_bid + best_ask` (twice the mid, no rounding), `spread_e4 = best_ask - best_bid`.
* A row is emitted when the tuple `(best_bid, bid_qty, best_ask, ask_qty, trust, gen)`
  changes, and at every generation boundary. Depth at 1/3/5 levels is carried in
  `depth_bid_1/3/5_qty_h` and `depth_ask_1/3/5_qty_h`.

## Ordering

Records are processed in `rec_idx` order within a stream. Cross-source ordering
(ESPN, REST) uses `wall_ns` with the tie-break `(wall_ns, stream, rec_idx)`.
`mono_ns` is only ever compared inside one incarnation. Clock steps (wall moves
backward, or wall minus mono jumps) are recorded as `CLOCK_STEP` quality rows.

## Hashes

* `content_hash(table)` = SHA-256 over a canonical serialization of the table rows in the
  table's sort order: for each row, each column's value as fixed-width little-endian
  integer (or `u32 length` + UTF-8 bytes for strings, one byte flag for NULL), columns in
  the declared schema order. File metadata, pyarrow version and `created_by` are excluded.
* `REPLAY_HASH` = SHA-256 over, in order: `REPLAY_ALGO_VERSION` (ASCII), then
  `content_hash(topbook)`, `content_hash(book_generations)`, `content_hash(quality_events)`
  of that game's replay.
* `REPLAY_ALGO_VERSION` is bumped whenever any rule above changes.

## Clarifications (implementation `replay-v1.2.0`)

Where the sections above are ambiguous the implementation takes the most conservative reading and pins it
with a test in `python/tests/test_replay.py`. `REPLAY_ALGO_VERSION` must be bumped if any item changes
(`1.1.0`: strict decimals, gated sequencing, drop explanation, `book_generations.end_explained_by`, collector
control/quality vocabulary).

1. **Number parsing is strict**, as in the collector: more than 4 price decimals or more than 2 quantity
   decimals is refused (MALFORMED) **even when the extra digits are zeros** (`"0.600000"`, `"1.000"`); fewer
   decimals are accepted (`"0.5"` -> 5000). No float math, no rounding. A price must lie in 1..9999 e4 (Rust
   accepts 0..=10 000; a resting level at $0.00 or $1.00 is not a legal book and is malformed). JSON numbers
   are decoded as `Decimal`, so no float is ever created and quality payloads keep numbers as written.
2. **Which frames are sequenced.** Sequence numbers are per `(conn_gen, sid)`. Only `orderbook_snapshot` and
   `orderbook_delta` frames create and advance a sid's sequence, and any other typed frame (`trade`, `ticker`,
   `market_lifecycle_v2`) that carries `sid` + `seq` is sequenced **only if that sid is already an orderbook
   sid** of the connection. Frames on their own channel sids are never judged. **An `ok` reply to
   `update_subscription` (add/delete markets, get_snapshot) carries `sid` + `seq` and CONSUMES a sequence
   number on that subscription** (verified against the Kalshi demo exchange on 2026-10-06: an `ok` with seq 1
   was followed by snapshots at seq 2, 3, ...), so it is sequenced like any other frame on a known orderbook
   sid (it creates no book rows). Ignoring it would put a phantom one-frame gap after every such
   acknowledgement. `subscribed` (no seq), `unsubscribed` and `error` still never take part. After a GAP the
   baseline becomes the new `seq`; after a REORDER or DUPLICATE it is unchanged. The check sees **every**
   frame of the sid, including markets that are not materialized: `tickers` only filters the output tables.
   Feeding a pre-filtered stream manufactures false gaps.
3. **GAP, REORDER and CORRUPTION end the generation immediately** (`end_reason` = that fault, completeness
   `GAP_CONTAINING`). The generation does not linger as "UNCERTAIN": deltas are never applied to a book that
   may have diverged. Later deltas of that market are rejected `QUARANTINED` until its own snapshot starts a
   new generation. A gap on a sid affects only markets whose active generation is on that sid, and every
   such market (not just the one whose frame revealed it). A fault ending also writes one `topbook` row with
   `trust='UNCERTAIN'`. The `SEQ_GAP` detail carries `sid, seq, expected, missing, frame_type`.
4. **A snapshot that reveals a gap is applied** (Rust refuses it and breaks the sid): a snapshot is
   self-contained. It starts a `RESYNC` generation for its own market; other markets on the sid stay down
   until their own snapshots. A duplicate or reordered snapshot is never applied.
5. **Start reason.** `SUBSCRIBE` iff the market has no earlier generation in this replay, otherwise `RESYNC`
   (this covers the first snapshot after a disconnect, a restart, a fault, and an unsolicited snapshot of a
   healthy market). `REST` is reserved: REST responses never create snapshots or generations in v1.
6. **Completeness.** `GAP_CONTAINING` = ended by GAP / REORDER / CORRUPTION, or ended by `NEW_SNAPSHOT` with a
   `SNAPSHOT_MISMATCH` (the replayed book disagreed with the exchange, so deltas were lost or misapplied).
   Otherwise `EXACT_COMPLETE` if it started with `SUBSCRIBE`, `REPAIRED_RESYNC` if it started with `RESYNC`.
   A `DISCONNECT`, a matching `NEW_SNAPSHOT` and `END_OF_DATA` are clean ends of the generation's *content*.
7. **Coverage evidence.** `end_rec_idx`/`end_wall_ns` are the record that ended the generation (for a
   disconnect this can be long after the last frame). `verified_rec_idx`/`verified_wall_ns` (extra columns of
   `book_generations`) are the last in-sequence frame on the generation's sid while it was active (for a
   matching `NEW_SNAPSHOT` end: the snapshot record). Consumers must use `verified_*` for "the book is proven
   exact up to".
8. **Top of book.** Rows are written when the tuple (best bid/qty, best ask/qty, depth 3/5 on both sides,
   `trust`, `gen`) changes, plus at generation starts: a superset of the rows the tuple in "Top of book" above
   would give, so the depth columns are never stale. `depth_*_1` is `bid_qty_h` / `ask_qty_h`. Filtering rows
   whose spec tuple equals the previous row's gives exactly the spec rows. `END_OF_DATA` writes no row.
9. **Deltas table.** Every delta frame of a materialized ticker is a row. `gen` is the market's latest
   generation counter (0 before its first snapshot). `DELTA_BEFORE_SNAPSHOT` applies to every delta of a
   market on a connection until its first snapshot there (one quality row per market and connection);
   after a fault it is `QUARANTINED`. A malformed delta (bad side/price/quantity, missing fields) is not
   applied and ends the generation with `CORRUPTION` (a skipped delta means the book diverged). A zero delta
   is applied as a no-op.
10. **Malformed snapshots** (bad level, duplicate price on a side, negative quantity, price outside 1..9999,
    over-precise decimals) are not applied, create no generation and end an active generation with
    `CORRUPTION`. Zero-quantity levels are dropped. `yes_dollars_fp` / `no_dollars_fp` are read, then the
    legacy `yes_dollars` and `yes` (cents) shapes, in that order of preference.
11. **Trades, tickers, status.** Parsing is tolerant and always keeps `raw_msg_json`. A field that cannot be
    parsed exactly becomes NULL and a `MALFORMED_FRAME` row is written; the row is **not** dropped (the brief's
    "skip" applies to book updates). A trade/ticker/lifecycle frame is sequenced only under item 2; a sequenced
    `DUPLICATE` is dropped and a `REORDER` one is kept (a late trade is still a trade), each with its quality
    row. Unsequenced duplicates are kept: they are evidence, consumers deduplicate by `trade_id`. REST trades
    are deduplicated by `trade_id` within a replay.
12. **Every collector QUALITY record is carried** to `quality_events` (`source='collector'`, `detail_json` = the
    payload without `ev`, numbers exactly as written) whatever its name, including names this document does
    not know and extra fields: e.g. `WS_ERROR`, `CLOCK_STEP`, `SEGMENT_UNREADABLE`, `REGISTRY_UNREADABLE`,
    `STALE_FEED` (also for a market that never got its first snapshot), `PROCESS_RESTART` and
    `TORN_TAIL_TRUNCATED` with their extra fields. A payload that is not a JSON object with a string `ev`
    is carried as `UNPARSEABLE_QUALITY` (bytes + first 500 characters). The only rows left out of a game
    replay are those that name only tickers of other games (`ticker`, `market_ticker`, `market`, `tickers`,
    `markets`). Trust effects are limited to explicit sets: `WS_DISCONNECT`, `PROCESS_RESTART`,
    `UNSEALED_RECOVERED`, `TORN_TAIL_TRUNCATED` end all tracked markets with `DISCONNECT`;
    `BOOK_CORRUPTION`, `MARKET_QUARANTINE` end the named tickers (all if none is named) with `CORRUPTION`.
    Everything else (`DROPPED_BACKPRESSURE`, `HOST_SLEEP_GAP`, `STALE_FEED`, ...) is carried only: a lost
    sequenced frame shows up as a sequence gap, and ending every market on a drop that may not concern it
    would only destroy good data.
13. **Control records (`WS_CTL`)**, recognised by `ev` (else `event` / `type`): `connect` (a new `conn_gen`
    boundary, row `WS_CONNECT`), `disconnect` and `close_socket` (row `WS_DISCONNECT`, all tracked markets end
    with `DISCONNECT`), `collector_start` and `writer_recovered` (a new process, no socket continuity: rows
    `COLLECTOR_START` / `WRITER_RECOVERED`, `DISCONNECT`), `sid_inferred` (row `WS_SID_INFERRED`: the
    collector guessed a sid; no effect), `read_error` and any other `*error` (row `WS_CTL_ERROR`), and `sent`,
    `ack`, `ping`, `pong`, `caffeinate` and anything else (counted only; a `sent` command's id maps to the
    `subscribed` reply that carries the sid, which the replay does not need because every frame carries its
    own sid). Extra control fields are kept in `detail_json`. Binary WebSocket frames never appear as
    `WS_FRAME` (they are `WS_CTL` metadata); a `WS_FRAME` that is not a JSON object is a `MALFORMED_FRAME`
    row. A `conn_gen` change on a `WS_FRAME` or connect, an `unsubscribed` frame (that sid only) and a change
    of segment `incarnation_id` also end generations with `DISCONNECT` (rows `CONN_GEN_CHANGE`,
    `WS_UNSUBSCRIBED`, `INCARNATION_CHANGE`).
14. **Backpressure drops are explained, not repaired.** When a `SEQ_GAP` row lies within 64 records of a
    collector `DROPPED_BACKPRESSURE` record (before or after), its `detail_json` gains `explained_by:
    "DROPPED_BACKPRESSURE"`, `drop_rec_idx` and `dropped` (the collector's count; compare with `missing`), and
    the generation it ended gets `book_generations.end_explained_by = 'DROPPED_BACKPRESSURE'`. The generation is
    still `GAP_CONTAINING`, the data in the gap is still lost, and the manifest counts such gaps
    (`sequence_gap_explained_by_drop_count`) instead of reporting them as unexplained loss.
15. **`CHECKPOINT` records create no table rows.** They are counted, and the last chain value is kept in
    `ReplayResult.last_checkpoint` (`{rec_idx, chain, wall_ns}`) and in `_compact.json` (`last_checkpoint`) so
    validation can use it; chain verification itself is `tape.verify_segment`. `REGISTRY` and `SEAL` records
    are counted only.
16. **Record order.** A `rec_idx` hole writes `REC_IDX_HOLE` and ends every active generation with `GAP`
    (the lost records may have held any frame); a non-increasing `rec_idx` writes `REC_IDX_ORDER` and the
    record is skipped. Unreadable segments and torn tails are reported by compaction as `SEGMENT_CORRUPT` /
    `TORN_TAIL_UNRECOVERED` rows and `_compact.json` errors/warnings.
17. **Clock steps.** Only data records (`WS_FRAME`, `WS_CTL`, `HTTP_RESP`) are compared, only within one
    incarnation: `MONO_BACKWARD` (mono decreased), `WALL_BACKWARD` (wall decreased), `WALL_JUMP`
    (`|d_wall - d_mono| > 1 s`, e.g. host sleep). Recovery records the collector writes into an old segment
    carry the new process's clock and are ignored. The replay's own rows (`source='replay'`) are the ones
    validation relies on; a collector `CLOCK_STEP` row is carried like any other QUALITY record.
18. **REST reconciliation** compares best bid/ask and quantities of a REST order book with the replayed book
    at the REST record's position (the record is written when the response is received). The mismatch row
    says whether any book change happened at or after the request start (`req_start_wall_ns`); then the
    difference is expected. `matches_replay` is NULL when the market had no active generation.
19. **Hashes.** Null flag polarity, integer widths and the digest layout of `REPLAY_HASH` are in
    `tables_v1.md`. `REPLAY_HASH` covers topbook, book_generations and quality_events only; per-table
    `content_hash` values are recorded for all tables.

Known limitations: REST responses recorded long after the last WS frame of a game (daily sweeps) are outside
the compaction window; a REST-only mention of a ticker (no WS frame) produces no compaction; a resync
snapshot that repeats an earlier `seq` on its sid would be dropped as `DUPLICATE_FRAME` (not yet observed;
the raw frame stays on the tape); the verified frontier is per sid, so a quiet sid under-claims coverage.


### Real-venue findings (Kalshi demo exchange, 2026-10-06)

* Kalshi allows **one subscription (sid) per channel per connection**. A second `subscribe` to `orderbook_delta`
  with different tickers is answered with `{"type":"ok","sid":<existing sid>,"seq":n,"msg":{"market_tickers":[...]}}`:
  the markets are added to the existing subscription. All markets on a connection therefore share one sid and one
  sequence, so physical per-game isolation needs separate connections; per-market isolation here is logical
  (generations and trust per market).
* `update_subscription get_snapshot` is answered by `orderbook_snapshot` frames that carry the command `id` (no `ok`); each
  snapshot consumes a sequence number. They start a `RESYNC` generation like any snapshot following a request.
