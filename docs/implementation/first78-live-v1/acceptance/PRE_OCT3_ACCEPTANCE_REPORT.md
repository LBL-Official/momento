# Pre-October-3 acceptance report (2026-10-01; updated 2026-10-02 00:40 UTC)

## Release identity
Branch `main`; checkpoint `e96609d` plus uncommitted test/recon work (see ledger). Policy `7b37b039…a238`. Config hash on host `c7d03a3e…b4e`.
Toolchain Rust 1.98.0 (ARM64 build on throwaway builder, torn down). AWS account `895492487332`, `us-east-1`, instance `i-0f0849d5829476c31`, unit `momento-nba-001.service`.
Deployed binary `7e781d532f6964e77d9672fccdb8e604ed734bfe8324cc414431caab37a3fb1e`, mode `first78_live_v1`, contract `f7cd691b…`.
**Not yet on the host (committed locally, awaiting the builder cycle):** recon pagination hardening, the WAL-backed supervisor
(durable pipeline, torn-tail repair, config-hash check, quarantine-in-shadow), prioritized bounded ingest, rotating polling
(host still stops at 8 games per pass), latency instrumentation, Control Room authorization fields, per-trade evidence packages,
alert delivery/retry. The host binary `7e781d53…` still holds engine state **in memory only**.

## Readiness state: `PRE_PRODUCTION_ACCEPTANCE_BLOCKED`
Not blocked by engineering defects found so far. Blocked because (a) five OWNER_POLICY fields are unnamed (listed below), (b) in-game ESPN states (Q1–Q4, halftime, final) have not yet occurred live, (c) several acceptance items are NOT_BUILT (listed below). "Ready" is not claimed.

```
ARMED = false   EXECUTING = false   PRODUCTION_SUBMISSION = false (compiled out)
PRODUCTION_ORDER = none   PRODUCTION_FILL = none
```

## What this pass added (all local, tested; deploy pending)
1. **Durable supervisor.** Found that the deployed supervisor never used the replay WAL: hypothetical orders, holdings and
   FIRST78 history were lost on restart. Now every input is committed (fsync) before it is published or acted on, and the
   supervisor replays the log at start. Shadow and production share `Pipeline`; only the venue boundary differs
   (`ShadowBoundary` records WOULD_SUBMIT and never sends).
2. **Recovery behavior proven with 14 crash/fault scenarios** (simulated venue that outlives the crash). Mutation check:
   disabling the intent re-persist or the cancel re-issue makes exactly the expected 3 tests fail.
3. **Cancel liveness defect found by those tests:** a crash after `CancelSent` was committed left a live venue order that the
   engine waited on forever. Recovery now re-issues the cancel.
4. **Polling defect:** ESPN and quote refresh each stopped after 8 games in sorted order (13 mapped now, 16 on a full slate).
   Replaced with live/exposed-first rotation within a time budget.
5. Prioritized bounded ingest (Critical > Risk > Exposed > Market) with Gap-on-coalesce; telemetry on a separate drop-oldest queue.
6. Monotonic latency instrumentation, Control Room identity/authorization (all constants false), per-trade SIGNAL/FINAL evidence
   packages (create-exclusive, hashed), alert delivery with bounded backoff (journald channel).

## Failure principle matrix (fault tests; SIMULATED_ORDER)
| Scenario | New risk? | Hidden/false-flat? | Duplicate order? | Lost evidence/fill? | Converges |
|---|---|---|---|---|---|
| crash before commit | no | no | no | no (input re-polled) | yes |
| torn commit | no | no | no | partial row discarded | yes |
| commit, crash before outbox | no | no | no | intent re-persisted | yes |
| outbox, crash before send | no | no | no | sent once on resume | yes |
| Sending committed, never sent | no | no | no (new id only after proof of absence) | no | yes |
| timeout (created / not created) | no | no | no | found by client id | yes |
| venue ack, local lost | no | no | no | found at restart | yes |
| partial fill + downtime fill | no | no | no | all fills recovered | yes |
| crash during cancel | no | no | no | cancel re-issued | yes |
| duplicate fill/ack after restart | no | no | no | inert | yes |
| disk full / fsync failure | no (nothing published) | no | no | row replays as committed | yes |
| corrupt WAL / wrong policy or config | blocked | n/a | n/a | log set aside (shadow) / fail closed | operator |
| venue unreadable at recovery | no new entries | not invented | no | incident raised | on read |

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
| Crash/restart (engine state) | TESTED locally with fault injection; AWS host build still in-memory | ACC-FAULT-001..014 |
| Crash/restart (process) | TESTED on AWS shadow | clean restart + SIGKILL: heartbeat 5 s / 17 s, ESPN resumed 25 s / 37 s, ledger hash chain intact, state converged |
| AWS shadow | DEPLOYED, HEALTHY | 0 restarts besides tests; armed/executing/submits false |
| Alerts | TESTED (retry/backoff/restart); channel = journald only | ACC-ALERT-001. No Linear/Sunsama/paging credentials or sink exist |
| Performance | PARTIAL: instrumented locally, not yet measured on host | below |

## Test totals (cargo, locked): PASS 329 / FAIL 0 / IGNORED 1 / NOT_RUN 0
Ignored: `tests::real_candles_replay_through_cross_tracker` (needs recorded candle data).
By class: unit/fixture ≈ 300, fault injection 14, property (seeded, 400 seeds) 2, queue stress 7, recorded replay 1, live AWS procedures 3 (restart, SIGKILL, duplicate-writer), local live-public smoke 1, demo 0, live in-game shadow 0.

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

## NOT_BUILT / open engineering (not external blockers)
- **Deploy** of everything in "What this pass added" (needs the builder cycle; permission rule must be re-added by the owner).
- **`Input::Complete` has no live caller.** Settled trades never complete, so epoch completion counting (the 10-completion resize rule)
  and the FINAL evidence package cannot trigger in production. Needs Kalshi settlement ingestion -> reconciled completion.
- **WAL growth/replay time:** ~14 KB per 15 s tick on 13 games ≈ 80 MB/day, ~155k rows/day; replay at restart is linear in log size.
  Needs snapshot + tail replay before multi-day runs (host has ~5 GB free). Plan to compact before ~Oct 10.
- Config-hash coupling: any config-file change on deploy makes the old WAL untrusted (shadow: set aside and restart fresh, P0 alert).
  Intended for production (rule changes must be deliberate) but needs a documented operator procedure.
- Production send path is not wired (compiled out by design); `Pipeline::send_submit` is exercised only against the simulated venue.
- Clock regression / wall-time step backwards makes `feed` return `EVENT_TIME_REGRESSION` and the supervisor exits (fail-closed; systemd restarts).
- Mapping-ambiguity fixture matrix, engine-level ESPN clock/period regression, disk-full for the non-WAL ledgers, Linear/Sunsama sinks.
- Performance on host for decision-path metrics (instrumented; needs a live game / the deployed build).
- In-game live shadow evidence (waiting on games: first is MIA @ TOR 2026-10-03 23:00 UTC).

## OWNER_POLICY blockers (keep ARMED false)
Session boundary / 8-trade count; entry reprice timing and lifetime; deterioration comparator; hedge timeout/retry limits; exposure/drawdown limits. Also owner authorization to compile in a production adapter and `ENABLE_LIVE_TRADING`.

## Requires October 3 production evidence (cannot be proven earlier)
First real Kalshi production ACK; real partial fill; real fee on a production fill; real liquidity/slippage at ~$3.47 per-trade budget; settlement. PRODUCTION_ORDER / PRODUCTION_FILL remain none until a genuine eligible signal occurs after arming.
