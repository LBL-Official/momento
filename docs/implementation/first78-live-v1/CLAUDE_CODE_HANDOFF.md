# Claude Code handoff — FIRST78 Live V1 (NBA Bot 001)

Read first: `STATUS.md`, `DEVELOPMENT_LEDGER.md`, `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`, `acceptance/TEST_CATALOG.json`.
Posture: shadow only. ARMED=false, EXECUTING=false, PRODUCTION_SUBMISSION=false, production orders compiled out. Never enable.

## Checkpoints
| Commit | What |
|---|---|
| `e96609d` | FIRST78 V1 fixes, tests, deploy-script correction, ESPN mapping + pregame fixes, acceptance records |

## Current work (2026-10-03 00:55 UTC)
Deployed to the host: `1a612391fd0b…7031` (source `5087369`). Verified: 24/24 polled, histories complete, MIA @ TOR orientation
correct, WAL + restart + SIGKILL recovery, watchdog live. Later commit adds the quote-gap/restart-gap rule (374 tests): **not yet
deployed**; needs the builder permission once more. Do NOT restart the service during live games before Q3.
Owner packets: `OWNER_DECISION_PACKETS.md`. Report: `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`.
Host hygiene for the owner: `chronyd` dead since Sep 16 (OOM), 412 MB host.

## Deployed
Host `i-0f0849d5829476c31`, `us-east-1`. Binary `7e781d532f69…fb1e`, mode `first78_live_v1`, contract `f7cd691b…`.
`momento-live.service` masked. `momento-demo@mlb-002..005` disabled. `momento-demo@atp-001` still running (owner left it).

## Build/deploy recipe (needs owner-approved AWS permissions each session)
1. tar `Cargo.* rust-toolchain.toml apps crates strategies config deploy research/vital/bots/nba-001` → `s3://momento-paper-artifacts-895492487332/m10/nba-001/src/`.
2. Throwaway role `momento-nba001-builder-ec2` (SSM core + S3 get src/* put build/*), `c7g.xlarge` AL2023 arm64, run `deploy/nba001-arm64-build.sh`, upload to `build/<id>/`, terminate + delete role.
3. Host: `nba001-atomic-deploy.sh <bundle>/ <sha256> first78_live_v1` via SSM. Verify heartbeat sha, ESPN polled/applied, no duplicate writer.
Do not commit `.claude/settings.local.json`. Unrelated dirty files left alone: `Untitled.rtf`, `research/systimo/state/sessions.json`.
