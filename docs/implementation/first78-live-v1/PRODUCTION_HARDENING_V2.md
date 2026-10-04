# Production hardening V2 — execution safety and full-capital readiness

Scope: the FIRST78 Live V1 strategy is **frozen** (no entry, hedge, sizing, timeout or epoch rule changed; policy hash unchanged — the new
`loss` limits are skip-serialized while unset). This pass hardened what the strategy runs on. Evidence class for everything below is
`FIXTURE / SIMULATED_FILL` unless stated; no production order was sent, no synthetic production trade was made, nothing was armed.

Companion: [FULL_CAPITAL_READINESS_AUDIT.md](FULL_CAPITAL_READINESS_AUDIT.md) (gates, classification, remaining blockers).

## 1. Emergency exit ladder is a finite, explicit state machine (issue 1)
`strategies/nba/src/live_v1.rs`, `ExitLadderState`, `manage`.
- Rungs 25 → 1 are derived from **venue evidence**: a rung is done when its emergency order is `Filled` or `Cancelled`. No extra persisted counter,
  so a replay/restart reconstructs the position on the ladder exactly; there is no way to loop.
- States: `Inactive, Active, FloorAttemptPending, FloorAttempted, FloorExhausted, Flat, ReconciliationRequired, Unknown`.
- Exit orders that never reached the exchange (refused/rejected) may be retried at the same rung at most `MAX_UNSENT_EXIT_ATTEMPTS = 3` times, then
  the ladder holds with `EXIT_ORDER_REFUSED_REPEATEDLY` (P0 alert). An UNKNOWN exit is read back, never retried.
- When the 1¢ rung has finished and unpaired A remains: `FloorExhausted`, one `Block EXIT_FLOOR_EXHAUSTED` (P0 alert), **no further orders**, and
  `admit` refuses every new entry portfolio-wide (`EMERGENCY_EXPOSURE_UNRESOLVED`) until the exposure is resolved.
- Tests: `strategies/nba/tests/live_v1_exits.rs` (finite ladder, floor partial, timeout at floor, restart cases, repeated unsent, randomized
  bounded/monotone/never-oversell property test).

## 2. No optimistic exit depth (issue 2)
`economic_comparison(...) -> Available | Unavailable(reason)`. The pairing-vs-exit comparison is computed only from fresh, well-formed, same-instant
evidence (A and B books and A depth). Any missing/stale/skewed/malformed input makes it `Unavailable(code)`; the hedge then **continues** (the owner
rule: never abandon the pairing on a number that cannot be trusted). Hard ceiling (50¢) and the 25¢ B rule are unaffected. `HedgeDecision` carries
`comparison_unavailable`, `depth_qty`, `depth_age_ms`; the Control Room shows UNAVAILABLE, never a fabricated 0.

## 3. Write-side rate governor (issue 3)
`apps/nba-001/src/v1/writegov.rs`, wired in `pipeline.rs` for every create and cancel. Account limits come from the exchange (`account_limits.json`):
Basic tier read 200/s, write 100/s; endpoint costs from the table (default 10, DELETE order 2). Token bucket with a priority reserve:

| class | write | may spend down to |
|---|---|---|
| P0 | emergency direct exit | always (may overdraw) |
| P1 | hedge; cancels that prevent over-fill/over-hedge | overdraft to 75% of capacity |
| P2 | recovery write for an UNKNOWN economic order | zero |
| P3 | new entry | leaves 30% |
| P4 | entry reprice | leaves 50% |

A 429 drains the bucket and starts a backoff during which only risk probes go. A deferred write simply **stays Staged** (orders) or is re-emitted by the
engine (cancels), so deferral can never create a duplicate economic order; entry orders older than `entry_max_wait_ms` are withdrawn, risk orders never
expire. Unknown limits fail conservative for entries (P3/P4 refused) while risk writes keep their capability. Control Room: `write_governor`.

