# Pre-October-3 acceptance report (updated 2026-10-02 ~17:45 PDT / 2026-10-03 00:45 UTC)

## Headline
The hardened build is **committed and tested but NOT deployed**. The AWS service is running and polling, but it is
still the previous binary. The deployment is blocked at one permission boundary (the temporary builder rule);
the exact action is at the end of this report. Until it is deployed, the success definition for this pass is **not met**:
the host keeps engine state in memory only, polls at most 8 games per pass, stores MIA @ TOR with the wrong team
orientation, and has no snapshotting, settlement ingestion or evidence capture.

```
ARMED = false   EXECUTING = false   PRODUCTION_SUBMISSION = false (compiled out)
PRODUCTION_ORDER = none   PRODUCTION_FILL = none
READINESS: PRE_PRODUCTION_ACCEPTANCE_BLOCKED  (deploy pending; owner policy fields pending)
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

## AWS (verified read-only, 2026-10-03 00:42 UTC)
| Item | Value |
|---|---|
| Account / region / instance | `895492487332` / `us-east-1` / `i-0f0849d5829476c31` (t4g.nano, 412 MB RAM) |
| Unit | `momento-nba-001.service` active/running, `UnitFileState=enabled`, `Restart=always`, `RestartSec=10`, `User=momento` |
| PID / restarts | 1869121 / `NRestarts=1` (the deliberate SIGKILL test) |
| Heartbeat | 21 s old; `armed=false executing=false submits=false`; production orders compiled out |
| Disk / memory | 5.0 GB free of 8 GB; 242 MB available; unit `MemoryMax=96M`, `CPUQuota=25%` |
| Production MLB/WNBA | `momento-live.service` masked; `momento-demo@mlb-002..005` stopped/disabled; `momento-demo@atp-001` running (ATP demo) |
| Host clock | within ~1 s of Kalshi, ESPN and AWS Date headers, **but `chronyd` has been dead since Sep 16 (OOM-killed); NTP inactive** |
| Watchdog | `WatchdogUSec=0` on the deployed unit (new unit file adds it) |
Survives SSH/SSM disconnect, laptop sleep, internet loss and Claude closing: yes (systemd unit on EC2, no local dependency).

## Feeds and mappings (host, old build)
| Item | Value |
|---|---|
| Mapped / VERIFIED / AMBIGUOUS | 27 rows: 24 VERIFIED, 3 AMBIGUOUS (Oct 20 games, not yet on ESPN) |
| Discovered / proposed / rejected | 16 KXNBAGAME events at first look today (24 now); 3 AMBIGUOUS are refused, never entry eligible |
| ESPN | polled 8 / applied 8 / errors 0 per pass (old build is capped at 8) |
| Kalshi | public reads OK; signed account reads OK (`recon clean`) |
| Oct 3 game | `KXNBAGAME-26OCT03MIATOR` -> ESPN `401902644`, MIA @ TOR (away 14, home 28), 2026-10-03 23:00Z, PRESEASON, both contracts `-MIA`/`-TOR`, `exchange_index 3`, mutually exclusive, rules "If Miami wins ... resolves to Yes". **Host row has `espn_team_ids=[28,14]` vs tickers `[MIA,TOR]` (old order) — corrected by the new build.** |
| Local (new build, live public feeds) | 24/24 games polled within 4 cycles, 0 never polled, 0 failing; all 24 histories COMPLETE |
Only one game falls on Oct 3 (UTC); the rest are Oct 4–7.

## Persistence (old build on host / new build local)
| Item | Host now | New build |
|---|---|---|
| WAL | not used by the supervisor | `replay.jsonl`, commit-before-publish, replay at start |
| Snapshots | none | at 16 MiB or 30 000 rows (~2–5 h), archive retention 24 h |
| Replay result | n/a | 20 000 rows in 0.6 s locally; 3 consecutive local supervisor runs replayed cleanly |
| Recovery tests on AWS | clean restart + SIGKILL + duplicate writer (process-level only) | **to be repeated on the host after deploy** |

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
1. **Deploy** (permission boundary below), then repeat on the host: normal start, clean restart, SIGKILL, WAL/snapshot,
   rotation proof, host latency, rotating-poll proof, queue telemetry.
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

## Action required to finish the pass
Install the narrow temporary rule (creates `.claude/settings.local.json` only if absent), then say "go":
```
[ -e /Users/user/Desktop/Momento/.claude/settings.local.json ] && echo "EXISTS - merge manually" || { mkdir -p /Users/user/Desktop/Momento/.claude && cp /Users/user/Desktop/Momento/docs/implementation/first78-live-v1/acceptance/builder-permissions.snippet.json /Users/user/Desktop/Momento/.claude/settings.local.json && echo "created"; }
```
Recommended host fix (owner; I did not touch host services outside the NBA unit): `sudo systemctl restart chronyd` on the
instance, and consider a larger instance type: chronyd was OOM-killed on a 412 MB host.

## OCT_3_SHADOW_STATUS (as of this report, deployed binary = previous build)
```
SERVICE_RUNNING = true            (momento-nba-001, previous binary)
ESPN_POLLING = true               (8 games per pass cap on the deployed build)
KALSHI_POLLING = true
MAPPINGS_VERIFIED = 24 of 27      (MIA @ TOR verified but with the old orientation on the host)
FIRST78_HISTORY_RECORDING = true  (in memory only; lost on restart on the deployed build)
ACCOUNT_RECONCILED = true         ($57.9782, clean)
WAL_ACTIVE = false                (deployed build does not use it)
SNAPSHOT_ACTIVE = false
CONTROL_ROOM_ACTIVE = true        (previous shape)
ALERT_PIPELINE_ACTIVE = false     (queued only; no delivery on the deployed build; no human channel exists)

ARMED = false
EXECUTING = false
PRODUCTION_SUBMISSION = false
```
