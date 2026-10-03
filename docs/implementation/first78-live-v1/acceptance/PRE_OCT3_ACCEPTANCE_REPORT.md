# Pre-October-3 acceptance report (updated 2026-10-02 ~17:45 PDT / 2026-10-03 00:45 UTC)

## Headline
**Deployed and verified on AWS:** binary `1a612391fd0b758845c2bf7afe00d509258a2f166e7e320a9a7d8984da637031`
(source `5087369`, tree clean for all shipped directories, Cargo.lock sha256 `1d1ddfeb0e52b2555430e8427983ac494af57a095a6a73106379229f9a12928d`,
Rust 1.98.0, built on a throwaway ARM64 builder that was terminated and had its role deleted before deploy;
the temporary permission file was removed immediately after). It is production-disabled and running now.

**One more deploy is recommended before the slate:** commit `e15b53c`+ adds the quote-gap / restart-gap rule (below). It is
committed and tested (374 pass) but not on the host. Without it, a restart or outage during a game leaves that game claiming
complete FIRST78 history across the unobserved time. It needs the builder permission once more (one-liner at the end).
Do not restart the service during live games before Q3: in-game history cannot be rebuilt.

```
ARMED = false   EXECUTING = false   PRODUCTION_SUBMISSION = false (compiled out)
PRODUCTION_ORDER = none   PRODUCTION_FILL = none
READINESS: PRE_PRODUCTION_ACCEPTANCE_BLOCKED  (owner policy fields; second deploy recommended)
```

## Source
| Item | Value |
|---|---|
| Branch | `main` (local, not pushed) |
| Previous commits | `8a2ffe9` durable pipeline; `07e5ec8` SHA record |
| New commits | `6fc872e` settlement/snapshot/sports/storage/polling; `f349098` mapping orientation + owner parameters; `e15b53c` restart semantics + watchdog + streaming replay |
| Tests | 371 pass / 0 fail / 2 ignored (strategy-nba + nba-001 + kalshi, `--locked`) |
| Binary SHA of this source | not built yet (built only on the ARM64 builder) |
| Deployed binary (old) | `7e781d532f6964e77d9672fccdb8e604ed734bfe8324cc414431caab37a3fb1e` |
| Policy hash (new fields) | changes (adds account/session/deterioration/exposure fields); a fresh WAL starts on first run |
Untracked and unrelated, deliberately not committed: `Untitled.rtf`, `research/systimo/state/sessions.json`, `research/first78_67_bt/`.

## Defects found and fixed since the last report (all with regression tests)
Ordered by what they would have cost on Oct 3.
1. **Account freshness reused the 5 s sports bound.** Account is read every 60 s, so ~90% of genuine first touches
   (terminal: "never retries") would have been blocked `ACCOUNT_UNRECONCILED`, and the overnight resize could never run.
   New `account_max_age_ms` = 120 s (engineering default, **owner review**).
2. **Inputs were applied in a batch at the end of each tick**, so early-fetched quotes were >5 s old when applied; the
   engine marked FIRST78 history uncertain and in-game it cannot recover. Now books then ESPN are applied per game the
   moment they arrive. Local soak: 24 of 24 games history COMPLETE, 0 rejected inputs, 0 gaps.
3. **MIA @ TOR (and every game with the home team second) was mapped with team ids in home-first order** while tickers kept
   market order: scores and orientation attached to the wrong contract. Each team now comes from its own ticker suffix;
   rows written under the old rule are discarded on load and regenerated. **The host's stored row still has the old order.**
4. **Polling starvation, second form:** with 24 games and an 8 s budget the same 16 games were served every cycle. The
   rotation cursor now follows what was served (test reproduces the failure).
5. **Any fatal error exited 78 and the unit has `RestartPreventExitStatus=78`:** one transient failure (clock step, disk
   hiccup) would have ended observation for the day. Only true stop conditions exit 78 now. `StartLimitIntervalSec=0`
   so a restart burst cannot leave the unit failed. Added `WatchdogSec=300` and a per-tick `WATCHDOG=1` ping.
