# Registry v1 and archive root layout

The registry is the **only** interface between the Python agent (discovery) and the Rust
collector (subscription). It is plain JSON, written atomically (write temp file in the
same directory, fsync, rename), versioned, and durable. The collector re-reads the
directory every 30 s and reconciles its subscriptions.

## Archive root layout (`MOMENTO_ARCHIVE_ROOT`, default `~/MomentoArchive/2026-27`)

```
tape/{kalshi,espn,rest}/YYYY-MM-DD/seg_NNNNNNNN.mkt[.open]    Tier 0 raw tapes (tape_v1.md)
registry/games/YYYY-MM-DD.json                                 per-day game registry (below)
registry/mappings.jsonl                                        append-only mapping history
health/{collector,agent,jobs}.json                             heartbeats (atomic)
alerts/alerts.jsonl                                            durable alerts (append-only)
alerts/active.json                                             current open alerts
games/{NBA,NCAAB}/YYYY-MM-DD/<game_key>/                       compacted per-game archive
index/season_index.{parquet,csv}                               one row per game
runtime/{bin,venv,config,schemas}                              installed copies the services use
logs/                                                          service logs (self-rotated)
cache/                                                         disposable caches
```

`game_key` is the Kalshi event ticker, e.g. `KXNBAGAME-26OCT06MIATOR`. The `YYYY-MM-DD`
of a game directory is the **scheduled-start date in America/New_York** (the league
schedule date), not the UTC date.

## `registry/games/YYYY-MM-DD.json`

```json
{
  "registry_version": 1,
  "generated_at": "2026-10-06T14:00:00Z",
  "generation": 17,
  "schedule_date": "2026-10-06",
  "games": [
    {
      "game_key": "KXNBAGAME-26OCT06MIATOR",
      "sport": "NBA",
      "season": "2026-27",
      "season_phase": "PRESEASON",
      "kalshi_event": "KXNBAGAME-26OCT06MIATOR",
      "kalshi_series": "KXNBAGAME",
      "tickers": ["KXNBAGAME-26OCT06MIATOR-MIA", "KXNBAGAME-26OCT06MIATOR-TOR"],
      "exchange_index": 3,
      "away_code": "MIA",
      "home_code": "TOR",
      "espn_game_id": "401800000",
      "espn_status": "STATUS_SCHEDULED",
      "scheduled_start_utc": "2026-10-06T23:00:00Z",
      "subscribe_from_utc": "2026-10-06T21:30:00Z",
      "subscribe_until_utc": "2026-10-07T07:00:00Z",
      "state": "scheduled",
      "mapping_authority": "ESPN_SCOREBOARD_EXACT_TEAM_ID_DATE",
      "mapping_confidence": "EXACT",
      "p5_vs_p5": null
    }
  ]
}
```

* `state`: `scheduled | live | final | postponed | cancelled`.
* The collector subscribes a game's `tickers` while `subscribe_from_utc <= now <=
  subscribe_until_utc` and `state != cancelled`. A `postponed` game keeps the window the
  agent last set (the agent moves the window when a new time is known).
* `espn_game_id` may be `null` (unmapped): Kalshi data is archived regardless. A mapping
  added later bumps `generation` and appends to `registry/mappings.jsonl`.
* The collector reads every `registry/games/*.json` whose `schedule_date` is within +/- 2
  days of now and takes the union of desired tickers. It records a `REGISTRY` tape
  record whenever the desired set changes.
* A malformed or unreadable registry file is ignored (the previous set stays) and a
  `QUALITY` record `{"ev":"REGISTRY_UNREADABLE","file":...}` is written; it never clears
  the desired set.

## Health file shape (`health/collector.json`)

All timestamps are **Unix epoch seconds (float)**. `{"pid", "incarnation_id", "started_at", "now", "conn_gen", "ws_connected", "desired_markets",
"subscribed_markets", "markets_healthy", "markets_degraded", "last_event_age_s",
"queue_depth", "drops_total", "records_total", "bytes_today", "disk_free_bytes",
"segment_seq", "power": {"source", "percent"}}`