## 4. Portfolio loss circuit breaker (issue 4) — mechanism done, thresholds are an owner decision
`LossLimits` (policy; unset = inert), `LossState`, `evaluate_loss`, `Input::BreakerReset`. See
[LOSS_BREAKER_OWNER_DECISION.md](LOSS_BREAKER_OWNER_DECISION.md). New entries only; open positions/hedges/exits/the ladder are always managed.
Latched (an improving mark never re-arms), restart-safe (WAL-replayed), session latch ends only with its 04:00-LA session (DST-aware), a deposit cannot
erase a session loss, epoch drawdown latches until `BreakerReset{EPOCH}` (which rebases the peak) or a new epoch. Open positions are marked
conservatively (pairs at 100¢; residual at fresh depth net of fees, else 0; never a midpoint). **No threshold values were invented.**

## 5. Human alert delivery (issue 5)
`apps/nba-001/src/v1/alerts.rs`. P0/P1 alerts persist durably, are journaled (`NBA001_ALERT …`) and retried with backoff. New P0 classes raised from
engine blocks: `EXIT_FLOOR_EXHAUSTED`, `EXIT_ORDER_REFUSED_REPEATEDLY`, `LOSS_BREAKER_TRIPPED`, `FEE_ACTUAL_MISMATCH`, plus fractional holdings, fee-model
mismatch. External push is an **owner-configured** SNS topic in `<state_dir>/alert_destination.json`
(`{"kind":"sns","topic_arn":"arn:aws:sns:…","region":"us-east-1"}`); with no file the Control Room says `HUMAN_PUSH_ALERT_CHANNEL_NOT_CONFIGURED` /
`JOURNAL_ONLY_NO_HUMAN_CHANNEL`. No destination is guessed. Control Room `alert_delivery`: channel, pending, health, last delivery age, destination error.

## 6. Fractional quantity (issue 6) — option B, resolved truthfully
V1 is **whole-contract only and fails closed**: `count_fp` is parsed exactly in hundredths; a non-whole order/fill count is a read error (hold);
fractional settlement counts are a P0 `UNSUPPORTED_PRECISION` incident; a fractional holding is a P0 incident that blocks new entries; book depth is
floored (conservative for selling). Nothing is ever rounded into a position or P&L. The old misleading label `HUNDREDTHS_LEDGER` was replaced by
`WHOLE_CONTRACTS_ONLY_FAIL_CLOSED`; the Control Room `quantity` block shows precision, `fractional_compatible:false`, last incompatible evidence.
Fractional trading support would be a separate change (exact fixed-point through reducer, WAL, venue, settlement); it is not needed for FIRST78.

## 7. Deployment guard (issue 7)
`deploy/nba001-deploy-guard.py` (tests: `deploy/test_nba001_deploy_guard.py`), run by `nba001-atomic-deploy.sh` **before anything on the host is modified**;
exit 75 + `DEPLOY_ABORT_LIVE_EXPOSURE`. The running engine publishes `deploy_guard` in `status.json` (`FLAT | EXPOSED | UNKNOWN`) from
`Engine::exposure_report()` (open positions, non-final orders, UNKNOWN/INCONSISTENT orders, unsettled books, open entries) plus a fresh clean
reconciliation with zero positions and zero resting orders. A pre-guard binary falls back to exchange-side evidence only (fresh recon, zero positions, zero
resting, zero UNKNOWN outbox). Stale heartbeat, unreadable evidence or a WAL without status → abort. The guard script ships in the signed bundle.

## 8. Adversarial model-based tests (issue 8)
`strategies/nba/tests/live_v1_adversarial.rs`: a seeded generator (400 seeds × 500–600 steps, chaos and calm modes) drives Sports, Quote A/B, Depth, Account,
Ack, Fill, duplicate Fill, late Fill, Cancel/CancelAck/NotFound, Reject, Ambiguous (UNKNOWN), Complete, Resize, Gap, Tick, incidents and
restart (serde round-trip) with a venue responder that answers what the engine asked, **checking every emitted action against the state right after
each event**. A failure prints seed, step and the last 8 inputs. Coverage is asserted (non-vacuous): ~450 entries, ~160–200 hedges, 16–31 emergency exits,
50+ completions per run. Deterministic: two runs print identical coverage.