6. **Ledger / alert / order-outbox appends were not atomic:** a failed or partial write left torn bytes that the next
   append glued onto (corrupting the chain), and a crash mid-append made the next start refuse to open. Shared durable
   append: rollback on failure, tail repair at open, poison if rollback fails.
7. **Engine refusing an input killed the supervisor.** Refusals happen before commit; they are now logged and observation
   continues. Storage/ordering failures still stop the process (and restart).
8. **ESPN regressions:** `final -> Q4` / `post -> pre` were accepted; provider timestamps were ignored; a regression did
   not close entry on an open trade until the next quote. All fixed.
9. A repeated `Complete` overwrote the stored settlement fingerprint (would raise a false "correction").
10. WAL replay loaded the whole log into memory (unit limit 96 MB). Streams now: 20,000 rows / 8.2 MB replay in 0.6 s, peak RSS 16 MB.

## New capability (implemented, tested, not deployed)
- **Settlement ingestion:** strict parsing of Kalshi `GET /portfolio/settlements`; completion only from exchange evidence
  (counts equal engine holdings, revenue equals the result-implied payout, account positions agree); exact centicent
  cash-flow P&L; incidents for unknown/manual positions, corrections, malformed/conflicting pages, fractional counts.
  Flat-after-exit completes only when the account shows no position. Never from ESPN final, market close or a 99/1 price.
- **Ten-completion epoch path end to end** through the WAL with restarts after 9 and 10, duplicate 10th, no intraday
  promotion, exact LA window edges, deposit before threshold, resize wired into the supervisor.
- **WAL snapshot + compaction:** versioned, checksummed, identity-bound; archive (not delete); all 8 crash points (with and
  without a prior snapshot), corrupt-snapshot fallback chain, pruning keeps what recovery needs. Mutation-checked.
- **Engine-level ESPN matrix**, **storage-fault matrix** for every durable component outside the WAL, per-game
  **phase-transition ledger** (`game_transitions.jsonl`), **Control Room** sections (runtime, polling, per-game ESPN/Kalshi/
  FIRST78, execution, risk, storage faults, settlement, alert delivery) and `UNAVAILABLE` rather than zero.
- **Owner-choice parameters** (defaults = shadow behaviour): `max_trades_per_session`, `session_start_hour_la`,
  `deterioration_margin_mid2`, `max_reserved_budget_cents`. See `OWNER_DECISION_PACKETS.md`.

## AWS (verified on the host after deploy, 2026-10-03 00:50 UTC)
| Item | Value |
|---|---|
| Account / region / instance | `895492487332` / `us-east-1` / `i-0f0849d5829476c31` (t4g.nano, 412 MB) |
| Unit | `momento-nba-001.service` active/running, enabled, `Restart=always`, `RestartSec=10`, `NotifyAccess=main`, **`WatchdogUSec=5min` (live, `WatchdogTimestamp` advancing)**, `StartLimitIntervalSec=0` |
| Deploy | `DEPLOY_OK sha=1a612391… mode=first78_live_v1 contract=f7cd691b909e`, backup `momento-nba-001.7e781d53.bak`, `momento-live` fingerprint unchanged (inactive/masked) |
| Memory / CPU | RSS ~11.8 MB under `MemoryMax=96M`; 5.0 GB disk free |
| Production MLB/WNBA | `momento-live.service` masked; `momento-demo@mlb-002..005` stopped/disabled; `momento-demo@atp-001` running (ATP demo) |
| Host clock | within ~1 s of Kalshi/ESPN/AWS, but `chronyd` dead since Sep 16 (OOM-killed); owner action recommended |
Survives SSH/SSM disconnect, laptop sleep, internet loss and Claude closing: yes.

