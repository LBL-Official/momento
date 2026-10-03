# FIRST78 Live V1 — owner decision packets

> **RESOLVED 2026-10-02/03.** All five fields below were answered by the owner and are implemented and tested; the
> authoritative statement is `PRODUCTION_POLICY_V1.md` and `execution_contract_v1.json` (`unresolved_owner_input` is
> empty). The text below is kept as the historical question record.

Five owner-policy fields remain unnamed (`execution_contract_v1.json`, `owner_blanks`). They block **ARMED**
only. They do not block DEPLOYED, HEALTHY, CONNECTED, POLLING or SHADOW. No choice is made here.
Shadow keeps today's behaviour (shown as "current"). Every option below that says *supported* is already a
configuration value with a default equal to the current behaviour and a test; *not built* means the owner's
choice decides what has to be written.

Sources: `SPECIFICATION.txt` (S), `MOMENTO_LIVE_BOT_001_LEDGER_STATE_MACHINE_V1.md` (L),
`OPERATIONS_AND_CAPITAL_V1.md` (O), `CURSOR_IMPLEMENTATION_PLAN_2026-10-03.md` (P), `AGENTS.md` (A).

---

## 1. Session boundary and eight-trade counting

```
FIELD: session_boundary_and_eight_trade_count
WHY NEEDED: S §10 caps initiated positions at 8 "per trading day/session" across KXNBA + KXNCAAB and
  requires an atomic capacity check. It names neither where a session starts nor what consumes a slot.
CURRENT CODE BEHAVIOR: session = America/Los_Angeles calendar day (starts 00:00 LA). Every admission
  consumes one slot, including an order that never fills ("keeps one daily slot for every admitted
  attempt"). Slots are never released. A late slate that crosses midnight LA is split across two sessions.
EXISTING SPEC LANGUAGE: S §10 "Two simultaneous signals must not both observe 'one slot remaining' and
  create Trade 8 and Trade 9." P: "Unified NBA/NCAAB eight-trade cap and the exact trading-session boundary;
  admission/nonfill/partial-fill counting and reservation release semantics."
ANY HISTORICAL MOMENTO BEHAVIOR: MLB 001 capped *concurrently open* positions (5, Risk-enforced) and one
  logical position per game (A). It had no per-day cap, so there is no precedent for either choice.
OPTION A: LA calendar day; every admission counts (current).
OPTION B: session starts at a chosen LA hour (e.g. after the last West Coast game ends); every admission counts.
OPTION C: as A or B, but an admission that ends with zero fills releases its slot.
CONSEQUENCES: A is simplest but can split one evening slate and burn slots on non-fills. B keeps one slate
  in one session. C raises the realised trade count but needs a defined release moment (ack-expired? cancel
  confirmed?) and interacts with "no re-entry after a prior touch".
TESTS AFFECTED: session_cap_is_configurable_and_defaults_to_eight, session_boundary_hour_moves_which_trades_share_a_session,
  the ten-completion epoch tests (they use day boundaries).
RECOMMENDED MACHINE-READABLE REPRESENTATION:
  max_trades_per_session: 8          # SUPPORTED
  session_start_hour_la: 0..23       # SUPPORTED (0 = calendar day)
  slot_release_on_zero_fill: bool    # NOT BUILT (only needed for option C)
```

## 2. Entry reprice timing and lifetime

