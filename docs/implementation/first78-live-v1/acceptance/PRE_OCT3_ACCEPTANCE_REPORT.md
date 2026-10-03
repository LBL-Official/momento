# Pre-October-3 acceptance report — final host evidence (2026-10-03 ~01:25 UTC / 2026-10-02 18:25 PDT)

## Update 2026-10-03 07:30Z — release `8690635`, binary `beae5282…3269` (supersedes the "shadow only, orders compiled out" posture below)
The V1 line is now production-capable behind a runtime authorization file bound to the exact binary/policy/config/contract hashes (`authz.rs`); ARMED is
derived each tick, never a flag. History: `24ec2235…` was armed 06:23Z (all 23 gates passing, `FINAL_ARMING_GATE_REPORT.md`, verdict NO on two items);
`beae5282…` replaces it and fixes both: **(1)** entry repricing is book-driven, not a 1 s timer ladder; **(2)** the engine clock is wall-anchored OS-monotonic.
Deploying changed the binary, policy and contract hashes, so the old authorization no longer binds: the host is **disarmed, shadow, `feed_authority = REST`**,
until the owner writes a new authorization (WAL set aside to `quarantine-policy-v3-*`, no trades or history lost: nothing had traded).
Also in this release: fast REST (tiered, concurrent, rate-budgeted from `GET /account/limits`: Basic, 200 read tokens/s), ESPN scoreboard consolidation,
WebSocket shadow feed with canonical books and strict sequence validation, REST-vs-WS first-touch comparison tapes and daily reports, an event-driven decision
path (switchable, default off), grouped WAL fsync (intent rows always fsynced first), outbox without fsync, staged-order lookup-first on resume, ESPN/recon worker threads,
and the MLB-vs-NBA fast-path audit and benchmark (`MLB_FAST_PATH_TO_NBA_V1.md`). Tests: strategy crate 177+ pass; nba-001 216 pass (+5 ignored benchmarks); workspace green.
Verified on the host this session: SIGKILL recovery on the deployed binary (torn tail repaired, seq continued), duplicate writer refused (exit 78), chrony synchronized,
fast-tier cadence p50 1.0 s / p95 1.19 s (load test), WS 48/48 books synced with 0 gaps, scratch WS-authority soak (book event → reducer p50 0.18 ms).
Open: first real game evidence (FIRST78 touch tape, live Q3 cadence, real settlement row, real 25→1 exit on a position); WS promotion gates (see the MLB doc §7).


All evidence below was collected **on the AWS host running the new binary**. Local numbers are labelled local.

```
DEPLOYED = true   HEALTHY = true   ESPN_CONNECTED = true   KALSHI_CONNECTED = true
ACCOUNT_RECONCILED = true   MAPPINGS_ACTIVE = true   POLLING_CONTINUOUSLY = true
ARMED = false   EXECUTING = false   PRODUCTION_SUBMISSION = false
PRODUCTION_ORDER = none   PRODUCTION_FILL = none
READINESS: PRE_PRODUCTION_ACCEPTANCE_BLOCKED   (only the five OWNER_POLICY fields + production authorizations; nothing engineering-open blocks shadow)
```

## Source and release identity
| Item | Value |
|---|---|
| Branch | `main` (local, not pushed) |
| Source commit built | `d6a858d0dfa6d83a6a4d9cb871f02362c7805db8`; tree clean for every shipped directory (only unrelated untracked files and `research/systimo/state/sessions.json` differ) |
| Cargo.lock sha256 | `1d1ddfeb0e52b2555430e8427983ac494af57a095a6a73106379229f9a12928d` (unchanged) |
| Toolchain | Rust 1.98.0 (pinned), built on a throwaway c7g.xlarge AL2023 ARM64 builder; builder terminated and role/instance profile/source upload deleted **before** deploy |
| **Deployed binary SHA-256** | **`bf6cdc4becf0a7d437305daddf68a5bad815e7f9d52e61a94dc12f8053bffb78`** (`build=nba001-20261003T010812Z`) |
| Verified on host | `sha256sum /usr/local/bin/momento-nba-001` = `status.json binary_sha256` = Control Room `identity.binary_sha256`; `identity.git_sha` = `d6a858d0…` |
| Contract / mode | `execution_contract_v1.json` sha `f7cd691b909e…`; `mode=first78_live_v1`; `production_orders_compiled=false` |
| Previous binaries kept | `.bak` for `e5012339…` (one deploy ago), earlier ones superseded |
| Commits this pass | `6fc872e`, `f349098`, `e15b53c`, `6d14ef9`, `4bd3aec`, `d6a858d` (+ docs commits); previous `8a2ffe9`, `07e5ec8` |
Temporary builder permission: not present this time (grant was in-app), nothing to remove; no `.claude/settings.local.json` exists.

