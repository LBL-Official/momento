"""STRYKE backend: NBA play-by-play reconstruction, advanced metrics, lineup intelligence, conditional shot models.

Layers (see docs/ARCHITECTURE.md):
    sources/      network adapters (NBA liveData mirror, image CDNs) + integration status; nothing is fabricated
    ingest/       raw-first store (gzip JSON per game) and backfill jobs with persisted progress
    reconstruct/  liveData actions -> events, lineup stints, possessions, shot taxonomy, reconciliation checks
    store/        DuckDB analytical store (one table per reconstructed object), idempotent per game
    metrics/      documented formulas (registry.py is the single source of truth for the methodology page)
    lineup/       starting-five verification / projection and bench rotation ordering
    models/       conditional usage, shot selection, shot make, hot-zone scoring, calibration, simulation feature service
    live/         scoreboard poller, partial-game reconstruction, server-sent events
    api/          FastAPI app (loopback only)
"""
__version__ = "0.1.0"