```
FIELD: entry_reprice_timing_and_lifetime
WHY NEEDED: the post-only ladder 78→79→80→81→82 needs a time between levels and a lifetime; neither is named.
CURRENT CODE BEHAVIOR: entry_reprice_ms = 1000. A level is replaced when >=1000 ms have passed since the last
  and the price is below 82. The ladder stops at 82 or when the selected midpoint reaches 86 or eligibility
  ends. There is no separate total-lifetime cap. In practice the supervisor sees a new quote every ~5 s tick
  (REST polling), so the effective step is max(entry_reprice_ms, tick).
EXISTING SPEC LANGUAGE: P "Entry 78→79→80→81→82¢, post-only, precise reprice timing and lifetime; cancel
  unfilled remainder at selected midpoint >=86¢ or when eligibility ends." Contract: entry_reprice_timing
  { implemented_shadow_ms: 1000 } (unresolved).
ANY HISTORICAL MOMENTO BEHAVIOR: MLB 001 entered maker-only at 80–83¢ (max 83) with one logical position per game.
OPTION A: 1000 ms per level (current); total ladder <= 5 levels.
OPTION B: a longer dwell (e.g. 3–5 s) so a resting bid has time to be hit before it is lifted.
OPTION C: B plus a hard total lifetime (cancel the remainder after T seconds regardless of price).
CONSEQUENCES: shorter dwell climbs to 82 faster (worse average entry, fewer unfilled); longer dwell risks the
  touch moving away. Until quotes arrive by stream, anything below the poll interval has no effect.
TESTS AFFECTED: lane/entry ladder tests, first78 climb tests, fault test crash_during_cancel (uses 1500 ms).
RECOMMENDED REPRESENTATION:
  entry_reprice_ms: i64              # SUPPORTED
  entry_max_lifetime_ms: Option<i64> # NOT BUILT (option C)
```

## 3. Deterioration comparator

```
FIELD: deterioration_comparator
WHY NEEDED: after the opponent trigger (36¢) a *rising* opponent means the original position is getting worse;
  the spec requires cancelling the passive hedge and exiting directly. "Rising" must be defined.
CURRENT CODE BEHAVIOR: deterioration when the opponent midpoint (half-cent units, mid2) exceeds its
  post-trigger low by more than deterioration_margin_mid2 (default 0 = ANY rise). One half-cent of bid/ask
  jitter above the low is enough to cancel the hedge and start the 25→1 direct-exit ladder.
EXISTING SPEC LANGUAGE: S "Branch B — deterioration after trigger: ... 36 -> 37 -> 38 ... Do not perform
  35 -> 34 -> 33 ... Instead: cancel passive hedge orders; transition = EMERGENCY_DIRECT_EXIT."
  L: "Opponent deterioration never causes the hedge bid to move downward."
ANY HISTORICAL MOMENTO BEHAVIOR: none (MLB had no maker-hedge/direct-exit path).
OPTION A: any rise above the low (current).
OPTION B: a rise of more than a margin (e.g. 1¢ = 2 mid2 units).
OPTION C: B plus persistence (the rise must hold for N seconds / M consecutive observations).
CONSEQUENCES: A is the most protective and the most expensive: spurious taker exits at progressively worse
  prices. B/C reduce churn but accept more adverse movement before exiting.
TESTS AFFECTED: deterioration_margin_decides_what_counts_as_the_opponent_getting_worse,
  deterioration_does_not_become_floor25_because_residual_remains, ladder tests.
RECOMMENDED REPRESENTATION:
  deterioration_margin_mid2: u32     # SUPPORTED (0 = any rise)
  deterioration_persist_ms: Option<i64>  # NOT BUILT (option C)
```

## 4. Hedge timeout and retry limits