## Host (account `895492487332`, `us-east-1`, `i-0f0849d5829476c31`, t4g.nano 412 MB)
| Item | Value |
|---|---|
| Unit | `momento-nba-001.service` active/running, `UnitFileState=enabled`, `Restart=always`, `RestartUSec=10s`, `RestartPreventExitStatus=78`, `StartLimitIntervalUSec=0`, `NotifyAccess=main`, **`WatchdogUSec=5min`** |
| Watchdog | `WatchdogTimestampMonotonic` advancing across two samples 12 s apart (3430322663574 → 3430333762881): the supervisor is pinging |
| State after tests | PID 1916862, `NRestarts=1` (the deliberate SIGKILL), active since 2026-10-03 01:18:45 UTC |
| Memory / disk | RSS ~9.4 MB (`MemoryMax` 96 MB), 237 MB available, 5.0 GB disk free; no scratch dirs left |
| Autonomy | systemd unit on EC2; survives SSM/SSH disconnect, laptop sleep, local internet loss and Claude closing |
| MLB/WNBA | `momento-live.service` masked; `momento-demo@mlb-002..005` stopped/disabled; `momento-demo@atp-001` running (ATP, demo) |

## Verification checklist (host, new binary)
| # | Check | Result | Evidence |
|---|---|---|---|
| 1 | WAL active | **PASS** `wal_seq 6450` after ~2.7 min, healthy, `repaired_tail_bytes 0`; replay across restarts continues the sequence (7256 → 7470 → 7618); **no quarantine** on this deploy | `…_steady_state_and_snapshot_proof.txt` §F, `…_restart_and_sigkill.txt` |
| 2 | Snapshotting active | **PASS (proven on the host binary with a scratch instance, separate state dir, no secret, public reads only, threshold lowered via `MOMENTO_NBA_WAL_COMPACT_ROWS=150`)**: snapshots at seq 172 and 392, 2 archives, `snapshot.json`+`snapshot.prev.json`, schema `first78_wal_snapshot_v1`, checksummed, 24 games; restart **recovered from snapshot 392**, tail replayed, took another at 559. The *main* service has not reached its real threshold (16 MiB / 30 000 rows, ~2–5 h) yet; its first compaction is still to be observed. | §I |
| 3 | 24-game rotating polling | **PASS** `mapped_games 24`, `games_polled_per_cycle 24` (ESPN and quotes), `never_polled 0`, `failing_* []`, `max_poll_age 5.74 s`, rotation period 1 cycle. Live/exposed poll age `NO_SUCH_GAMES` (nothing live yet) | §C |
| 4 | Corrected MIA@TOR orientation | **PASS** `espn_team_ids [14,28]` = `momento_team_ids [MIA,TOR]` = tickers `[-MIA,-TOR]`; home 28 (TOR), away 14 (MIA); ESPN `401902644`; start 2026-10-03T23:00Z; PRESEASON; old home-first row discarded and regenerated | §D |
| 5 | Settlement ingestion wired | **WIRED, no real settlement observed**: Control Room `settlement.state=OBSERVED`; reconciliation reads `GET /portfolio/settlements` (`settlements_read 0` — the account has none in the 7-day window); evaluator runs every reconciliation. First real completion will be the first live proof; fixtures follow the documented API schema | §E |
| 6 | Watchdog / restart semantics | **PASS** watchdog 5 min active and pinged; `Restart=always`; 78 only for true stops (duplicate writer refused with exit 78); SIGKILL restarted in 14 s; unlimited start burst | §H, restart evidence |
| 7 | Control Room fields | **PASS** identity (binary, build id, git sha, host, mode), authorization (all `false`), runtime, polling, 24 per-game ESPN/Kalshi/FIRST78 entries, execution, risk, queue, durability, settlement, alert delivery, latency; unsupported values say `UNAVAILABLE…` | §B |
| 8 | Restart + SIGKILL recovery | **PASS** clean restart: heartbeat/ESPN/account clean in **13/14/14 s**; SIGKILL: restarted in **14 s**, fully resumed in **23 s**; state, mapping, epoch, cash preserved; ledger hash chains intact (development 694 rows, transitions 168 rows) | restart evidence |
| 9 | Account reconciliation | **PASS** cash **579782 centicents = $57.9782**, `portfolio_value 0`, positions 0, resting 0, fills read 235, `non_get_sent=false`, clean, age ~28 s; duration p50 201 ms / max 245 ms | §E, §G |
| 10 | ESPN / Kalshi polling | **PASS** 0 errors for both; REST, 5 s tick; Kalshi `sequence_state UNAVAILABLE_NOT_A_STREAM` | §C |
| 11 | Duplicate writer | **PASS** second instance: `ALREADY_RUNNING`, exit 78, 1 process | restart evidence |
| 12 | Restart-gap rule | **PASS** 3 `SUPERVISOR_RESTART` Gap rows committed (deploy, clean restart, SIGKILL); pregame histories re-established each time (24/24) — in-game games would become uncertain by design | `…_state_after_tests.txt` |
| 13 | Duplicate economic intent | **PASS** outbox empty, `would_submit 0`, no orders (none can exist in shadow) | restart evidence |

