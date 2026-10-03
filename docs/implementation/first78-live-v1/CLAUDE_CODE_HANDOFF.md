# Claude Code handoff — FIRST78 Live V1 (NBA Bot 001)

Read first: `STATUS.md`, `DEVELOPMENT_LEDGER.md`, `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`, `acceptance/TEST_CATALOG.json`.
Posture: shadow only. ARMED=false, EXECUTING=false, PRODUCTION_SUBMISSION=false, production orders compiled out. Never enable.

## Checkpoints
| Commit | What |
|---|---|
| `e96609d` | FIRST78 V1 fixes, tests, deploy-script correction, ESPN mapping + pregame fixes, acceptance records |

## Current work (2026-10-02 evening PDT)
Last commits: `6fc872e`, `f349098`, `e15b53c` (on top of `8a2ffe9`, `07e5ec8`). 371 tests pass, 2 ignored.
**The host still runs the previous binary `7e781d53…`.** The new build is waiting on the temporary builder permission
(owner installs `acceptance/builder-permissions.snippet.json` as `.claude/settings.local.json`, then I run the recipe below,
then delete the file). After deploy: verify WAL/snapshot/restart/SIGKILL on the host, rotating polling, queue telemetry,
and confirm the MIA @ TOR row is regenerated with `espn_team_ids` in ticker order.
Open items: `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`. Owner packets: `OWNER_DECISION_PACKETS.md`.
Host hygiene for the owner: `chronyd` dead since Sep 16 (OOM), 412 MB host.

## Deployed
Host `i-0f0849d5829476c31`, `us-east-1`. Binary `7e781d532f69…fb1e`, mode `first78_live_v1`, contract `f7cd691b…`.
`momento-live.service` masked. `momento-demo@mlb-002..005` disabled. `momento-demo@atp-001` still running (owner left it).

## Build/deploy recipe (needs owner-approved AWS permissions each session)
1. tar `Cargo.* rust-toolchain.toml apps crates strategies config deploy research/vital/bots/nba-001` → `s3://momento-paper-artifacts-895492487332/m10/nba-001/src/`.
2. Throwaway role `momento-nba001-builder-ec2` (SSM core + S3 get src/* put build/*), `c7g.xlarge` AL2023 arm64, run `deploy/nba001-arm64-build.sh`, upload to `build/<id>/`, terminate + delete role.
3. Host: `nba001-atomic-deploy.sh <bundle>/ <sha256> first78_live_v1` via SSM. Verify heartbeat sha, ESPN polled/applied, no duplicate writer.
Do not commit `.claude/settings.local.json`. Unrelated dirty files left alone: `Untitled.rtf`, `research/systimo/state/sessions.json`.
