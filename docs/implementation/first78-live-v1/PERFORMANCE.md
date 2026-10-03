# FIRST78 Live V1 — performance

Measured figures (2026-10-03) are in [MLB_FAST_PATH_TO_NBA_V1.md](MLB_FAST_PATH_TO_NBA_V1.md) §6: WS text → canonical book 0.75 µs p50 (Mac) / 1.46 µs (Graviton3);
book event → order boundary 54 µs p50 (Graviton3, durable intent included) and ≈ 2 ms on the production host once its measured fsync (p50 1.95 ms) is added;
live shadow soak: book event received → reducer returned p50 0.18 ms, p99 1.09 ms. Fast REST cadence (entry-window games): p50 1.0 s, p95 1.19 s.
Control Room fields: `fast_poll`, `ws_shadow.hot_path`, `latency`. Not yet measured: whole-path latency on the host with a real order, send+ACK under load, 1,500-contract impact.