### The previous deploy quarantined the WAL (disclosed)
When the binary before this one was installed, the policy schema had changed, so the old log failed its policy-hash check and was **set aside, not deleted** (`replay.jsonl.quarantined-1790989126095`, 2.8 MB; outbox and genesis likewise). A fresh log started, a **P0 alert `wal-quarantined` was raised and delivered to the journal** (this also proved the alert path on the host), and pregame history was re-established (24/24). The final deploy changed no policy field, so it replayed the existing log with no quarantine. **Any deploy that changes the policy schema resets history: deploy only before a slate.**

## Feeds, mappings, account
| Item | Value |
|---|---|
| Mapped / VERIFIED / AMBIGUOUS | 27 rows: 24 VERIFIED, 3 AMBIGUOUS (Oct 20 games not on ESPN yet; refused, never entry eligible). No REJECTED class exists; ambiguity is the refusal state. |
| Oct 3 game | `KXNBAGAME-26OCT03MIATOR` ↔ ESPN `401902644`, MIA (away 14) @ TOR (home 28), PRESEASON, contracts `-MIA`/`-TOR`, `exchange_index 3`, mutually exclusive, "If Miami wins … resolves to Yes". Only game on Oct 3 UTC; 23 others Oct 4–8. |
| FIRST78 | 24/24 history COMPLETE, 0 first touches, 0 blocked reasons |
| Account | $57.9782 (not $20), clean; epoch 1 start equity 5797 c, budget 347 c (6%); available collateral = cash; hedge reserve `UNAVAILABLE_NOT_MODELLED_IN_V1` |
| Oldest/newest feed age | ESPN ≤ 5.74 s, Kalshi ≤ 5.84 s (poll cycle), account recon age ~28 s |

## Persistence on the host
WAL `/var/lib/momento/nba-001/replay.jsonl` (3.4 MB at seq 6450; ~1.4 MB/10 min), snapshot logic proven (above), archive retention 24 h, ledgers (execution, portfolio, development, `game_transitions.jsonl`) hash-chained, `evidence/` empty (no trade yet).

