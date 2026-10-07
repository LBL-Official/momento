# Archiver release gates (brief section 45)

`ARCHIVER_READY = NO`. Two gates are not met, and they are the same single blocker: **no live WebSocket capture of a real
Kalshi game has happened yet**, because the dedicated credential `~/.kalshi/archiver.json` does not exist. Everything
else is demonstrated, most of it against real data. Dates are 2026-10-06.

| Gate | Status | Evidence |
|---|---|---|
| BACKFILL_WORKS | **PASS** | `jobs`/`nba backfill` ran on the real archive: 9 played games (8 preseason + BKN@CHA) fetched, compacted, verified (`nba verify`: 9/9 verified). Idempotent: a second run is `UNCHANGED` for 8 of 8 finished games in 5.8 s (`tests/test_jobs.py` reproduces the real-data failure it caught). Kalshi has no historical order book: all 9 orderbook probes returned 0 levels, so every game is honestly `CANDLES_AND_TRADES_ONLY`. |
| LIVE_CAPTURE_WORKS | **NOT MET** | The collector was exercised against the real Kalshi **demo** exchange (signed handshake, subscribe, add/delete markets, in-place `get_snapshot`, ping cadence, clean seal), against a scripted mock exchange (97+ Rust tests, 2 system chaos tests with a real `SIGKILL`), and its tape replays correctly. It has **not** captured a production game: no credential, and the demo markets had no deltas/trades/tickers. |
| REPLAY_DETERMINISTIC | **PASS** | `REPLAY_HASH` identical across runs in unit tests, in the chaos tests (forced recompaction), on the golden real-venue tape (`tests/test_real_demo_tape.py`), and tables carry content hashes independent of file bytes. Golden hash pinned (`replay-v1.2.0`). |
| GAP_HANDLING | **PASS (mock + demo mechanics)** | sequence gap, reorder, duplicate, negative quantity, delta-before-snapshot, disconnect, drop-by-backpressure: each visible as a quality row and ends the generation (`tests/test_replay.py`, Rust `core` tests, chaos tests). In-place `get_snapshot` recovery verified on the demo exchange; exactly one gap is recorded for one injected gap (no phantom gaps from `ok` replies, a defect found on the demo exchange and fixed). |
| PER_MARKET_ISOLATION | **PASS, logical only** | Per-market generations and trust; a corrupt delta quarantines only its market (Rust test + chaos test). **Physical isolation is impossible on one connection:** the venue gives one sid per channel per connection (verified on demo), so one sequence gap affects every market on that connection until each is re-snapshotted. The collector therefore refuses `per_game` against a real host. |
| ESPN_MAPPING | **PASS** | explicit ESPN game ids from exact team-id + ET-date matching: 20 games discovered, tonight's 4 `EXACT`; unmapped games are still archived and alerted (`ESPN_UNMAPPED`). |
| MANIFEST | **PASS** | every §18 field plus classification reasons; real manifests for 9 games; `tests/test_manifest.py` covers every class. |
| CHECKSUM | **PASS** | SHA-256 chain across tape segments (`verify_stream`), per-table content hash + file sha256, `nba verify` re-reads them; corruption is detected (`test_verify_rechecks_stored_hashes...`). |
| COMPACTION | **PASS** | deterministic Parquet/ZSTD per game; real data: 9 games x (rest, backfill, ESPN, venue) idempotent. |
| IDEMPOTENCY | **PASS** | ingest/compact/ESPN merge/backfill/derive/verify/install each re-run unchanged (see BACKFILL_WORKS, `test_jobs.py`, tape reopen tests). |
| RESTART_RECOVERY | **PASS** | real launchd: `SIGKILL` of the agent -> relaunched in ~3 s, live ESPN/REST tapes recovered (`UNSEALED_RECOVERED`, `PROCESS_RESTART`), 31 segments verify, capture resumed. Collector: `SIGKILL` + restart in the system chaos test, chain intact. Caveat: user launchd agents do not start after a reboot until GUI login. |
| DISK_PROJECTION | **NOT MET (partially measured)** | Measured: non-WebSocket data is about 1.04 MB/game compacted (about 1.2 GB for a 1,230-game NBA season) plus raw tapes (ESPN 16 MB over about 5 game-hours, backfill 0.5 MB/game). **WebSocket book bytes, the dominant cost, are unmeasurable until a game is captured live**; no figure is guessed. The collector's own cost is measured under synthetic load (`reports/perf_collector.json`). NCAAB cannot be measured before November. |
| BACKPRESSURE | **PASS** | bounded queue; Rust ignored load tests: about 300k frames/s with 0 drops and peak queue depth about 4.4k; with a deliberately throttled writer about 1.4M drops, all counted (`frames_received == frames_on_tape + drops_total`) and recorded as `DROPPED_BACKPRESSURE`. Real Kalshi rates are unmeasured. |
| NO_PRODUCTION_ORDERS | **PASS** | the collector links no order code: a command allowlist (3 commands, 4 channels) enforced in the type system and re-checked on the wire text, a source scan for forbidden strings, `nm`/`strings` on the binaries, and no REST in the collector. Agent REST is unsigned public GET (`/portfolio` refused in code). The chaos tests assert every command the mock received was allowed. |
| PRODUCTION_HASHES_UNCHANGED | see `proof/` | local byte-level gate and host-side hashes before and after (`proof/pre.json`, `proof/post.json`, `PRODUCTION_CHANGED`). |

## What would turn the NOT MET gates green

1. Create `~/.kalshi/archiver.json` (steps in `docs/operations/KALSHI_ORDERBOOK_ARCHIVE.md`). launchd then starts the
   collector by itself.
2. Let one live game complete. `momento-data archive status`, `nba verify` and `archive storage` then show a real
   WebSocket book, its classification, and the measured WebSocket bytes per game for the projection.
