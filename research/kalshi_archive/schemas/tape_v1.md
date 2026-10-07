# Tape format v1 (`MKTAPE01`)

Status: **FROZEN for 2026-27 capture.** A tape is immutable once sealed. Any change
is a new version (`MKTAPE02`) with a reader for both. Tests that pin this format:
`research/kalshi_archive/python/tests/test_tape.py` and
`research/kalshi_archive/collector/tests/tape_conformance.rs`.

The tape is the Tier 0 raw record of everything observed from a source: verbatim
WebSocket frames, HTTP responses with request/response timestamps, control events and
quality events. Everything else (Parquet tables, top-of-book, candles, research
events) is derived from tapes and can be regenerated.

All integers are little endian.

## Layout

```
<archive_root>/tape/<stream>/<YYYY-MM-DD>/seg_<segment_seq:08d>.mkt        sealed
<archive_root>/tape/<stream>/<YYYY-MM-DD>/seg_<segment_seq:08d>.mkt.open   being written
```

`<stream>` is `kalshi` (collector: WS frames), `espn` (agent: ESPN HTTP), `rest` (agent:
periodic Kalshi REST capture of registered games) or `backfill` (one-off fetches for games that
finished before live capture; its own stream so it never contends for the agent's writer lock).
Stream kinds are additive and do not change the byte format. The day directory is the UTC date at segment
creation. Segments rotate at 15 minutes, 64 MiB compressed, or UTC midnight.
`segment_seq` is a strictly increasing counter per stream recovered from the
directory listing on open.

A segment is `SegmentHeader` followed by zero or more `Block`s.

### SegmentHeader (128 bytes, uncompressed)

| off | size | field | notes |
|----:|-----:|-------|-------|
| 0 | 8 | magic | ASCII `MKTAPE01` |
| 8 | 2 | version | `1` |
| 10 | 2 | header_len | `128` |
| 12 | 4 | flags | `0` |
| 16 | 4 | stream_kind | 1 = kalshi, 2 = espn, 3 = rest, 4 = backfill |
| 20 | 4 | reserved | `0` |
| 24 | 8 | segment_seq | |
| 32 | 8 | first_rec_idx | global record index of this segment's first record |
| 40 | 8 | created_wall_ns | i64, Unix epoch ns (CLOCK_REALTIME) |
| 48 | 8 | created_mono_ns | u64, ns since this incarnation started |
| 56 | 16 | incarnation_id | random per process start |
| 72 | 16 | boot_id | host boot identifier hash, zero if unavailable |
| 88 | 32 | prev_chain | chain value at end of previous segment (zeros for the very first) |
| 120 | 8 | reserved | zeros |

### Block

```
u32 comp_len | u32 uncomp_len | comp_len bytes: one zstd frame (content checksum on)
```

A block's decompressed bytes are a concatenation of whole `Record`s; a record never
spans blocks. A block is written with a single `write` after compression. The
writer emits a block at most every 250 ms (or at 256 KiB uncompressed) and
`fsync`s (macOS `F_FULLFSYNC` via `File::sync_all`) at most every 1 s.

Loss bounds: a **process crash** loses at most the in-memory block plus the
channel contents (target <= 250 ms of frames); an **OS crash / power loss** loses at
most ~1.25 s. Either is followed by `PROCESS_RESTART` and a new `conn_gen`, so
replay never treats the book as continuous across it.

### Record (inside a block)

```
u32 rec_len            bytes that follow this field = 32 + payload_len + 4
u8  kind
u8  flags              0 in v1
u16 reserved           0
u32 conn_gen           WebSocket connection generation (0 for sources with none)
u64 rec_idx            global, contiguous across segments of a stream
i64 wall_ns            Unix epoch ns when the record was observed/received
u64 mono_ns            ns since incarnation start (monotonic; NOT comparable across incarnations)
... payload (payload_len bytes)
u32 crc32              IEEE CRC-32 over bytes from `kind` through the end of the payload
```

`rec_idx` must be contiguous (`prev + 1`) within a stream. A hole means data was
lost and is a validation failure unless a QUALITY record explains it.

### Kinds

| kind | name | payload |
|-----:|------|---------|
| 1 | WS_FRAME | the exact WebSocket text frame bytes, untouched |
| 2 | WS_CTL | UTF-8 JSON control event (connect, subscribe sent, ack, error, ping, disconnect) |
| 3 | HTTP_RESP | `u32 meta_len`, `meta` JSON, then raw response body bytes (see below) |
| 4 | QUALITY | UTF-8 JSON data-quality event |
| 5 | CHECKPOINT | UTF-8 JSON: running chain, record count, buffer stats, power/battery state |
| 6 | REGISTRY | UTF-8 JSON: registry version applied and tickers desired |
| 7 | SEAL | UTF-8 JSON, last record of a segment (see below) |

`HTTP_RESP` meta keys: `source` (`kalshi_rest` / `espn` / ...), `method`, `url`
(no credentials), `status` (0 = transport error), `date_header`, `req_start_wall_ns`,
`req_start_mono_ns`, `resp_recv_wall_ns`, `resp_recv_mono_ns`, `attempt`, `error`.
The record's own `wall_ns`/`mono_ns` equal the response receive time, so a stalled
request can never masquerade as fresh data.

`QUALITY` payload: `{"ev": <TYPE>, ...}`. Types used in 2026-27:
`SEQ_GAP SEQ_REORDER DUPLICATE_FRAME DELTA_BEFORE_SNAPSHOT NEGATIVE_QTY
BOOK_CORRUPTION MALFORMED_FRAME WS_DISCONNECT WS_RECONNECT RESYNC_REQUESTED
RESYNC_COMPLETE MARKET_QUARANTINE MARKET_RELEASED STALE_FEED DROPPED_BACKPRESSURE
HOST_SLEEP_GAP PROCESS_RESTART UNSEALED_RECOVERED TORN_TAIL_TRUNCATED
REST_RECONCILE_MISMATCH REST_ERROR DISK_LOW ENOSPC`.

### Hash chain

`chain_0` = the header's `prev_chain`. For each non-SEAL record in order:

```
chain = SHA-256(chain || body)      body = bytes from `kind` through end of payload
```

`SEAL` payload: `{"chain": <hex>, "n_records": N, "first_rec_idx": a, "last_rec_idx": b,
"market_index": {<ticker>: {"n": count, "first_rec_idx": x, "last_rec_idx": y}}}` where
`chain` is the value after the last non-SEAL record. The next segment's
`prev_chain` is this value. `CHECKPOINT` records carry `{"chain": <hex>}`, the chain
value over all records **before** the checkpoint record itself, so a torn or
unsealed segment can still be verified up to its last checkpoint.

## Writing rules

1. Files are created `.mkt.open`, appended block by block, and renamed to `.mkt`
   (atomic) after the SEAL record is durable and the directory is fsynced.
2. Nothing is ever deleted or rewritten. A sealed segment is never mutated.
3. On open, any `.mkt.open` found is recovered: scan blocks, truncate a torn final
   block (the only permitted byte removal, and only of a block that does not decode),
   append `TORN_TAIL_TRUNCATED` and `UNSEALED_RECOVERED` QUALITY records, seal it,
   then start a new segment with a new `incarnation_id`.
4. `rec_idx` and `conn_gen` continue from the last record of the last segment.
5. The writer never blocks the data source: overflow of the bounded queue is
   counted and recorded as `DROPPED_BACKPRESSURE`.

## Verification (what `momento_archive.tape.verify_segment` checks)

magic/version, header length, every block decodes and its `uncomp_len` matches,
every record `crc32` matches, `rec_idx` is contiguous and starts at `first_rec_idx`,
the chain recomputed over the records equals each CHECKPOINT chain and the SEAL
chain, `prev_chain` equals the previous segment's SEAL chain, and the SEAL's
`n_records`, `first_rec_idx`, `last_rec_idx` agree with the content.