### Host recovery proof (new build; evidence/2026-10-03_aws_new_build_restart_sigkill.txt)
| | Clean restart | SIGKILL |
|---|---|---|
| systemd restart | immediate | **14 s** |
| heartbeat / ESPN resumed / account clean | 12 s / 12 s / 12 s | 23 s / 23 s / 23 s |
| WAL | replayed, seq 941 -> 1057, no tail repair, **no quarantine** | seq -> 1266, same |
| FIRST78 history | 24/24 COMPLETE preserved* | 24/24 COMPLETE preserved* |
| mapping MIA @ TOR | `espn_team_ids [14,28]` = tickers `[MIA,TOR]` persisted | same |
| epoch / cash | epoch 1 start 5797 c, cash 579782 c, recon clean | same |
| writers | second instance refused `ALREADY_RUNNING`, exit 78, 1 process | 1 process |
| duplicate intent | outbox empty, 0 alerts, 0 would-submit | same |
| ledgers | development 680 rows and transitions 72 rows, hash chains intact | |
\* "preserved" is exactly what the gap rule corrects: a restart is unobserved time. Pregame games re-establish at their next
observed pregame state; in-game games would become uncertain. Not yet on the host.
Replay shows no order-bearing or exposed state because none exists in shadow; that is covered by the simulated-venue suites.

## Feeds and mappings (host, new build)
| Item | Value |
|---|---|
| Mapped / VERIFIED / AMBIGUOUS | 27 rows: **24 VERIFIED**, 3 AMBIGUOUS (Oct 20 games not yet on ESPN; refused, never entry eligible) |
| Rotating polling on host | `mapped_games 24`, **24 polled per cycle**, `never_polled 0`, `max_poll_age 6.1 s`, `failing_espn []`, `failing_quotes []` |
| Live / exposed poll age | `NO_SUCH_GAMES` (nothing live yet) |
| ESPN / Kalshi | 0 errors; signed account reads clean; account age <60 s |
| FIRST78 | 24/24 history COMPLETE, 0 first touches, 0 blocked reasons |
| Oct 3 game | `KXNBAGAME-26OCT03MIATOR` -> ESPN `401902644`, MIA (away, id 14) @ TOR (home, id 28), 2026-10-03T23:00Z, PRESEASON, contracts `-MIA`/`-TOR`, `exchange_index 3`, mutually exclusive, rules "If Miami wins ... resolves to Yes". Orientation verified by ticker suffix, team ids and start time (not by name similarity). |
Only one game falls on Oct 3 (UTC); the other 23 are Oct 4-8. Queue on host: depth 0, accepted 721, dropped 0, gaps 0, critical drops 0.

## Persistence (host, new build)
WAL `/var/lib/momento/nba-001/replay.jsonl` active (seq 721 after ~2 min; ~383 KB). Snapshot: `SNAPSHOT_ACTIVE` as designed but none
taken yet (threshold 16 MiB / 30 000 rows, expected in roughly 2-5 h); first real compaction on the host is still to be observed.
Replay: proven by the restart and SIGKILL above; large-log replay (20 000 rows, 593 ms, 16 MB RSS) proven locally.
Ledgers: execution, portfolio, development, `game_transitions.jsonl` (hash chained), `evidence/` (none due yet).

## Account (authenticated, read-only)
cash **579782 centicents = $57.9782** (not $20), `portfolio_value=0`, positions 0, resting orders 0, `clean=true`;
epoch 1: start equity 5797 cents, trade budget 347 cents (6%). Available collateral = cash (no reservations). Hedge reserve:
`UNAVAILABLE_NOT_MODELLED_IN_V1`.

