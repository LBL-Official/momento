# Claude Code handoff — FIRST78 Live V1 (NBA Bot 001)

> **2026-10-04 fleet work:** four FIRST78 lanes (NBA Q2 4%, NBA Q3 6%, NCAAB H1-second-10 4%, NCAAB H2-first-10 6%) with integer capacity units (3/2, max 24) and an
> exact hedge-collateral proof are implemented and tested locally — **not deployed**; the armed canary binary was not touched. Read `FIRST78_FLEET_V2.md`. Deploying it
> changes the policy and contract hashes (WAL quarantine procedure applies), must happen flat with no game in progress, leaves the binary DISARMED, and needs an explicit owner authorization.
> NCAAB lanes are dormant until the NCAAB series and the P5 manifest are configured.

> **2026-10-03 hardening pass:** read `PRODUCTION_HARDENING_V2.md` and `FULL_CAPITAL_READINESS_AUDIT.md` first; they supersede the "State" block below for the
> deployed binary (see the audit's DEPLOYMENT section for the current hashes and the exact arming command). Strategy is frozen; do not change
> entry/hedge/sizing/timeout rules. Owner decision still open: portfolio loss thresholds (`LOSS_BREAKER_OWNER_DECISION.md`).
> New rules: the deploy script refuses while exposure is live (`DEPLOY_ABORT_LIVE_EXPOSURE`); a new binary is deployed **disarmed** and never armed by the agent;
> clippy gate = `cargo clippy -p momento-nba-001 -p momento-strategy-nba -p momento-kalshi --all-targets --all-features -- -D warnings`.

Read first: `FINAL_ARMING_GATE_REPORT.md`, `MLB_FAST_PATH_TO_NBA_V1.md`, `FEED_FAST_REST_AND_WS_SHADOW.md`, `PRODUCTION_POLICY_V1.md`, `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`.

## State (2026-10-03 ~07:30 UTC)
- Host `i-0f0849d5829476c31`, `us-east-1`. Deployed binary `cd576d9ce46579b82c79a568065b3b78e65e0f697eefa90baa099916158a9bf2` (release commit `2df7317`, ESPN clock normalization: structured numeric `clock` canonical, `displayClock` fallback incl. sub-minute `45.3`, mismatch fails closed; replaces `beae5282…` / `8690635`),
  contract `59e08102…`, policy `5466ce8e…`, config `2c9e259e…`, unit `c517a785…`. Mode `FIRST78_LIVE_V1_PRODUCTION_CAPABLE_SHADOW`, **disarmed (owner re-arms; hashes unchanged except the binary)**, feed authority **REST**.
- Arming = `/etc/momento/nba-001/authorization.json` bound to binary/policy/config/contract hashes. Write it with `deploy/nba001-authorize.sh write true <expiry> <by>`
  (host copy at `/usr/local/libexec/nba001-authorize.sh`). Kill switch: `disarm` (no new entries, positions still managed). The owner arms; this agent was blocked from doing it.
- Optional WS decision feed: add `"feed_authority": "WS"` to the authorization file (not promoted: gates in `MLB_FAST_PATH_TO_NBA_V1.md` §7).
- Owner policy (all in `PRODUCTION_POLICY_V1.md`): 20 filled trades/session (04:00 LA), 8 concurrent, collateral reserve 6%+6%, 85¢/Q3-end entry stop,
  adaptive maker hedge (36¢ trigger, ≤50¢, B≤25¢ exit, 15 s / 60 s), 25→1 reduce-only IOC, 10-completion sizing epochs (01:00–03:00 LA).
- Account: cash $57.9782, 0 positions/orders, epoch 1 budget $3.47.

## Rules
Never deploy/restart during a live game before Q3 (in-game history is not rebuilt); a deploy that changes the policy/contract quarantines the WAL
(stop service, move `replay.jsonl wal_genesis.json snapshot*.json outbox wal-archive` into `quarantine-*`, then `nba001-atomic-deploy.sh`). Any new binary voids the arming:
re-write the authorization after verifying the gates in the Control Room. Do not commit `.claude/settings.local.json`, `Untitled.rtf`, `research/systimo/state/sessions.json`.

## Build/deploy recipe
1. `git commit`; run the scratchpad `cycle.sh` pattern: tar `Cargo.* rust-toolchain.toml apps crates strategies config deploy research/vital/bots/nba-001` → S3 → throwaway
   `c7g.xlarge` + role `momento-nba001-builder-ec2` → `NBA001_PRODUCTION=1 deploy/nba001-arm64-build.sh` (also runs the benchmarks) → bundle in S3 → builder and role deleted.
2. Host via SSM: `nba001-atomic-deploy.sh <bundle>/ <sha256> first78_live_v1`; verify heartbeat sha, gates, WS books, fast_poll.
3. Dashboard: Momento bracket → Algorithmic Execution → NBA → "Live V1 Control Room" (`scripts/spin_momento_bracket.sh`, observe-only).

## Next
Watch the first real game: `fast_poll` cadence in Q3, `WS_FIRST78_COUNT` and the daily `WS_VS_REST_FIRST78_REPORT_*` in `<state>/reports`, real settlement ingestion, REST/WS convergence.
Then decide WS promotion with that evidence. Open items: MLB comparison on a real game, live disconnect/fallback exercise, whole-path latency on the host with a real order.
