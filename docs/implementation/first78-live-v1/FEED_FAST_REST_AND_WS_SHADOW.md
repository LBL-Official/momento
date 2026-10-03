# Fast REST scheduling, ESPN consolidation, WebSocket shadow feed

Strategy unchanged: `FIRST78`, entry range 78-82, abandonment at midpoint >= 85 or Q3 end. This release changes
transport and scheduling, and adds shadow telemetry. Feed authority for live decisions remains **REST**.

## Fast REST (ACTIVE)
- Tiers (`fastpoll::classify`): EXPOSURE (open trade, never throttled) > WINDOW_LIVE (in the entry window, no first
  touch yet) > APPROACHING (Q2 with <= 5:00 left) > OTHER.
- Fast tiers: no 5 s sleep, no 150 ms pause. Kalshi event reads run on 4 workers; cycle target 1 s (0.5 s with
  open risk). Idle (no game in/near the window): original 5 s tick.
- Rate budget from `GET /account/limits`: production account is `basic`, read refill 200 tokens/s (bucket 600),
  default cost 10 -> 20 req/s. Market polling is capped at 50% (10 req/s); the rest stays for reconciliation,
  order lookups and risk reduction. `GET /account/endpoint_costs` default 10 (order GET/cancel cost 2).
  429 drains the bucket and backs off (500 ms doubling, max 8 s, far below the 30 s quote-gap history bound).
- Unchanged books are not re-committed to the WAL every cycle (change, or 1.5 s refresh). Open risk always feeds.
- ESPN: one scoreboard read per date (all mapped game dates, every 3 s) converted to the summary shape and parsed
  by the same strict `espn::parse_summary`; per-game summary only for games the scoreboard did not return.

### Load-test proof on the AWS host (2026-10-03, scratch instance, 4 games forced into the fast tier, 150 s)
| metric | before | after |
|---|---|---|
| per-game Kalshi interval (entry-window games) | p50 ~10,700 ms / max 12,097 ms | p50 1,001 ms / p95 1,188 ms / max 1,552 ms |
| Kalshi request latency | 168 ms median (included the 150 ms pause) | 18 ms median, p99 37 ms |
| HTTP 429 | n/a | 0 |
| measured polling rate | ~4.5 req/s | 10.0 req/s (the cap) |
| ESPN state age (max) | ~10 s | 1.9 s |
| missed/late cycles | n/a | 0 of 144 |
| CPU / RSS | 1.2% / 13 MB | 1.7% / 45 MB |
A real Q3 game replaces the forced load test as proof: the Control Room `fast_poll` block records the same
metrics per day (`kalshi_poll_interval_fast_games`, rate limit, 429s, queue age, CPU/RSS, missed cycles,
FIRST78 detection delay).

## WebSocket shadow (ACTIVE) and REST-vs-WS comparison (ACTIVE)
- `ws_book.rs` canonical books from `orderbook_snapshot` + `orderbook_delta` (fixed point: 1/10,000 dollar prices,
  1/100 contract quantities; no floats). Best YES ask = $1 - best NO bid. Sequence rule verified against the live
  stream (probe, 45 s, 54 markets: one `sid`, seq contiguous, 0 gaps).
- Any gap, duplicate-reorder, malformed message, unknown market, snapshot/delta mismatch, subscription error or
  idle socket marks the books UNCERTAIN, refuses the message, and rebuilds the connection from fresh snapshots
  (bounded backoff with jitter). A resync never fills in history.
- `feedcmp.rs` classifies every FIRST78 touch: EXACT, REST_LATE, REST_PRICE_LATE, REST_MISSED_TOUCH,
  REST_FALSE_FIRST, HISTORY_UNCERTAIN (excluded from every accuracy claim). Records the entry consequences
  (maker 78 realistic, 79/80/81/82 reached, >=85, Q3 ended, eligibility changed).
- Tapes: `<state>/feedtape/{ws,rest,events}_YYYYMMDD.jsonl` (bounded: 120 MB/day/file, 450 MB total).
  Reports: `<state>/reports/WS_VS_REST_FIRST78_REPORT_YYYYMMDD.{md,csv,json}` hourly and at UTC rollover, plus
  `momento-nba-001 v1-feed-report YYYYMMDD`. They include a simulated 10/5/2/1 s REST and event-driven WS table
  over the recorded WebSocket path.
- Shadow never creates fills, intents, slots or P&L: the comparison module has no path to the engine.

## Promotion gate (WS -> production market-data source): NOT ELIGIBLE
1. sequence-gap tests: PASS (ws_book, ws_shadow unit tests)  2. reconnect/resync tests: PASS
3. recorded replay deterministic: PASS (burst/replay property); full-day replay dataset: COLLECTING
4. canonical WS converges with REST snapshots: NOT YET MEASURED over a live game
5. no duplicate actions under duplicate messages: PASS (unit)  6. gap blocks new entries: PASS by construction (shadow only;
   promotion must wire `Sync::Uncertain` into FIRST78 eligibility)  7. AWS soak: 48/48 books synced over 150 s, longer soak COLLECTING
8. latency recorded: p50 0.004 ms parse, 0.004 ms book, <0.001 ms shadow decision  9. Control Room WS health: DONE
10. rollback to REST tested: WS is a separate thread; `MOMENTO_NBA_V1_WS_SHADOW=off` disables it, REST path is untouched.