## Host performance (monotonic clocks; n over the process window)
| Path | n | p50 | p95 | p99 | max |
|---|---|---|---|---|---|
| strategy decision | 1015 | 0.057 ms | 0.148 | 0.172 | 0.219 |
| durable commit (WAL write+fsync) | 1015 | 2.047 ms | 2.229 | 2.494 | 5.158 |
| input → decision (incl. sports+quote join) | 996 | 2.265 ms | 4.564 | 4.837 | 7.353 |
| queue age | 1014 | 0.001 ms | 2.424 | 2.603 | 4.901 |
| reconciliation call | 4 | 201.2 ms | 245.5 | 245.5 | 245.5 |
| signal → durable intent | 0 | `NO_REAL_OBSERVATION_YET` | | | |
| durable intent → venue boundary | 0 | `NO_REAL_OBSERVATION_YET` | | | |
| fill → holdings | 0 | `NO_REAL_OBSERVATION_YET` | | | |
Earlier host network/fsync measurements (ESPN p50 82 ms / p99 199 ms, Kalshi p50 38.5 ms, fsync p50 2.0 ms) still apply. Queue on host: depth 0, dropped 0, gaps injected 0, critical drops 0.

## Tests (cargo, `--locked`): PASS 376 / FAIL 0 / IGNORED 2 / NOT_RUN 0
Ignored: `real_candles_replay_through_cross_tracker` (needs recorded candles) and `big_replay_memory_stays_flat` (manual; 20 000 rows replayed in 593 ms, RSS 6 → 16 MB).
Classes: fault injection (pipeline 16, snapshot crash points 8×2, storage faults 6), property 2 (400 seeds), queue stress 7, settlement + ten-completion epoch 12, ESPN/sports matrix 14, mapping 7, simulated-venue ladder/race 20, live host procedures (restart, SIGKILL, duplicate writer, scratch snapshot) 4.

