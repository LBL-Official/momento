# Tennis FIRST80 -> 85 / 65: prospective study (`TENNIS_FIRST80_85_65_V1`)

Research / **SHADOW** execution only. No order, no credential in this code, no change to NBA / NCAAB / FIRST78_67 / FIRST80_40 / sizing / risk / production.

Read `PREREGISTRATION.md` first: it is the contract. `WAREHOUSE_RECON.md` records what tennis data already existed (not enough).

## What it measures

1. **Structural**: does the YES midpoint reach 85 before 65 after FIRST80? (midpoint only, never a fill)
2. **Executable**: would a post-only 79->80 maker bid actually have filled before the market escaped, did the resting 85 sell fill, and what did the 65 taker stop really cost?
3. **Capacity**: how much of that survives at ~1,250 contracts after queueing, fees and slippage?

A market that jumps 79 -> 90 without a provable fill is **NO TRADE** (`RIP_THROUGH_80_NO_FILL`), never a winner. A candle that contains both 80 and 85 is `ENTRY_TARGET_SAME_BAR_UNCONFIRMED`. `AMBIGUITY_REPORT.md` quantifies the false wins a one-minute-candle backtest would have reported on the same data.

## Layout

```
PREREGISTRATION.md          the frozen contract           WAREHOUSE_RECON.md   existing tennis data
FREEZE.sha256 / FREEZE.json hashes + study start          CHANGELOG_AFTER_FREEZE.md
src/tfx/                    config fees statsx classify phase book events spec
                            stream (tape -> events)  lifecycle (SHADOW_QUEUE_V1)  pathtrack candles micro
                            match_engine  aggregate  reports  ledger  runner  study
                            discovery livestate kalshi_pub agent  (ingestion)   coverage  freeze  replay_cli
src/vendor/momento_archive/ pinned copy of the archive modules (VENDOR_SOURCE.sha256)
tests/                      scenario, stream, ingest, e2e and unit tests (>= the 30 required cases)
tools/                      build/install collector, launchd plists, run_all.sh, backfill
```
Generated (never hand-edited): `signal_ledger.parquet`, `trade_ledger.parquet`, `match_ledger.parquet`, `capacity_ledger.parquet`, `aggregate_results.json`, `REPORT.md`, `DATA_COVERAGE.md`, `EXECUTION_QUALITY.md`, `ORDERBOOK_ANALYSIS.md`, `AMBIGUITY_REPORT.md`, `CAPACITY_REPORT.md`, `TOUR_BREAKDOWN.md`, `checkpoints/`.

## Run

```bash
# tests (pinned interpreter: the ROLLER venv, Python 3.14)
cd research/tennis_first80_85_65_prospective && ../../ROLLER/.venv/bin/python -m pytest tests -q

# analyse whatever the collector has captured so far (deterministic; reads the archive root only)
tools/run_all.sh                       # tests + study + freeze verification
../../ROLLER/.venv/bin/python -m tfx.study --root ~/MomentoArchive/tennis-2026-27

# why was (not) a trade counted?
research/replay_tennis_first80 --market KXATPMATCH-26OCT07XXXYYY-XXX

# coverage monitor (what is discovered, ingesting, gapped, missed)
../../ROLLER/.venv/bin/python -m tfx.coverage --write
```
(`PYTHONPATH=src` is needed when invoking `-m tfx.*` from the study directory.)

## Collection (autonomous)

Two cooperating processes, both append-only and crash-safe:

* **`momento-tape`** (Rust, unmodified from `research/kalshi_archive/collector`): WebSocket market data -> `tape/kalshi/` with sequence-gap detection, resnapshot, reconnect with backoff, heartbeat `health/collector.json`.
* **`tfx.agent`**: discovery of every Kalshi tennis match-winner event (registry v1 -> the collector subscribes), per-series fee snapshots, and a `/live_data/batch` poller (10 s) recorded verbatim to `tape/rest/`; heartbeat `health/tennis_agent.json`.

`tools/install_launchd.sh` generates the two launchd jobs (`KeepAlive`); it is **not run automatically** because the collector needs your Kalshi API key file (`--secret FILE`) and installs persistent services. See `tools/DEPLOY.md`.

## Conventions

Prices are integer e4 (1c = 100); quantities hundredths of a contract; midpoint is `mid2 = bid + ask` (twice the midpoint, never rounded). Tier / surface are derived at report time from the raw Kalshi names. Every ledger row carries `sample` (`PROSPECTIVE` | `PRE_STUDY_EXPLORATORY`), tape record references and data-quality flags; nothing is silently dropped.
