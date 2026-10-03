# Claude Code handoff — FIRST78 Live V1 (NBA Bot 001)

Read first: `STATUS.md`, `DEVELOPMENT_LEDGER.md`, `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`, `acceptance/TEST_CATALOG.json`.
Posture: shadow only. ARMED=false, EXECUTING=false, PRODUCTION_SUBMISSION=false, production orders compiled out. Never enable.

## Checkpoints
| Commit | What |
|---|---|
| `e96609d` | FIRST78 V1 fixes, tests, deploy-script correction, ESPN mapping + pregame fixes, acceptance records |

## Current work (2026-10-03 01:25 UTC)
Deployed and verified on the host: `bf6cdc4becf0a7d437305daddf68a5bad815e7f9d52e61a94dc12f8053bffb78`, source `d6a858d`.
Verified there: WAL replay, scratch-instance snapshots + recovery, 24/24 rotating polling, MIA @ TOR orientation, watchdog, restart
and SIGKILL recovery, Control Room, account reconciliation, duplicate-writer refusal, restart-gap rule. Evidence:
`acceptance/evidence/2026-10-03_aws_final_*`. Report: `acceptance/PRE_OCT3_ACCEPTANCE_REPORT.md`.
**Rules:** leave the service running; do not restart/deploy during live games before Q3 (in-game history is not rebuilt); a deploy that
changes the Policy schema quarantines the WAL (set aside, P0 alert). ARMED/EXECUTING/PRODUCTION_SUBMISSION remain false.
Next: on Oct 3 watch `game_transitions.jsonl` and the Control Room for the first live Q1/Q2/halftime/Q3 payloads; fix normalisation with a
recorded-replay test if anything differs from fixtures. Owner items: `OWNER_DECISION_PACKETS.md`, chronyd, instance size.
Build recipe: tar shipped dirs -> S3 -> throwaway ARM64 builder (`cycle.sh`-style) -> `nba001-atomic-deploy.sh <bundle>/ <sha> first78_live_v1`
via SSM; builder + role must be deleted after.

## Deployed
Host `i-0f0849d5829476c31`, `us-east-1`. Binary `7e781d532f69…fb1e`, mode `first78_live_v1`, contract `f7cd691b…`.
`momento-live.service` masked. `momento-demo@mlb-002..005` disabled. `momento-demo@atp-001` still running (owner left it).

## Build/deploy recipe (needs owner-approved AWS permissions each session)
1. tar `Cargo.* rust-toolchain.toml apps crates strategies config deploy research/vital/bots/nba-001` → `s3://momento-paper-artifacts-895492487332/m10/nba-001/src/`.
2. Throwaway role `momento-nba001-builder-ec2` (SSM core + S3 get src/* put build/*), `c7g.xlarge` AL2023 arm64, run `deploy/nba001-arm64-build.sh`, upload to `build/<id>/`, terminate + delete role.
3. Host: `nba001-atomic-deploy.sh <bundle>/ <sha256> first78_live_v1` via SSM. Verify heartbeat sha, ESPN polled/applied, no duplicate writer.
Do not commit `.claude/settings.local.json`. Unrelated dirty files left alone: `Untitled.rtf`, `research/systimo/state/sessions.json`.
