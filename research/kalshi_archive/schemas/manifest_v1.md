# Per-game manifest v1 (`manifest-v1.0.0`)

Status: **v1, written by `momento_archive/manifest.py`** (`build_manifest(archive_root, game, ...)`).
File: `<archive_root>/games/<sport>/<schedule_date>/<game_key>/manifest.json` (atomic write). Next to it:
`validation.json` (the full validation report, see `validation_v1.md`) and `kalshi/_compact.json`.

A manifest is a pure function of the compacted tables, `_compact.json`, the validation report and the
game's registry entry. It carries `generated_at`, which is excluded from every checksum, and nothing else
that changes between runs.

## Fields

| field | meaning |
|-------|---------|
| `manifest_version`, `generated_at` | format version; build time (UTC, informational) |
| `season`, `sport`, `game_id` (= game_key), `espn_game_id`, `kalshi_event_id`, `market_tickers` (sorted) | identity, from the registry entry |
| `scheduled_tip` | registry `scheduled_start_utc` |
| `actual_start` | registry `actual_start_utc` if present (set by the ESPN merge), else `null` |
| `capture_start`, `capture_end` (+ `_wall_ns`) | first / last record that mentions a game ticker (WS frame or REST response), ISO-8601 UTC with microseconds |
| `markets_expected`, `markets_found` | tickers in the registry / tickers with at least one book generation |
| `snapshot_count` | applied snapshots = generations (`snapshot_level_rows` = rows of `snapshots`) |
| `delta_count` | all delta frames (`delta_applied_count`, `delta_rejected_count`) |
| `trade_count` | all trade rows (`trade_count_ws`, `trade_count_rest`) |
| `status_count` | rows of `status` |
| `first_book_ts` | first generation start; `last_book_ts` last applied snapshot/delta (ISO UTC) |
| `sequence_gap_count` | distinct `rec_idx` carrying a replay `SEQ_GAP` row (`sequence_reorder_count`, `duplicate_frame_count`, `rec_idx_hole_count`, `disconnect_count` likewise) |
| `sequence_gap_explained_by_drop_count` | of those gaps, the ones within 64 records of a collector `DROPPED_BACKPRESSURE` record (explained, but the data is still lost and the generation stays `GAP_CONTAINING`) |
| `resync_count` | generations that started with reason `RESYNC` |
| `corruption_count` | replay rows `NEGATIVE_QTY`, `MALFORMED_FRAME`, `SNAPSHOT_MISMATCH` |
| `espn_play_count`, `espn_state_coverage` | `null` until the ESPN merge fills them |
| `settlement_present` | both markets have a settlement/determined result in `status` (`settlement_by_market` shows each) |
| `raw_checksum` | `{"segments": [{path, sha256, first_rec_idx, last_rec_idx, sealed}...], "sha256": ...}`; `sha256` = SHA-256 of the canonical JSON (sorted keys, no whitespace) of the list `[[segment_sha256, first_rec_idx, last_rec_idx], ...]` in tape order. Segment sha256 is the SHA-256 of the segment file bytes |
| `archive_checksum` | SHA-256 of the sorted table-file sha256 hex strings joined with `"\n"` (Tier 1 `kalshi/*.parquet` only). Valid for the pyarrow version in `pyarrow_version`; `tables[*].content_hash` and `replay_hash` are stable across versions |
| `tables` | per table `rows`, `content_hash`, `sha256`, `bytes`; `replay_hash`, `replay_algo_version` |
| `replay_status` | `NOT_COMPACTED`, `NO_DATA`, `OK`, `OK_WITH_WARNINGS` (e.g. an input segment still open), `FAILED` (corrupt tape/table or an integrity check failed) |
| `derived_status` | `NOT_DERIVED`, `CURRENT` (derived candles reconcile), `STALE` |
| `archive_bytes` | bytes of every file under the game directory except `manifest.json`, `validation.json`, the lock file and temp files |
| `validation` | `{version, passed, integrity_passed, failed_checks, warning_checks, na_checks}` |
| `coverage` | in-game window end and per-market coverage analysis (generations, `single`, `chain`, reasons) |
| `classification`, `classification_reasons` | see below |
| `book_class`, `book_class_reason` | see below |

## `classification`

Evaluated in this order. **Validation must have passed for COMPLETE and COMPLETE_WITH_REPAIRED_GAPS.**

1. **HISTORICAL_UNAVAILABLE** - nothing was compacted for the game (never compacted, or compaction found no
   frame for either ticker) **and** the game predates capture: no kalshi tape existed before the game ended
   (first kalshi segment created more than 4 h after the scheduled tip), or there is no kalshi tape at all
   and the scheduled tip is in the past. Reasons: `GAME_PREDATES_CAPTURE`, `NO_KALSHI_DATA`.