| # | invariant | where |
|---|---|---|
| 1,2 | no entry without an accepted first touch (history certain at touch); one FIRST78 event per game | adversarial |
| 3 | no entry after terminal close | adversarial |
| 4,5,6 | ≤82¢, below ask, Q3 and mid<85 | adversarial + 85¢ boundary test |
| 7,8,10 | hedge needs a real A fill; ≤ unpaired A; no overhedge | adversarial + 36¢ boundary test |
| 9,17,18 | exit reduce-only ≤ reconciled A; 25..1 only; floor not spammed | adversarial + ladder tests |
| 11,12,13 | no duplicate economic order; UNKNOWN never retried; crash can't duplicate | adversarial + `pipeline::fault_tests` (17 crash cases) |
| 14,15 | session cap / 8-slot cap at admission | adversarial (cap 3 / 2 slots) |
| 16 | reservations ≤ collateral at admission | adversarial |
| 19 | completion counted once | adversarial |
| 20,21,22 | resize needs 10 completions, LA window, never a deposit | `oct3_policy::resize_needs_ten…` |
| 23 | disarm/NoNewEntries blocks entries, risk still managed | adversarial + loss-breaker tests |
| 24 | storage corruption fails closed | `wal` / `fault_tests::corrupt_wal_row…` |
| 25 | no "flat" from an ACK/intention | adversarial (completion only from settled evidence) |

Findings the generator surfaced (fixed in the harness or documented, none changed the strategy): (a) the harness first treated "history uncertain" as
checked at submit time — the correct invariant is "accepted at touch"; (b) admission caps (14/15) hold at admission, but a venue **late fill** on a trade
whose zero-fill entry had already been released can push physical positions above 8 — that is a venue fact, bounded by the 25¢ rungs and visible in the
Control Room; (c) after a `Gap`, an already-accepted entry keeps repricing from fresh quotes (the Gap clears quotes and account-clean, so nothing goes
out until both return) — documented as intended.
Manual mutation round (no `cargo-mutants` in the toolchain): 12 mutants of entry cap, both caps, abandon boundary (found a surviving mutant → boundary
test added), hedge trigger boundary (found a surviving mutant → test added), unsent-retry bound, session/epoch breakers, entries-allowed — all killed.

## 9. Engineering defaults review (issue 9)
See the audit §3. Owner-resolved values were not touched.

## 10. Fee model vs live market metadata (issue 10)
`apps/nba-001/src/v1/feeverify.rs`, `Engine.fee_audit`. Live `GET /series/KXNBAGAME` (read 2026-10-03, `last_updated_ts 2026-10-01T21:46:09Z`):
`fee_type = quadratic_with_maker_fees`, `fee_multiplier = 1`; market `price_level_structure = linear_cent`. The binary models
`QuadraticWithMakerFees`, multiplier 1000/1000, `BalancePrecision::Cent` (taker 0.07, maker 0.0175, rounded up to the cent): **matches** (fixture test from the
live JSON). The coefficients and rounding are not in the API metadata; they are verified by the recorded-fill test (3 maker at 78¢ → 0.0100) and
**by the per-fill audit**. Runtime: the supervisor re-reads the series every 10 min while flat; unsupported/changed type or multiplier → P0
`fee-model-mismatch` (NoNewEntries); unreadable for >6 h (or never verified) → P1 `fee-unverified`; verified again → incidents cleared. After every real fill with a
read fee the engine records `EXPECTED_FEE_CC / ACTUAL_FEE_CC / DELTA_CC` (Control Room `fees.actual_vs_expected`); any nonzero delta raises P1
`fee-actual-mismatch` (NoNewEntries) that only the owner resolves — **before scaling**. Unread fees count as `unread`, never zero.

