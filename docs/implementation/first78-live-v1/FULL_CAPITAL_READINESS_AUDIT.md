# Full-capital readiness audit — FIRST78 Live V1 (NBA Bot 001)

Date: 2026-10-03. Auditor: Claude Code (adversarial re-audit after the hardening pass). Evidence class: FIXTURE / SIMULATED_FILL unless a line says
HOST or PRODUCTION. Nothing here arms, authorizes or trades. Strategy is frozen.

## 1. DEPLOYMENT (this pass)
Deployed 2026-10-03 ~09:20 UTC to host `i-0f0849d5829476c31` (us-east-1), **only after** the guard proved the host flat (zero positions, zero resting orders, zero
unknown outbox, fresh clean reconciliation, no trade in the engine).

| | value |
|---|---|
| binary sha256 | `8d2612712dd85f4b99a5c4d206be697ad8594bb9a28ceccd037a5095f8b1f559` (build `nba001-20261003T085533Z`, source = commit `ce0043c`'s tree before the docs/fmt-only commits; previous `cd576d9c…`, kept as `/usr/local/bin/momento-nba-001.cd576d9c.bak`) |
| policy hash | `5466ce8e7360ac0376fa31b0846262ce63b0c6a6369938255d592230e453a8ec` (**unchanged**) |
| config hash | `2c9e259e7731d4bfc0f5420ec27dcd964fa1a7e0902ab9827bd75cfacac60807` (**unchanged**) |
| contract sha256 | `59e081028694…` (**unchanged**) |
| mode | `FIRST78_LIVE_V1_PRODUCTION_CAPABLE_SHADOW`, **ARMED = false, EXECUTING = false**, feed authority REST, WS shadow ACTIVE |
| authorization | not copied, not rewritten. The old file is bound to `cd576d9c…` and now fails only `BOUND_TO_BINARY` — exactly as intended. |
| pre-deploy proof | new binary run one-shot against a **copy** of the live state (no secret, no venue access): full WAL recovery without `REPLAY_DIVERGENCE`, hashes unchanged |
| post-deploy | heartbeat fresh, healthy, reconciled, cash $57.9782, 0 positions/orders, `deploy_guard FLAT`, fee schedule `VERIFIED`, write limits from the account endpoint (100/s), WAL healthy |

Note: the first start replayed the whole WAL from the archives (the old binary's snapshot is not loadable by the new one: it recovered from snapshot seq 0 and
replayed 70k rows without divergence); the new binary writes new snapshots.

**To arm (owner only; this agent did not and will not without an explicit instruction in the turn).** Verify the gates in the Control Room, then:
```bash
/tmp/ssm.sh "/usr/local/libexec/nba001-authorize.sh write true 2026-10-04T12:00:00Z owner-chat-approval"
```
(`/tmp/ssm.sh` is the SSM wrapper used in this session: `aws ssm send-command … AWS-RunShellScript` against `i-0f0849d5829476c31`.) The file binds to the hashes the running
process reports. Kill switch: `nba001-authorize.sh disarm`. First game tonight tips 23:00 UTC.

## 2. Gate verdicts

Two gates, deliberately separate:
- **CANARY_READY** — safe to arm at the current small epoch budget with a human watching: the code is identical to what was tested, every
  known way to lose more than the budget is bounded, and what is unobserved is labelled.
- **FULL_CAPITAL_READY** — safe to scale without watching: requires owner decisions that cannot be inferred and production evidence that cannot exist
  before real trades.

| Gate | Verdict | Evidence / reason |
|---|---|---|
| CODE_IDENTITY | **PASS** | running sha256 == built bundle sha256 == `8d261271…`; source tree committed and clean at build time; hashes recorded above |
| FIRST78_STRATEGY_IDENTITY | **PASS** | policy hash `5466ce8e…` and config hash `2c9e259e…` identical to the previously armed binary; no strategy rule changed (adversarial suite pins the 25 invariants) |
| ORDER_STATE_MACHINE | **PASS** | `orders.rs` + adversarial model-based suite + 17-case crash matrix |
| EMERGENCY_EXIT_BOUNDING | **PASS** | finite 25→1 ladder from venue evidence, `FloorExhausted` ⇒ P0 + global entry block; real-book liquidity at 25¢ and below untested (production-only) |
| DEPTH_ECONOMICS | **PASS** | `Available/Unavailable`; no fabricated depth; hedge continues when unavailable |
| WRITE_RATE_GOVERNOR | **PASS** | P0–P4, reserve, 429 backoff, deferral without duplicates; limits read from the account (Basic 100 writes/s); behaviour under a real 429 unobserved |
| PORTFOLIO_LOSS_BREAKER | **FAIL (FULL_CAPITAL) / mechanism PASS** | thresholds are an owner decision and are unset: breaker inert, Control Room says `THRESHOLDS_UNRESOLVED` |
| HUMAN_ALERTING | **FAIL (FULL_CAPITAL) / path PASS** | alerts reach journald only; no topic exists, host role has no SNS permission; `alert_destination.json` absent |
| FRACTIONAL_QUANTITY_SUPPORT | **PASS** | resolved as whole-contract-only, fail closed end to end; labelled truthfully |
| WAL_RECOVERY | **PASS** | corruption fails closed; replay of the live WAL copy and of the real restart verified without divergence |
| UNKNOWN_ORDER_RECOVERY | **PASS** | fixture/fault matrix (read-back, proven-absent re-stage under a new id, never blind retry); real venue eventual-consistency unobserved |
| SETTLEMENT | **PASS (fixtures) / production evidence pending** | completion only from exchange settlement rows + finalized market; no real settlement observed yet |
| FEES | **PASS (schedule) / per-fill audit pending** | live KXNBAGAME metadata matches the model; per-fill EXPECTED/ACTUAL/DELTA armed; first real fill must show delta 0 |
| FEEDS | **PASS** | REST authority healthy, WS shadow ACTIVE, ESPN clock hardening deployed earlier |
| HOST_HEALTH | **PASS** | chronyd active (stratum 4, ~0 offset), 4.7 GB disk free, 186 MB available / unit cap 190 MiB with ~68 MB used, 0 restarts; small instance (412 MB) remains a risk to watch |
| DEPLOYMENT_GUARD | **PASS** | exercised for real on this deploy (`DEPLOY_GUARD_OK LEGACY_EXCHANGE_FLAT_EVIDENCE`); 6 unit cases incl. exposed/unknown/stale/malformed |
| CANARY_READY | **PASS** | at the current epoch budget with a human watching: code identity proven, every loss path bounded (ladder, caps, collateral reserve, entry stops), unobserved values labelled. Arming is the owner's act. |
| FULL_CAPITAL_READY | **FAIL** | blockers in §4 |

## 3. Engineering defaults / TODO / unwrap review (issue 9)
Search of the production path (`apps/nba-001/src` excluding tests, `strategies/nba/src`, `crates/kalshi/src`) for TODO, FIXME, owner review, engineering
default, NOT_IMPLEMENTED, unwrap, expect, panic!, unreachable!, fallback, guessed, assumption, unsupported, UNAVAILABLE.

| Hit class | Count (approx.) | Class | Disposition |
|---|---|---|---|
| `TODO` / `FIXME` / `NOT_IMPLEMENTED` / `panic!` / `unreachable!` | 0 | — | none present |
| `owner review` / `engineering default` (4 `Policy` fields) | 4 | **B** observable conservative fallback | kept (owner-resolved values untouched): `account_max_age_ms` 120 s (= 2 recon cycles; stale ⇒ `ACCOUNT_UNRECONCILED` blocks entries, shown in Control Room), `max_quote_gap_ms` 30 s (gap ⇒ history uncertain ⇒ no entry), `hedge_reprice_ms` 1 s, `hedge_stale_ms` 20 s (stale B ⇒ `HedgeStale` exit, bounded by the finite ladder). Owner may keep or retune; none can create an order or exceed a limit. |
| `PAIR_SKEW_MS = 0` | 1 | **B** | comparison needs A and B books of the same instant, else `Unavailable` and the hedge continues (cannot abandon on skew) |
| read/write rate fallbacks | 3 | **B** | unknown limits ⇒ entries (P3/P4) refused, risk writes keep capability; endpoint cost default 10; limits observed from the account (`account_limits.json`: Basic, read 200/s, write 100/s) |
| fee-model fallbacks | 0 | — | removed: unsupported/changed fee type blocks entries (issue 10); an unread fee is `unread`, never 0 |
| depth freshness | 1 | **B** | now `Unavailable`, never an optimistic fallback (was **E**, fixed, issue 2) |
| market-active semantics | 1 | **B** | `status != active` ⇒ `MarketInactive` abandonment |
| position ownership | 1 | **B** | `foreign_state`: any position/resting order the engine did not open ⇒ block + P0; fractional holdings ⇒ P0 |
| order lookup eventual consistency | `NOT_FOUND_GRACE_S=10`, `READ_VISIBILITY_GRACE_S=15` | **B** | absence is proven only from a complete listing after the grace; otherwise UNKNOWN, never a retry |
| `.unwrap()` in `live_v1.rs` (8) | 8 | **A** | each sits behind a guard in the same function (Some-checked quote/sports, epochs after a successful resize, game looked up one line earlier); a panic would restart under systemd and replay the WAL (fail closed) |
| `.unwrap()` in `demo.rs`, `recon.rs:152` | 8 | **A** | demo-only binary path / `is_array()` guarded |
| `.unwrap()` serialization of derive-Serialize values (`wal.rs`, `portfolio_v1.rs`, `kalshi.rs`) | 5 | **A** | infallible by construction |
| `.expect()` | 7 | **A** | each states an invariant established lines earlier (non-empty deque, just-set slot, validated epochs) |
| `unsupported` (38) / `UNAVAILABLE` (53) | 91 | **B** | all are explicit fail-closed labels |
| Dead code (bin crate) | ~40 items | **A/B** | test-support APIs, diagnostic wire fields and the retired `EpochStore`/`ShadowBoundary`; crate-level `allow(dead_code)` with a comment; live-path dead code removed (`urgent_games`, two constants) |
| Evidence class hard-coded to shadow | 1 | **E** → fixed | real fills would have been labelled `SIMULATED_FILL` |
| `HUNDREDTHS_LEDGER` label / `FRACTIONAL_FILLS_SUPPORTED` comment | 2 | **E** → fixed | claimed fractional support that V1 does not have |
| No external human alert channel | 1 | **D** | see HUMAN_ALERTING |
| Loss thresholds unset | 1 | **D** | see PORTFOLIO_LOSS_BREAKER |

## 4. What remains before FULL_CAPITAL_READY (exact blockers)
1. **OWNER DECISION — portfolio loss thresholds** (`LOSS_BREAKER_OWNER_DECISION.md`): `max_session_realized_loss_bps`, `max_session_total_loss_bps`,
   `max_epoch_drawdown_bps`. Setting any of them changes the policy hash, so the new binary must be re-authorized after it.
2. **Human alert destination**: create an SNS topic (or choose another sink), grant the host role `sns:Publish` on it, write
   `/var/lib/momento/nba-001/alert_destination.json`, and watch one test alert arrive (P0 class). Until then a P0 such as `EXIT_FLOOR_EXHAUSTED` is only in the journal.
3. **Production evidence at the scaling checkpoints** (written automatically as immutable packages `evidence/SCALING_CHECKPOINT_{001,005,010,020,050,100}.json`):
   the first real fill must show `fees.actual_vs_expected.mismatches == 0`; the first real settlement must complete through the exchange rows; `WRITE_429`,
   `RISK_ACTIONS_RATE_LIMITED`, send→ACK latency and exit-ladder behaviour must be reviewed at N = 1, 5, 10 before raising size.

## 5. What was NOT verified (honest list)
- No production order, fill, fee, settlement or 429 has been observed by this binary; every economic path is fixture-proven only.
- The 25→1 ladder against the real book (liquidity at 25¢ and below) is untested live; the 1,500-contract impact case is not measured.
- Alert push cannot be tested until the owner provides a topic and the host role is granted `sns:Publish` on it
  (the instance role `momento-paper-ec2` is not authorized for `sns:ListTopics`; `Publish` on a specific topic was not probed because no topic exists).
- `cargo-mutants` is not installed; a manual 12-mutant round was run instead.
- Workspace-wide clippy/tests are not clean because of unrelated pre-existing findings in other crates (listed in PRODUCTION_HARDENING_V2.md).

## 6. Final verdicts
```
CODE_IDENTITY                 PASS
FIRST78_STRATEGY_IDENTITY     PASS
ORDER_STATE_MACHINE           PASS
EMERGENCY_EXIT_BOUNDING       PASS
DEPTH_ECONOMICS               PASS
WRITE_RATE_GOVERNOR           PASS
PORTFOLIO_LOSS_BREAKER        FAIL   (mechanism PASS; thresholds unresolved — owner decision)
HUMAN_ALERTING                FAIL   (path PASS; no destination, no SNS permission on the host role)
FRACTIONAL_QUANTITY_SUPPORT   PASS   (whole-contract only, fail closed, truthfully labelled)
WAL_RECOVERY                  PASS
UNKNOWN_ORDER_RECOVERY        PASS
SETTLEMENT                    PASS   (fixtures; first real settlement pending)
FEES                          PASS   (schedule verified; first real fill delta pending)
FEEDS                         PASS
HOST_HEALTH                   PASS
DEPLOYMENT_GUARD              PASS
CANARY_READY                  PASS   (binary deployed DISARMED; arming is the owner's act)
FULL_CAPITAL_READY            FAIL   (loss thresholds, human alert channel, production evidence at N=1/5/10)
```