2. **FAILED** - tapes are corrupt (`SEGMENT_CORRUPT`, a sealed segment with a torn tail, an unreadable
   table) **or** any *integrity* validation check failed (V02, V03, V04, V06-V08, V10-V15; see
   `validation_v1.md`). Reasons: `TAPE_OR_TABLE_DEFECT:<detail>`, `VALIDATION_FAILED:<check id>`.
3. **PARTIAL** - integrity is fine but coverage is missing or uncertain. Reasons include
   `VALIDATION_FAILED:<coverage check id>` (V01 not compacted, V05 stale compaction, V16 market without book,
   V17 settlement missing, V18 derived stale), `UNSEALED_INPUT:<path>`, `TORN_TAIL_UNRECOVERED:<path>`,
   `MARKET_NO_BOOK[:<ticker>]`, `SETTLEMENT_MISSING`, `PREGAME_COVERAGE_MISSING:<ticker>` (first generation
   starts after the scheduled tip), `PREGAME_COVERAGE_UNVERIFIABLE:<ticker>` (no scheduled tip),
   `COVERAGE_ENDS_BEFORE_LAST_TRADE_OR_CLOSE:<ticker>`, `NO_TRADE_OR_CLOSE_EVIDENCE:<ticker>`,
   `UNEXPLAINED_GAP:<ticker>@rec<a>-<b>`, `NOT_COMPACTED`, `NO_MARKET_DATA_CAPTURED` (tape ran but captured
   nothing for the game), `COVERAGE_NOT_PROVEN`.
4. **COMPLETE** - all of: both markets have a book; settlement present for both; every validation check
   passed (warnings such as a crossed book are listed as `WARNING:<id>` and do not change the class); no
   unexplained `rec_idx` hole; and for **each** market a single `EXACT_COMPLETE` generation that started with
   the market's first snapshot (`SUBSCRIBE`) at or before the scheduled tip and whose verified frontier
   (`verified_wall_ns`) reaches the last in-game WS trade of either market (minus a 2 s slack for cross-sid
   delivery order). For a game with no WS trade at all, the earliest market-close / determined / settled
   event is used instead.
5. **COMPLETE_WITH_REPAIRED_GAPS** - as COMPLETE, except that for at least one market coverage is provided by
   a chain of generations: every boundary is either a clean resubscribe (`NEW_SNAPSHOT` without mismatch) or a
   fault (gap, reorder, corruption, disconnect, restart) with an explaining quality row between the old
   generation's verified frontier and the new snapshot, and the next generation is a `RESYNC` generation. Data
   inside a repaired gap is lost and stays lost (replay never fills it); research code must treat the
   interval between `verified_*` of one generation and `start_*` of the next as UNDETERMINED.

`classification_reasons` is never empty. A COMPLETE game lists `VALIDATION_PASSED`,
`EXACT_COMPLETE_GENERATION_BOTH_MARKETS`, `SETTLEMENT_PRESENT`.

## `book_class`

* `LIVE_FULL_BOOK` - WS book data for both markets that satisfies the COMPLETE or repaired-chain coverage
  rule (settlement and validation are not required for this label).
* `LIVE_PARTIAL_BOOK` - some WS book data, coverage not proven for both markets (reasons in `book_class_reason`).
* `FULL_BOOK_BACKFILL`, `PARTIAL_BOOK_BACKFILL` - no live WS book; from `backfill={"orderbook": "FULL"|"PARTIAL"}`
  evidence, or (PARTIAL only) REST order-book samples in the tape.
* `CANDLES_AND_TRADES_ONLY` - `backfill={"candles": true}` or `{"trades": true}`, no book history.
* `UNAVAILABLE` - none of the above.

Games played before capture started (the 8 games of Oct 3-5) are `HISTORICAL_UNAVAILABLE` with
`book_class` `CANDLES_AND_TRADES_ONLY` once the backfill reports candles/trades, unless a probe proves book
history exists.

## Known limits

* `espn_*`, `actual_start` are filled only by the ESPN merge.
* The in-game window end uses WS trades. A game whose trades were all lost but whose book is perfect is
  PARTIAL (`NO_TRADE_OR_CLOSE_EVIDENCE` only when there is also no close event).
* The verified frontier is per sid. A quiet sid (no frame for a long time while the market is healthy) shows
  a stale frontier; the COMPLETE rule then refuses to claim coverage it cannot prove.
