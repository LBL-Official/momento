# Pre-October-3 acceptance report (partial, 2026-10-01 20:45 UTC)

## Release identity
Branch `main` @ `7dcaadc` + large uncommitted tree (not committed). Policy `7b37b039…a238`. Config `cd3c0dc0…b950`.
Toolchain Rust 1.98.0. AWS account `895492487332`, `us-east-1`, instance `i-0f0849d5829476c31` (verified, SSM Online).
Unit `momento-nba-001.service`. **Deployed binary `7e781d532f6964e77d9672fccdb8e604ed734bfe8324cc414431caab37a3fb1e`** (2026-10-01, includes all fixes below).

## Result: `PRE_PRODUCTION_ACCEPTANCE_BLOCKED`
1. (resolved) Mapping and pregame-ESPN fixes are deployed; 13 games VERIFIED, ESPN polled 8 / applied 8 / errors 0.
2. ENGINEERING: acceptance sections 12–16 (full order/hedge/ladder state-machine matrix incl. timeouts, closed market,
   no-bid), 18 (property tests), 19–21, 31 (performance) are NOT_BUILT or only partially covered. See catalog.
3. OWNER_POLICY: five unnamed fields (session/8-trade count, entry reprice, deterioration comparator, hedge timeout/retry, exposure limits).
4. Not blockers for shadow: production adapter absent by design; no production order exists (PRODUCTION_ORDER = none).

## Defects found and fixed this pass (tested, deployed)
0. **Pregame ESPN states rejected.** Scheduled games have no score/period/clock; parser errored on all, so FIRST78 history could never complete → no game entry-eligible. `pre` now defaults them (live states stay strict). Recorded-replay test.
1. **Mapping never proposed on host.** `TeamCatalog::load()` read a repo-relative path; the host installs the catalog at
   `/etc/momento/nba-001/nba_teams_v1.json`; error swallowed by `.ok()`. Host discovery: 16 events, 0 proposed, `espn.polled=0`.
   Now searches both paths, and discovery reports `team_catalog_error` / `scoreboard_errors`.
2. **Stale staged direct-exit IOC.** A late hedge fill arriving after the IOC was staged left it sendable at the old size
   (oversell risk). `manage()` now withdraws a staged emergency order whose size differs from fill-derived residual, or when the
   book is inconsistent, without consuming a ladder step. Contradictory order evidence now still re-evaluates staged work
   (emits `ORDER_EVIDENCE_REJECTED` block instead of returning early).

## Capability table
| Capability | Status | Evidence |
|---|---|---|
| FIRST78 reducer | TESTED | ACC-FIRST78-001..005 |
| ESPN live | CONNECTED (pregame states) | polled 8 / applied 8 / errors 0 on host; in-game Q1–Q4/final not yet observed (no live game yet) |
| Mapping | DEPLOYED, 13 VERIFIED / 3 AMBIGUOUS (Oct 20, not on ESPN yet) | ACC-MAP-001/002; host espn_mappings.json |
| Kalshi market | CONNECTED (16 open KXNBAGAME events seen by host) | development.jsonl V1_DISCOVERY-356 |
| Account recon | RECONCILED (read-only) | cash 579782 centicents = $57.9782, not $20. Epoch 1 start equity 5797c, budget 347c (6%) |
| Fractional accounting | hundredths ledger; submit of fractional unsupported | existing tests; not re-run per-type here |
| Epoch/sizing | TESTED | sizing_epoch.rs |
| Order lifecycle | PARTIAL | timeout=UNKNOWN, WAL, dedupe tests; full matrix NOT_BUILT |
| Hedge / 25→1 / race | TESTED (core) | ACC-HEDGE/EXIT/RACE |
| Crash recovery | PARTIAL | WAL replay; fault-injection points NOT_BUILT |
| AWS shadow | DEPLOYED, HEALTHY (stale build) | uptime since 2026-09-30 14:59Z, 0 restarts, armed/executing/submits false |
| Alerts / Performance | NOT_MEASURED | |

## Test totals (cargo, locked): PASS 288 / FAIL 0 / IGNORED 1 / NOT_RUN 0
Ignored: `tests::real_candles_replay_through_cross_tracker` (needs recorded candle data). Packages: strategy-nba, nba-001, kalshi.
New tests this pass: 9 (1 mapping, 2 ESPN incl. 1 recorded replay, 4 FIRST78 reducer, 2 race). Demo / live shadow / property / fault injection: none run.

## Production controls
ARMED=false, EXECUTING=false, production orders compiled out, `live.enabled=false`.
`momento-live.service` (MLB/WNBA production) is **masked/disabled** (done 2026-09-30, signed GET clean, 0 positions).
`momento-demo@mlb-002..005` stopped/disabled by owner request. `momento-demo@atp-001` (ATP, demo) still running.