```
FIELD: hedge_timeout_retry_limits
WHY NEEDED: a resting maker hedge can sit unfilled. The spec forbids waiting indefinitely for a stale bid
  but does not say how long, how many reposts, or what to do at the limit.
CURRENT CODE BEHAVIOR: no timeout. The hedge rests at <=35¢ and only ratchets down as the opponent falls; it is
  cancelled only by deterioration or entry closure. An UNKNOWN outcome blocks all dependent actions until read
  by client id; a proven-absent order is re-staged under a NEW client id (never a blind retry).
EXISTING SPEC LANGUAGE: S "Do not leave the system waiting indefinitely for a stale maker bid." O "Never retry
  an ambiguous submission with a fresh client ID." P "Hedge ratchet, deterioration comparator, timeout/retry
  limits, exit execution controls, price protection and recovery escalation."
ANY HISTORICAL MOMENTO BEHAVIOR: MLB 001 used reduce-only IOC liquidation with no maker hedge.
OPTION A: no time limit; rely on deterioration and the 25→1 ladder (current).
OPTION B: if still unhedged after T seconds, cancel the hedge and enter the direct-exit ladder.
OPTION C: allow up to N reposts (each re-reading the book), then behave as B.
OPTION D: at the limit, stop and hold (alert only, no exit).
CONSEQUENCES: B/C bound time in an unhedged state at the cost of taker exits; D leaves risk open and needs
  an operator. Each changes what the engine does with an open position, so none is implemented before choice.
TESTS AFFECTED: hedge lifecycle tests, ladder tests, property_conservation_and_exit_never_exceed_residual.
RECOMMENDED REPRESENTATION:
  hedge_max_working_ms: Option<i64>        # NOT BUILT
  hedge_max_reposts: Option<u32>           # NOT BUILT
  hedge_on_limit: "DIRECT_EXIT" | "HOLD"   # NOT BUILT
```

## 5. Exposure and drawdown limits

```
FIELD: exposure_drawdown_limits
WHY NEEDED: nothing bounds total open risk or cumulative loss beyond the per-trade 6% budget, the session
  cap and available cash.
CURRENT CODE BEHAVIOR: admission requires cash − reserved trade budgets >= the new budget. Optional
  max_reserved_budget_cents (default None) refuses admission when open trade budgets would exceed it
  (reason EXPOSURE_LIMIT). No drawdown breaker. Settlement ingestion now produces exact realised P&L per trade,
  but nothing consumes it for limits.
EXISTING SPEC LANGUAGE: O "PORTFOLIO_CAUTION: Apply configured caution/exposure limits"; O P1 "drawdown threshold:
  Alert and incident state; block entries where required; continue safe risk management." S "Cash-flow-adjusted
  drawdown must name its basis (realized strategy capital versus marked account equity)."
ANY HISTORICAL MOMENTO BEHAVIOR: MLB 001: maximum 5 simultaneously open positions, 12.5% of the weekly snapshot per
  position, Risk-enforced (A).
OPTION A: no extra limit (current default).
OPTION B: absolute cap on reserved open budgets (cents) — supported today.
OPTION C: realised-drawdown breaker from epoch start (needs a threshold and a basis; realised P&L is available).
OPTION D: marked-equity drawdown breaker (needs unrealised valuation, which the account feed does not give per trade).
CONSEQUENCES: B is the simplest hard bound on concurrent risk. C is straightforward and conservative. D needs a
  valuation source and risks tripping on mark noise.
TESTS AFFECTED: exposure_limit_blocks_admission_when_reserved_budgets_would_exceed_it, admission tests.
RECOMMENDED REPRESENTATION:
  max_reserved_budget_cents: Option<u64>   # SUPPORTED
  drawdown_limit_bps: Option<u32>, drawdown_basis: "REALIZED" | "MARKED"   # NOT BUILT
  drawdown_action: "NO_NEW_ENTRIES" | "EXECUTION_LOCKED"                   # NOT BUILT
```

---

## Engineering parameters chosen without an owner decision (for review)

| Parameter | Value | Why |
|---|---|---|
| `account_max_age_ms` | 120 000 | Account is read every 60 s; the previous reuse of the 5 s sports bound would have burned most first touches. |
| supervisor tick | 5 s | Finer first-touch detection than 15 s; REST polling still cannot see a touch that reverses between polls. |
| `quote_max_age_ms`, `sports_max_age_ms` | 5 000 | Unchanged contract values. |
| reconciliation cadence | 60 s | Unchanged. |
| WAL compaction | 16 MiB or 30 000 rows | ~every 2–5 h at observed volume. |
| WAL archive retention | 24 h | Bounded disk; ledgers and evidence packages are never pruned. |
