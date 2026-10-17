# Historical Replay Integrity

## Tiers

| tier | meaning | where it applies |
|---|---|---|
| A | strict observed-as-of: every input has a receipt record at or before the cutoff | live archive (2026-27) |
| B | verified publication: injury reports by slot time; Q1 events by feed wallclock + 45 s | 2019-20 → 2025-26 |
| C | reconstructed: no injury-report coverage; availability from Q1 observation + prior rosters | 2015-16 → 2018-19, games without reports |
| cold_start | no earlier season for the model family | first season of each era (benchmarks) |
| oracle | hindsight diagnostic | never served |

Modes (`metrics.pit`): `completed_game` (default), `strict` (finalization + 30 min), `reconstructed_intragame` (event wallclock + 45 s), `retrospective` (diagnostic). Every answer carries the mode, the max eligible observation and `certified_zero_leakage: false`.

## Reconstruction tiers vs replay tiers

`game_quality.eligible_strict` (liveData, finalization wallclock, every invariant and tolerance passed) and `eligible_reconstructed` (invariants passed within documented tolerances) are orthogonal to replay tiers; the acceptance summary reports both.

## Limitations recorded, not hidden

Correction time is unavailable for historical feeds (single archived snapshots); the 45 s latency is a documented assumption; ESPN event wallclocks are the only timestamps for 2015-19; Q1-complete is required for a snapshot (incomplete Q1 is a stated limitation on the snapshot).
