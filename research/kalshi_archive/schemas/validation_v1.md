# Per-game validation v1 (`validation-v1.0.0`)

Status: **v1, implemented by `momento_archive/validate.py`**: `validate_game(archive_root, game, *, replay=True,
deep=False) -> ValidationReport`. `write_report` stores it as `<game_dir>/validation.json`. One test (or more)
exists per check in `python/tests/test_validate.py`.

Each check has a **stable id**, a **severity**, and a status of `PASS`, `FAIL` or `NA` (not applicable, with the
reason in `detail`). Severity decides what a `FAIL` means:

| severity | a FAIL means | effect on the manifest |
|----------|--------------|------------------------|
| `integrity` | the archive cannot be trusted | class **FAILED** |
| `coverage` | data is sound but incomplete or stale | at best **PARTIAL** |
| `warning` | worth knowing | none |

`report.passed` = no integrity and no coverage FAIL. `report.integrity_passed` = no integrity FAIL. The JSON form
has `passed`, `integrity_passed`, `failed_checks`, `warning_checks` and, per check, `id, title, severity, status,
count, detail, items` (at most 10 sample items).

| id | severity | rule |
|----|----------|------|
| `V01_COMPACTION_PRESENT` | coverage | `kalshi/_compact.json` exists. If absent every data check is `NA`. |
| `V02_TAPE_CHAIN_VERIFIED` | integrity | Every source segment recorded in `_compact.json` passes `tape.verify_segment` (magic, block decode, CRC, contiguous `rec_idx`, hash chain, checkpoints, SEAL) with `prev_chain` linked across consecutive sources; recorded rec_idx ranges are contiguous; `_compact.json` has no `errors`. A trailing partial block of a segment that is still `.open` is not an error. |
| `V03_REC_IDX_CONTIGUOUS` | integrity | No `SEGMENT_CORRUPT`, `REC_IDX_ORDER` or `REC_IDX_HOLE` quality row, except a hole followed within 8 records by a collector QUALITY row of `TORN_TAIL_TRUNCATED`, `UNSEALED_RECOVERED`, `DROPPED_BACKPRESSURE`, `PROCESS_RESTART` or `ENOSPC` (explained hole; counted in `detail`). |
| `V04_SOURCE_SEGMENTS_IMMUTABLE` | integrity | Each sealed source segment still exists with the recorded sha256 (tapes are immutable). |
| `V05_COMPACTION_CURRENT` | coverage | Re-selecting the inputs gives the recorded inputs fingerprint (no new/sealed/changed segment since compaction). |
| `V06_PARQUET_CONTENT_STABLE` | integrity | Every table file is re-read: schema equals the declared schema, rows are in sort order, row count and `content_hash` equal the recorded values, and `REPLAY_HASH` recomputed from the three tables equals the recorded one. |
| `V07_FILE_CHECKSUMS_MATCH` | integrity | Every table file's sha256 equals `_compact.json`; no `*.parquet` file lingers that `_compact.json` does not list. |
| `V08_SNAPSHOTS_LEGAL_BOOK` | integrity | Snapshot levels: side `yes`/`no`, price 1..9999 e4, quantity > 0, no duplicate level. |
| `V09_NO_CROSSED_BOOK` | warning | No `TRUSTED` topbook row with best bid >= best ask (count in `count`). |
| `V10_TABLES_REPLAY_CONSISTENT` | integrity | An independent dict-based re-application of `snapshots` + applied `deltas` reproduces every `TRUSTED` topbook row (best bid/ask, quantities, depth 3/5) and emits a row exactly when the book tuple changes; no applied delta drives a level negative; `n_deltas_applied` equals the deltas table per generation. |
| `V11_REPLAY_DETERMINISTIC` | integrity | Replaying the recorded source segments again (same window filter) gives the recorded `REPLAY_HASH` and every table `content_hash`; `deep=True` replays twice. `NA` with `replay=False`, when the algo version changed (re-run compaction) or when a recorded input no longer matches its sha256 (see V04/V05). |
| `V12_SEQUENCE_ANOMALIES_EXPLAINED` | integrity | Every `DUPLICATE`/`REORDER` delta has a `DUPLICATE_FRAME`/`SEQ_REORDER` quality row at its `rec_idx`; every generation ended by `GAP`/`REORDER`/`CORRUPTION`/`DISCONNECT` has an explaining quality row at its `end_rec_idx`; a mismatching `NEW_SNAPSHOT` end has `SNAPSHOT_MISMATCH`. |
| `V13_TIMESTAMPS_VALID` | integrity | Within one incarnation `mono_ns` never decreases; every decrease of `wall_ns` has a `CLOCK_STEP` (`WALL_BACKWARD`) row between the previous and the current record. Checked on deltas, topbook, ticker updates and WS trades; only the replay's own `CLOCK_STEP` rows (`source='replay'`) count as the record. |
| `V14_MAPPING_VALID` | integrity | Exactly two distinct tickers of the form `<series>-<yyMONdd><teams>-<code>` in the same event; `game_key` / `kalshi_event` equal that event; series matches the sport (`KXNBAGAME` NBA, `KXNCAAMBGAME` NCAAB). |
| `V15_SIDES_IDENTIFIED` | integrity | The two ticker codes differ, both occur in the event's team token, and equal `{away_code, home_code}` when the registry gives them. `NA` if V14 fails. |
| `V16_MARKETS_HAVE_BOOK` | coverage | Both tickers have at least one book generation. |
| `V17_SETTLEMENT_PRESENT` | coverage | Both tickers have a status row with a non-empty `result`, or a `determined`/`settled`/`finalized` event type or status. |
| `V18_DERIVED_CANDLES_RECONCILE` | coverage | If `derived/v1/_derive.json` exists: it was built from this replay (`replay_hash`), the candles file verifies, and a fresh `candles_1m` derivation from the compacted tables has the same `content_hash`. `NA` when nothing is derived. Derived data is Tier 2 and regenerable, so a mismatch is PARTIAL, never FAILED. |

## Notes

* Content-level checks (V08-V13) are `NA` when a table file cannot be read; V06/V07 then report the
  defect.
* Re-validating never changes the archive; `write_report` is the only write and is separate.
* "Replay twice -> equal hashes" is satisfied by comparing a fresh replay with the recorded (independent)
  one; `deep=True` adds a second fresh replay.
