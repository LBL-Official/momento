# Changes after the freeze

Every change to a file listed in `FREEZE.sha256` after the freeze must be logged here (`python -m tfx.freeze verify` reports any changed
file that is not named below). A change to any strategy-material item of `PREREGISTRATION.md` (sections 3, 7, 8, 9, 10, 13) is NOT an
amendment: it is a new version with a new freeze, a new git hash and a new prospective sample.

| # | date (UTC) | file | change | why | outcome statistics viewed before? |
|---|---|---|---|---|---|
| 1 | 2026-10-07 | `src/tfx/match_engine.py`, `tests/helpers.py`, `tests/test_stream.py` | `_first_obs_is_prematch`: replaced "first poll ever is PRE and within 300 s of the first book observation" with "the poll immediately before the first book observation is PRE and <= 45 s old, and the next poll does not already show play". Fixtures now keep confirming PRE after the first book, as the real 10 s poller does; two regression tests added | BUG: the old rule would have excluded EVERY match as `DISCOVERED_AFTER_START` whenever the live-state poller started more than 5 minutes before the collector's first book snapshot (agent started first, or a collector restart). Eligibility labelling only; no threshold, fill rule or outcome definition changed | NO (no prospective data exists; capture has not started) |

## Disclosure (not a change to a frozen file)

* **2026-10-07, after the freeze:** `context/historical_candle_context.py` was run on the Momento warehouse (ATP/WTA tour one-minute candles, 2025-06 -> 2026-09-12). It computed NAIVE candle outcomes (entry/target/stop at the frozen 80/85/65) and the same-bar ambiguity share, on a HISTORICAL, candle-only, pre-study sample with no in-play gate. Result file: `context/HISTORICAL_CANDLE_CONTEXT.md`. It is `PRE_STUDY_EXPLORATORY`, is never merged into the prospective sample, and changed no threshold, rule or code. From this point any amendment must state that these historical outcome statistics had been viewed.