## Defects found and fixed this pass (all with regression tests)
1. Account freshness reused the 5 s sports bound → ~90% of genuine first touches (terminal) would have been blocked. Now `account_max_age_ms` 120 s (**owner review**).
2. Inputs applied in an end-of-tick batch → quotes looked stale → FIRST78 history lost in-game. Now fetch→apply per game, books before ESPN.
3. MIA@TOR (any game with the home team second) stored team ids home-first against ticker order. Fixed, old rows distrusted.
4. Polling starvation (8-game cut, then budget cut). Rotation cursor follows what was served.
5. Fatal errors exited 78 and `RestartPreventExitStatus=78` would have ended observation; now only true stops do. Added watchdog, unlimited start burst.
6. Ledger/outbox appends not atomic (torn bytes glued to the next row; crash blocked next start). Shared durable append.
7. Engine refusals killed the supervisor; now logged, observation continues.
8. ESPN `final→Q4` accepted, provider timestamps ignored, regression did not close entry on open trade.
9. Repeated `Complete` overwrote the settlement fingerprint.
10. WAL replay loaded the log into memory (now streams: 16 MB peak).
11. In-game history survived unobserved time (outage or restart). Quote-gap (30 s, **owner review**) and restart-gap rule.
12. **Found by this host verification:** my compaction-threshold override was never wired (a reflowed edit silently no-op'd); the scratch proof failed, I fixed it with tests and re-proved it on the host.

## Remaining engineering
1. First real compaction of the main service (threshold not reached yet) — expected within hours; observe, no action.
2. In-game ESPN states, the transition ledger on real Q1–Q4/halftime/final payloads, first real settlement row — only Oct 3 can supply them.
3. REST polling cannot see a touch that reverses between polls (granularity 5 s); a websocket feed is the real fix.
4. Hedge timeout/retry behaviour and drawdown breaker are not built (owner decisions).
5. Fractional production holdings remain unsupported for submit.

## External / policy blockers
- **OWNER_POLICY** (block ARMED only): five fields in `OWNER_DECISION_PACKETS.md`; review of the engineering defaults listed there (`account_max_age_ms`, `max_quote_gap_ms`, 5 s tick, retention).
- **OWNER_AUTHORIZATION:** production adapter compile-in, `ENABLE_LIVE_TRADING`, first canary — not part of this pass.
- **HOST HYGIENE (owner):** `chronyd` dead since Sep 16 (OOM-killed); clock within ~1 s of Kalshi/ESPN/AWS Date headers. `sudo systemctl restart chronyd`; consider an instance larger than 412 MB.
- **ALERTING:** `HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED` (no SNS topic, alarm, webhook or chat connector). Alerts persist, retry and reach the journal; execution never depends on any sink.
- PRODUCTION_ONLY_EVIDENCE: first real ACK, fill, fee, settlement.

## Operating rule for tonight and tomorrow
Leave `momento-nba-001.service` running. **Do not restart or deploy during live games before Q3**: in-game history cannot be rebuilt and a restart makes it uncertain by design. The service is already observing every mapped game from pregame, so FIRST78 history for MIA @ TOR (tip 23:00 UTC) accumulates from now.

## OCT_3_SHADOW_STATUS (host, binary bf6cdc4b…)
```
SERVICE_RUNNING = true
ESPN_POLLING = true               (24/24 games per cycle, 0 errors)
KALSHI_POLLING = true             (REST, 5 s tick, 0 errors)
MAPPINGS_VERIFIED = 24            (MIA @ TOR correct orientation; 3 Oct-20 rows AMBIGUOUS and refused)
FIRST78_HISTORY_RECORDING = true  (24/24 complete; durable via WAL; restart-gap rule live)
ACCOUNT_RECONCILED = true         ($57.9782, clean, age ~28 s)
WAL_ACTIVE = true
SNAPSHOT_ACTIVE = true            (proven on the host binary; main service not yet at threshold)
CONTROL_ROOM_ACTIVE = true        (/var/lib/momento/nba-001/v1_control_room.json)
ALERT_PIPELINE_ACTIVE = true      (durable + journal + retry; HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED)

ARMED = false
EXECUTING = false
PRODUCTION_SUBMISSION = false
```

## Addendum 2026-10-03 — production hardening V2 (execution safety)
Strategy frozen; policy hash unchanged. New acceptance evidence (class FIXTURE / SIMULATED_FILL unless noted):

| Item | Evidence |
|---|---|
| Finite 25→1 ladder, floor exhausted ⇒ P0 + global entry block | `live_v1_exits.rs` (incl. randomized bounded/monotone/never-oversell property) |
| No optimistic depth; comparison Available/Unavailable | `oct3_policy.rs` economic-comparison tests |
| Write-side rate governor P0–P4, 429, deferral without duplicates | `writegov.rs` unit tests, `pipeline::governor_tests` |
| Portfolio loss breaker mechanism (thresholds NOT set) | `oct3_policy.rs` breaker tests (realized, open+realized, no auto re-arm, restart, DST session, deposit, epoch reset, inert when unset) |
| Human alert delivery path | `alerts.rs` tests; **no destination configured** |
| Fractional quantity = whole-contract only, fail closed | `venue.rs` doc/constant, runtime P0 on fractional holdings, `settlement` UNSUPPORTED_PRECISION tests |
| Deploy guard `DEPLOY_ABORT_LIVE_EXPOSURE` | `deploy/test_nba001_deploy_guard.py` (6 cases), `oct3_policy::the_deploy_guard_report…` |
| 25 invariants, adversarial model-based | `live_v1_adversarial.rs` (seeded, deterministic, 3 suites) + 12 mutation runs, all killed |
| Fee schedule + per-fill fee audit | `feeverify.rs` tests with live KXNBAGAME fixture; `oct3_policy` fee-audit test |
| Evidence class follows process mode; scaling checkpoints | `evidence.rs` tests |
| Crash matrix | `pipeline::fault_tests` 17/17 |
| Latency A/B | no regression (PRODUCTION_HARDENING_V2.md §12) |

Still **PRODUCTION_ONLY_EVIDENCE**: first real ACK, fill, exchange fee vs model, settlement, 429 behavior, send→ACK latency on the host.
See FULL_CAPITAL_READINESS_AUDIT.md for the gate verdicts and the remaining blockers.
