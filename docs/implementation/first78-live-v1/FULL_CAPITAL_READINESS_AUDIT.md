# Full-capital readiness audit — FIRST78 Live V1 (NBA Bot 001)

Date: 2026-10-03. Auditor: Claude Code (adversarial re-audit after the hardening pass). Evidence class: FIXTURE / SIMULATED_FILL unless a line says
HOST or PRODUCTION. Nothing here arms, authorizes or trades. Strategy is frozen.

## 1. DEPLOYMENT (this pass)
{{DEPLOYMENT}}

## 2. Gate verdicts

Two gates, deliberately separate:
- **CANARY_READY** — safe to arm at the current small epoch budget with a human watching: the code is identical to what was tested, every
  known way to lose more than the budget is bounded, and what is unobserved is labelled.
- **FULL_CAPITAL_READY** — safe to scale without watching: requires owner decisions that cannot be inferred and production evidence that cannot exist
  before real trades.

{{GATES_TABLE}}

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
{{BLOCKERS}}

## 5. What was NOT verified (honest list)
- No production order, fill, fee, settlement or 429 has been observed by this binary; every economic path is fixture-proven only.
- The 25→1 ladder against the real book (liquidity at 25¢ and below) is untested live; the 1,500-contract impact case is not measured.
- Alert push cannot be tested until the owner provides a topic and the host role is granted `sns:Publish` on it
  (the instance role `momento-paper-ec2` is not authorized for `sns:ListTopics`; `Publish` on a specific topic was not probed because no topic exists).
- `cargo-mutants` is not installed; a manual 12-mutant round was run instead.
- Workspace-wide clippy/tests are not clean because of unrelated pre-existing findings in other crates (listed in PRODUCTION_HARDENING_V2.md).