## 11. Control Room (issue 11)
New blocks in `v1_control_room.json`: `emergency[]` (exit_state, current rung, rungs completed, floor attempted/exhausted, residual, last exit order,
reconciliation state), `economic_comparison` (status/reason/pairing/exit value/depth age/depth qty per game + `ECONOMIC_COMPARE_*` counters), `write_governor`,
`loss_breaker`, `alert_delivery`, `quantity`, `fees`, `deploy_guard`. Unobserved values are `UNAVAILABLE`/`UNKNOWN`/`NEVER`, never 0.

## 12. Low-latency path (issue 12)
A/B on the same Mac, same benchmark (`cargo test --release -p momento-nba-001 bench_book_event_to_order -- --ignored`), baseline commit `9c5000e` vs this pass:

| stage (p50 ms) | baseline | hardened (2 runs) |
|---|---|---|
| reducer decision | 0.020 | 0.017 – 0.019 |
| durable commit | 0.014 | 0.013 – 0.014 |
| signal → durable intent | 4.016 | 4.10 – 4.18 |
| durable intent → boundary | 0.332 | 0.342 – 0.353 |
| event → send | 4.456 | 4.46 – 4.55 |

Differences are within noise (the 4 ms is this Mac's fsync; the production host's measured fsync p50 is 1.95 ms). Persist-before-send is unchanged; the
fee/series read runs only while flat; the governor is O(1) per write; no blocking work was added to the hot path.

## 13. REST authority / WS shadow (issue 13)
Unchanged: REST is the decision authority, WS stays shadow; promotion remains gated by `MLB_FAST_PATH_TO_NBA_V1.md` §7.

## 14. Readiness gates (issue 14)
`CANARY_READY` and `FULL_CAPITAL_READY` are separate gates in the audit. Immutable evidence: per-trade `SIGNAL`/`FINAL` packages (now correctly labelled
`PRODUCTION_*` in ARMED/AUTHORIZED_DISARMED mode — they were hard-coded to the shadow label before; a real defect, fixed) and **scaling checkpoint
packages** `evidence/SCALING_CHECKPOINT_{001,005,010,020,050,100}.json` written once (create_new + fsync) when the completed-trade count reaches N.

## Defects found and fixed during the pass (class E)
1. Evidence class hard-coded to `FIRST78_LIVE_V1_SHADOW` — real fills would have been labelled `SIMULATED_FILL`.
2. `HUNDREDTHS_LEDGER` label and `FRACTIONAL_FILLS_SUPPORTED` comment claimed fractional support the V1 path does not have.
3. Optimistic exit-depth fallback in the pairing-vs-exit comparison (issue 2).
4. Unbounded-in-principle emergency retry (issue 1).
5. Alert channel was journald-only with a note; now explicit and externally configurable.
6. Surviving boundary mutants (85¢, 36¢) had no direct tests.

## Validation
`cargo fmt --all -- --check`, `cargo clippy -p momento-nba-001 -p momento-strategy-nba -p momento-kalshi --all-targets --all-features -- -D warnings`,
`cargo test --locked` for the same packages (default and `--all-features`), release builds (default and `production-orders`), 17-case crash matrix,
adversarial suite twice (identical), benchmarks A/B. **Not clean workspace-wide, unrelated to this work:** `momento-trading-engine`,
`momento-jump-fills-read`, `momento-research-features` carry pre-existing clippy findings under the newer toolchain and one MLB test
(`crossing_40_submits_after_risk`, empty `mode` in a fixture TOML) fails with `--all-features`; none of those files were touched.

## Addendum 2026-10-04 — fleet lanes
The reservation model gained an independent exact hedge-collateral proof and integer capacity units (see `FIRST78_FLEET_V2.md` §3–4). The write governor, loss breaker, fee audit,
deploy guard and Control Room apply unchanged to all four lanes; the adversarial suite now also checks one-admission-per-game, lane immutability, lane/window agreement at the first touch,
capacity ≤ portfolio units and admission-time conservative + exact collateral, across NBA and P5-NCAAB games (four lanes each traded 37–157 times per run); 14 lane mutants killed.
