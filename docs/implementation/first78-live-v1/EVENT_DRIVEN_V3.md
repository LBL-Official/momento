# Event-driven FIRST78 fleet (V3)

Deployed 2026-10-04: binary e06ce377a2b7f6c8115cd5f51f3c927bd86ce10d9d63cc508ba2cacfee4334d3 (previous 7d73b1e3…, kept as `.7d73b1e3.bak`),
policy 63353115…, config 2c9e259e…, contract 5f49aca5… (all unchanged). Armed to 2026-11-03T12:00:00Z.

Path: WS book event -> sequence-safe `Feed` -> `cents_conservative` -> `ws_quote_input` -> reducer -> WAL intent (fsync) -> write governor -> Kalshi.
Authority (entry and hedge) = WS for a hash-bound authorization unless it pins "REST"; only `WS_SYNCED` is authoritative. REST = fallback, snapshot, resync, discovery, verify, reconcile.
- Gap: games become FIRST78_HISTORY_UNCERTAIN; books of live positions are kept; management continues from REST.
- Hedge timers (15 s / 60 s) start from the first trusted B>=36c observation and are never reset (persisted in the WAL).
- Fast REST tiers derive from the lane table: IDLE / APPROACHING_ENTRY_WINDOW (120 s lead) / ENTRY_WINDOW / LIVE_EXPOSURE (hot until terminal).
- REST batches, depth reads, discovery and fee reads run on worker threads; the stream is drained meanwhile.
- Tests: `apps/nba-001/src/v1/event_driven_tests.rs` (all four lanes, REST/WS duplicates, gaps, restart, timers, 8 exposure games, cross-lane priority),
  plus fastpoll/wsauth/feedcmp unit tests and the first78_fleet integration tests. Benchmarks: `bench.rs` (`bench_hedge_trigger_event_to_first_action`).
