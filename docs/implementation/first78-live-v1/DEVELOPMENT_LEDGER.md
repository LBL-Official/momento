# FIRST78 Live V1 — development ledger

Append-only notes. Not an exchange ledger.

| When (UTC) | Kind | SHA / id | Note |
|---|---|---|---|
| 2026-09-30 | incoming | `0ffd6ca79b29cbee09771fb02cbf1f343f3395af` | `origin/feat/first78-live-v1-overnight-sizing` (4 commits / 22 files). Replay-only starting point. |
| 2026-09-30 | backup | `backup/pre-first78-2026-10-03` | Local main before merge. |
| 2026-09-30 | merge | `8bf61ba807477fccae13d12af767785b6f91c6a7` | `--no-ff` merge of incoming onto this main. Unrelated dirty files (`research/systimo/state/sessions.json`, `Untitled.rtf`) left unstaged. |
| 2026-09-30 | prior main | `39be634355a2fc2f098b9f6ea7802e5631acb8db` | HEAD before the merge. |
| 2026-09-30 | work | (this increment) | V1 contract, recon, supervisor, exit fixtures, Systimo projection, P5 blocker, reports. Production compiled out. ARMED blocked. |
| 2026-09-30 | implementation | `2a22a2a2f7797f9d54b6372c6f4f8ccb5379bcc2` | Source under review. **Not deployed.** Host remains `9ef129e1…6789`. |
| 2026-09-30 | backup | `backup/pre-oct3-completion-2026-09-30` | HEAD `7dcaadc` before October 3 completion work. |
| 2026-09-30 | owner | emergency 25→01 | Residual-A reduce-only IOC starts at 25¢ and ratchets to 1¢. Encoded in `execution_contract_v1.json`. Not ENABLE_LIVE_TRADING. |
| 2026-09-30 | host | contract `f7cd691b…` | Named 25→01 V1 contract installed at `/etc/momento/nba-001/execution_contract_v1.json`. |
| 2026-09-30 | host | `momento-live` | Signed GET clean; `disable --now` + mask. Secrets not revoked. `VITAL_AWS_CONTROL` unset. |
| 2026-09-30 | deploy | binary `37103bc2…` | ARM64 V1 `nba001-20260930T145400Z` on `momento-nba-001.service`, `mode=first78_live_v1`, production compiled out. |
| 2026-09-30 | recon | 579782 centicents | Production GET equity `$57.9782`. Owner-stated `$20.00` is not the GET. Not rewritten. |
| 2026-09-30 | restart | `5f96e3af-…` | Same SHA after `systemctl restart`. Recon returned. Live still masked. |
| 2026-10-01 | audit | host | Host discovery: 16 KXNBAGAME events, 0 proposals, espn.polled=0. Cause: team catalog read from repo-relative path. Fixed locally. |
| 2026-10-01 | fix | live_v1.rs | Stale staged emergency IOC now withdrawn when fill evidence changes residual; 2 race tests. |
| 2026-10-01 | aws | builder | Throwaway builder launched, then terminated with role/profile deleted and source tarball removed; build step denied by permission classifier. Host unchanged. |
| 2026-10-01 | fix | espn.rs | Scheduled games omit score/period/clock; parser rejected every pregame state, so history could never become complete. `pre` now defaults them to zero (live states still strict). Recorded-replay test from live MIA@TOR payload. |
| 2026-10-01 | aws | builder x2 | Owner approved builder (rule file installed by owner). Build `nba001-20261001T221104Z` (6b5ed9df…) then `nba001-20261001T221915Z`; builders, role, profile and src tarballs removed each time. |
| 2026-10-01 | deploy | binary `7e781d53…fb1e` | `first78_live_v1`, contract `f7cd691b…`, backup `.6b5ed9df.bak`. Deploy script fixed (verify checksums before the V1 contract copy). `momento-live` fingerprint unchanged (inactive). |
| 2026-10-01 | host | verify | 13 mappings VERIFIED, 3 Oct-20 AMBIGUOUS (not on ESPN yet). ESPN polled 8 / applied 8 / errors 0. armed/executing/submits false. |
| 2026-10-01 | aws | MLB demo | `momento-demo@mlb-002..005` stopped + disabled (owner). `atp-001` left running. |
| 2026-10-01 | checkpoint | `e96609d` | FIRST78 V1 fixes, ESPN mapping/pregame fixes, stale-IOC withdrawal, deploy-script fix, acceptance records. `.claude/settings.local.json` builder permissions removed (file deleted; not committed). |
| 2026-10-01 | accept | tests | +ladder x4, property x2 (seeded, non-vacuous coverage guard), recon pagination x3, lease. 298 pass / 0 fail / 1 ignored. |
| 2026-10-01 | accept | AWS | clean restart + SIGKILL + duplicate-writer probe on shadow: converged, ledger chain intact. Perf measured (see acceptance/evidence). Recon pagination hardening NOT yet deployed. |
| 2026-10-02 | accept | durable supervisor | WAL wired into supervisor via `Pipeline` (shadow boundary); torn-tail repair; config-hash check; quarantine in shadow. Found host build kept engine state in memory only. |
| 2026-10-02 | fix | recovery | crash after CancelSent left a live venue order the engine waited on; recovery now re-issues cancel. Mutation-checked. |
| 2026-10-02 | fix | polling | 8-game cutoff removed (live/exposed-first rotation). Local smoke polled 13/13 mapped games. |
| 2026-10-02 | add | ingest/metrics/evidence/alerts/control-room | prioritized bounded queue, monotonic latency hists, SIGNAL/FINAL evidence packages, alert retry, authorization fields (all false). 329 pass / 0 fail / 1 ignored. |
| 2026-10-02 | checkpoint | `8a2ffe9` | durable WAL-backed pipeline, fault injection, ingest, evidence, alerts, polling fix. Not yet deployed. |
| 2026-10-02 | fix | engine | account freshness no longer reuses the 5 s sports bound (`account_max_age_ms` 120 s). Found by reading `admit`; would have burned ~90% of first touches. |
| 2026-10-02 | fix | runtime | per-game fetch->apply (no end-of-tick batch); rotation cursor follows served games; tick 5 s. Found by running the supervisor against live public feeds. |
| 2026-10-02 | fix | mapping | team ids follow ticker order (MIA @ TOR was [TOR,MIA] vs [-MIA,-TOR]); old rows distrusted and regenerated. Host row still old until deploy. |
| 2026-10-02 | fix | ops | exit 78 only for true stop conditions; watchdog; StartLimit off; streaming WAL replay (20k rows 0.6 s, 16 MB RSS). |
| 2026-10-02 | add | settlement | exchange-evidence completion, P&L, incidents; ten-completion epoch path; resize wired. |
| 2026-10-02 | add | wal | snapshot+compaction, 8 crash points tested. |
| 2026-10-02 | commit | `6fc872e` `f349098` `e15b53c` | see PRE_OCT3_ACCEPTANCE_REPORT.md. Not deployed (permission boundary). |
| 2026-10-02 | host | audit | chronyd OOM-killed Sep 16, NTP inactive, skew <= ~1 s; unit has no watchdog; deployed binary holds state in memory only. |
| 2026-10-03 | deploy | binary `1a612391…7031` | built from `5087369` on a throwaway ARM64 builder (terminated, role deleted, permission file removed). DEPLOY_OK, watchdog live, WAL active. |
| 2026-10-03 | host | recovery | clean restart 12 s, SIGKILL 14 s (23 s to full resume); replay, no quarantine, histories/mapping/epoch/cash preserved; duplicate writer refused. |
| 2026-10-03 | fix | engine | in-game history lost across unobserved time (quote gap > 30 s, supervisor restart). Committed, not yet deployed. |
| 2026-10-03 | fix | wal | compaction row override was never wired (reflowed edit no-op); host scratch proof failed, fixed, re-proved on host. |
| 2026-10-03 | deploy | binary `e5012339…` then `bf6cdc4b…` | first changed Policy fields -> old WAL quarantined (kept), P0 alert delivered; final deploy replayed cleanly. Source `d6a858d`. |
| 2026-10-03 | host | verification | WAL, snapshots (scratch), 24/24 polling, orientation, watchdog, restart 13/14/14 s, SIGKILL 14 s restart / 23 s resume, Gap rows x3, duplicate writer refused. Evidence in acceptance/evidence. |
