# NBA-Native Optional Data Enrichment

`readiness/enrichment_probe.py` probes the public NBA Stats endpoints for aggregated player tracking (touches, drives, catch-and-shoot, rebounding chances) and hustle statistics with one plain GET each (honest client identification, 8 s timeout, no impersonation, no proxy, no other sites). Result: `state/readiness/enrichment_probe.json`, dashboard **Live → Optional NBA Stats enrichment**.

Rules if an endpoint is reachable: optional enrichment only; season / game aggregates, not optical event data; a game's own tracking totals are post-game information and never a Q1-ending feature; a backfill and a chronological ablation must show incremental value before any model uses it. The core play-by-play system never depends on these endpoints.
