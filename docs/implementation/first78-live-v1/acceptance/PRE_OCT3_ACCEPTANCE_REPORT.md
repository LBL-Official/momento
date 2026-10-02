# Pre-October-3 acceptance report (2026-10-01, updated 23:45 UTC)

## Release identity
Branch `main`; checkpoint `e96609d` plus uncommitted test/recon work (see ledger). Policy `7b37b039…a238`. Config hash on host `c7d03a3e…b4e`.
Toolchain Rust 1.98.0 (ARM64 build on throwaway builder, torn down). AWS account `895492487332`, `us-east-1`, instance `i-0f0849d5829476c31`, unit `momento-nba-001.service`.
Deployed binary `7e781d532f6964e77d9672fccdb8e604ed734bfe8324cc414431caab37a3fb1e`, mode `first78_live_v1`, contract `f7cd691b…`.
Note: the recon pagination hardening and new tests added after deploy are **not on the host** (host runs the pre-hardening recon; behavior is a strict superset of checks).

## Readiness state: `PRE_PRODUCTION_ACCEPTANCE_BLOCKED`
Not blocked by engineering defects found so far. Blocked because (a) five OWNER_POLICY fields are unnamed (listed below), (b) in-game ESPN states (Q1–Q4, halftime, final) have not yet occurred live, (c) several acceptance items are NOT_BUILT (listed below). "Ready" is not claimed.

```
ARMED = false   EXECUTING = false   PRODUCTION_SUBMISSION = false (compiled out)
PRODUCTION_ORDER = none   PRODUCTION_FILL = none
```

## Capability table
| Capability | Status | Evidence |
|---|---|---|
| FIRST78 reducer | TESTED | ACC-FIRST78-001..005 (threshold, single admission, window edges, late attach, earlier touch) |
| ESPN (pregame) | CONNECTED live | 8 polled / 8 applied / 0 errors on host after each restart; ACC-ESPN-002 recorded replay |
| ESPN (Q1–Q4, HT, final, OT, delayed) | NOT_OBSERVED live | no game in progress yet; fixtures only for the parser |
| Mapping | DEPLOYED | 13 VERIFIED, 3 AMBIGUOUS (Oct 20 not on ESPN). Persists across restart/SIGKILL |
| Kalshi market data | CONNECTED | 16 open KXNBAGAME events seen by host; public GET p50 38 ms |
| Account recon | RECONCILED read-only | cash 579782 centicents ($57.9782), clean, epoch 1 start equity 5797c, budget 347c. Pagination fixture tests (not yet deployed) |
| Sizing / epochs | TESTED | sizing_epoch.rs; V1 reads reconciled equity only |
| Fractional accounting | hundredths ledger; fractional submit unsupported | pre-existing tests; not extended this pass |
| Order lifecycle (book level) | TESTED | strategies/nba/tests/orders.rs (35): ack, reject, UNKNOWN, dup ack/fill, cancel/fill race, late fill, amend ambiguity |
| Hedge lifecycle | TESTED | hedge sizing, partial, cancel + late fill, unknown-blocks-hedge; ACC-HEDGE-001, ACC-RACE-001/002 |
| 25→1 ladder | TESTED (SIMULATED_FILL) | ACC-LADDER-001..004: partials, zero-fill to floor, timeout, flat-stop |
| Residual sizing after every fill | TESTED | ACC-PROP-001: 300 seeds x 250 steps, 1334 IOCs, 616 partial, 220 flat-after-exit |
| Duplicate fills / replay convergence | TESTED | ACC-PROP-002 |
| Duplicate writer | TESTED locally and on AWS | lease test; host probe refused `ALREADY_RUNNING` exit 78, 1 process |
| Crash/restart | TESTED on AWS shadow | clean restart + SIGKILL: heartbeat 5 s / 17 s, ESPN resumed 25 s / 37 s, ledger hash chain intact, state converged |
| AWS shadow | DEPLOYED, HEALTHY | 0 restarts besides tests; armed/executing/submits false |
| Alerts | NOT_TESTED live | outbox/alerts code exists; no delivery path exercised |
| Performance | PARTIAL | below |

## Test totals (cargo, locked): PASS 298 / FAIL 0 / IGNORED 1 / NOT_RUN 0
Ignored: `tests::real_candles_replay_through_cross_tracker` (needs recorded candle data).
By class: unit/fixture ≈ 280, property (seeded, 400 seeds) 2, recorded replay 1, live AWS procedures 3 (restart, SIGKILL, duplicate-writer), demo 0 this pass, live in-game shadow 0.

## Performance (AWS t4g.nano, LIVE_PUBLIC_MARKET; evidence/2026-10-01_aws_perf_LIVE_PUBLIC_MARKET.txt)
| Metric | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|
| ESPN summary GET (full request) | 30 | 81.9 ms | 152 ms | 199 ms | 199 ms |
| ESPN scoreboard GET | 20 | 49.8 | 100 | 105 | 105 |
| Kalshi public events GET | 30 | 38.5 | 48.6 | 49.9 | 49.9 |
| append + fsync 512 B, state volume | 300 | 1.97 | 2.10 | 2.25 | 5.99 |
Process: RSS 17.7 MB, 0.6 % CPU, 1 thread, 412 MB host RAM total, queue depth 0, outbox 0, 38 % disk.
**Not measured (no live games / not instrumented):** signal→intent, sports+quote join, strategy decision, intent→venue boundary, fill→holdings, Systimo projection, queue age under load. The ledger `received_ms`/`committed_ms` fields are identical on every row, so they are **not** latency evidence. Needs instrumentation before Oct 3.

## Authentic real-world evidence vs simulation
Real: host ESPN pregame polling, Kalshi public discovery, signed read-only account recon, restart/SIGKILL/duplicate-writer behavior, network and fsync timing.
Simulated (labelled SIMULATED_FILL / FIXTURE): ladder, race, property, order-state tests. No demo orders run this pass.

## NOT_BUILT / not done (engineering, not external blockers)
- Process-kill fault injection at each persist/send/ack point (V1 send path is compiled out; WAL/outbox torn-tail and replay tests exist).
- Queue/backpressure stress and priority ordering (fills > recon > entry); disk-full / fsync-failure / corrupt-state; ESPN regression/clock-regression fixtures at engine level; mapping-ambiguity fixture matrix (duplicate candidates, reversed home/away).
- Control Room authorization fields and per-trade evidence package + milestone reports (§26, §29–30); alert delivery test.
- In-game live shadow evidence and in-game ESPN state verification (waiting on games: first is MIA @ TOR 2026-10-03 23:00 UTC).
- Performance instrumentation for decision-path latencies.

## OWNER_POLICY blockers (keep ARMED false)
Session boundary / 8-trade count; entry reprice timing and lifetime; deterioration comparator; hedge timeout/retry limits; exposure/drawdown limits. Also owner authorization to compile in a production adapter and `ENABLE_LIVE_TRADING`.

## Requires October 3 production evidence (cannot be proven earlier)
First real Kalshi production ACK; real partial fill; real fee on a production fill; real liquidity/slippage at ~$3.47 per-trade budget; settlement. PRODUCTION_ORDER / PRODUCTION_FILL remain none until a genuine eligible signal occurs after arming.
