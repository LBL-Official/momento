# 25. Operational Runbooks

- **Backfill injury reports**: `POST /api/availability/injury-reports/backfill?seasons=2025-26,2024-25` (four slots per game date; ~0.4 s per file; resumable, idempotent). Status: `GET /api/availability/status`.
- **Rebuild status history** after a parser change: bump the normalizer behaviour, re-ingest the affected dates (`POST /api/availability/injury-reports/day?date=`), `rebuild_history` runs automatically per backfilled season.
- **Train / backtest rotation**: `POST /api/rotation/backtest?season=2025-26&max_test_games=80` (trains the split model if missing); `GET /api/rotation/backtest`.
- **Live game day**: `POST /api/live/archive/start` once games are live (polls the scoreboard every 20 s, archives box + play-by-play with receipt times, freezes each game's Q1 snapshot and forecast; `GET /api/live/archive/status`).
- **Verify a forecast**: `GET /api/rotation/forecast/{gid}`, then `GET /api/rotation/labels/{gid}?reveal=true` for evaluation, `GET /api/rotation/parity/{gid}` for the shadow check.
- **Restart the API**: ingestion / backfill jobs stop and resume from checkpoints; the DuckDB file is single-writer.