## Performance
| Measurement | Where | Result |
|---|---|---|
| Host network and fsync (earlier) | AWS | ESPN p50 82 ms / p99 199 ms; Kalshi p50 38.5 ms; fsync p50 2.0 ms / p99 2.3 ms |
| Decision / durable commit / input->decision / queue age | **LOCAL macOS, real public feeds** | decision p50 0.36 ms p99 0.54 ms; commit p50 4.3 ms p99 5.6 ms; input->decision p50 4.9 ms p99 9.9 ms; queue age p50 0.01 ms p99 88 ms |
| signal -> durable intent, intent -> boundary, fill -> holdings, reconciliation lag | AWS | `NO_REAL_OBSERVATION_YET` (no signal/fill has occurred; fixture timings are not reported as live) |
| Replay | LOCAL | 20 000 rows 593 ms, RSS 6 -> 16 MB |
The local numbers use a laptop disk, not the host; they are not host measurements.

## Alerting
`HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED`. No SNS topic, CloudWatch alarm, webhook or chat connector exists in this
account/repo. Implemented and tested: P0/P1 alerts persist durably, are written to the journal, retry with bounded backoff
across restarts, deduplicate by id and show in the Control Room. Execution never depends on any sink. Creating an SNS
topic and subscribing an address is an owner decision (it sends mail to a person).

## Remaining engineering (only unfinished engineering)
1. **Second deploy** for the quote-gap / restart-gap rule (permission needed again), then observe the first host snapshot/rotation and
   host decision-path latencies once a signal exists.
2. First live in-game ESPN observation and the transition ledger on real Q1–Q4/halftime/final payloads (Oct 3).
3. Settlement ingestion has never seen a real settlement row (fixtures follow the documented schema); first real trade
   will be the first live proof. Fractional production holdings remain unsupported for submit.
4. REST polling cannot see a touch that reverses between polls (granularity = tick, now 5 s). A websocket feed is the real fix.
5. Hedge timeout/retry behaviour and drawdown breaker are not built (owner decisions).

## External / policy blockers (not engineering)
- OWNER_POLICY (block ARMED only): five fields in `OWNER_DECISION_PACKETS.md`; plus review of the engineering defaults listed there.
- OWNER_AUTHORIZATION: production adapter compile-in, `ENABLE_LIVE_TRADING`, first canary. Not part of this pass.
- PERMISSION: temporary builder rule (deploy).
- HOST HYGIENE (owner): `chronyd` dead since Sep 16 (see below).
- PRODUCTION_ONLY_EVIDENCE: first real ACK/fill/fee/settlement.

## Action required
1. Recommended: one more deploy for the gap rule. Install the rule, then say "go":
```
[ -e /Users/user/Desktop/Momento/.claude/settings.local.json ] && echo "EXISTS - merge manually" || { mkdir -p /Users/user/Desktop/Momento/.claude && cp /Users/user/Desktop/Momento/docs/implementation/first78-live-v1/acceptance/builder-permissions.snippet.json /Users/user/Desktop/Momento/.claude/settings.local.json && echo "created"; }
```
2. Owner host hygiene: `sudo systemctl restart chronyd` (dead since an OOM kill on Sep 16); consider a larger instance than 412 MB.
3. Owner: the five policy fields (`OWNER_DECISION_PACKETS.md`) before any arming.

## OCT_3_SHADOW_STATUS (host, deployed build 1a612391)
```
SERVICE_RUNNING = true
ESPN_POLLING = true               (24/24 games per cycle, 0 errors)
KALSHI_POLLING = true             (REST, 5 s tick)
MAPPINGS_VERIFIED = 24            (MIA @ TOR verified, correct orientation; 3 Oct-20 rows AMBIGUOUS and refused)
FIRST78_HISTORY_RECORDING = true  (24/24 complete, durable via WAL; restart gap rule pending second deploy)
ACCOUNT_RECONCILED = true         ($57.9782, clean)
WAL_ACTIVE = true
SNAPSHOT_ACTIVE = true            (configured; none taken yet)
CONTROL_ROOM_ACTIVE = true        (/var/lib/momento/nba-001/v1_control_room.json)
ALERT_PIPELINE_ACTIVE = true      (durable + journal + retry; HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED)

ARMED = false
EXECUTING = false
PRODUCTION_SUBMISSION = false
```
