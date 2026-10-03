# FIRST78 Live V1 — owner-resolved production policy

Source: owner answers in chat, 2026-10-03 (this supersedes the unresolved fields in
`OWNER_DECISION_PACKETS.md` and the shadow defaults in `DECISION_REGISTER.md`). Recorded as given; engineering
defaults I added are marked **[ENG]** and are flagged for owner review.

## 1. Three independent portfolio controls (never conflated)

| Control | Value | Meaning |
|---|---|---|
| Session trade cap | **20** filled trades per session | Throughput limit, NBA + NCAAB combined |
| Concurrent hedge capacity | **8** open-or-reserved positions | Capital protection, not frequency |
| Compounding | 10 **completed** trades, overnight 01:00–03:00 America/Los_Angeles | Sizing epoch batch (unchanged contract) |

### 1.1 Session
- Session = 04:00 America/Los_Angeles → 03:59:59 the next day, DST-aware. `session_start_hour_la = 4`.
- A trade counts toward the 20 when it receives its **first actual entry fill**. A zero-fill cancelled attempt does not.
  Repricing, retries, hedge orders and direct exits belonging to a trade never create another session trade.
- Invariant `filled_trades_this_session <= 20`. [ENG] To keep that invariant with several working entries, an admitted
  entry that has not filled yet also counts against the cap until it is released.
- Reason code at the cap: `SESSION_TRADE_CAP_REACHED`.
- Durable: reconstructed from the WAL (fills) on restart. Never from memory only.

### 1.2 Concurrent slots (8)
- An admitted trade takes a slot and its reservation **before** its entry can go live.
- Zero fills, entry definitively cancelled, reconciliation shows no late fill, no position → slot and reservations released.
- Any fill → the trade is an open position and holds its slot **until the authoritative Kalshi completion/settlement
  lifecycle has completed and reconciliation confirms it**. It is NOT released because: the original side was
  directly exited, the position looks flat, a hedge pairs it, ESPN says final, or local state believes it is done.
- Reason code: `CONCURRENT_HEDGE_CAPACITY_LIMIT`.

### 1.3 Collateral reservation
Admission requires all of: `concurrent < 8`, `session < 20`, and

```
sum(remaining reservation of every open/reserved trade) + proposed entry reserve + proposed hedge reserve
    <= available reconciled collateral
```

- entry reserve = frozen epoch budget (6% of epoch equity).
- hedge reserve = **6% of epoch equity** (`hedge_reserve_bps = 600`), owner-stated "approximately".
- A working entry reserves its capital before it fills. Fewer than 8 open positions does not prove sufficient
  collateral; the reconciled account and reservations are authoritative. Reason code: `INSUFFICIENT_HEDGE_COLLATERAL`.
- Nominal ceiling: 8 × (6% + 6%) = 96% of epoch equity.

## 2. Entry

- FIRST78 stays the signal. Post-only maker ladder 78 → 79 → 80 → 81 → 82.
- Hard abandonment (terminal for the game; no re-entry, a later return to 78–82 never creates another attempt):
  1. selected-team fresh midpoint `>= 85¢` (`mid2 >= 170`), or
  2. NBA Q3 has ended (authoritative ESPN: period > 3, or period 3 with the clock at 0:00).
- On abandonment: cancel the entry, **reconcile**, and only then release anything.
  - No fills: confirm no racing/late fill, release entry + hedge reservations and the slot → `ENTRY_EXPIRED_UNFILLED`.
  - Partial fill: cancel the remainder immediately, reconcile late fills, accept the reconciled partial as the position
    size, reserve/manage the hedge for the actual position → `ENTRY_PARTIAL_REMAINDER_CANCELED`.
- A cancel acknowledgement is not proof of no fill: always cancel → reconcile → final filled quantity.
- Reason codes: `ENTRY_ACTIVE`, `ENTRY_PARTIAL`, `ENTRY_EXPIRED_PRICE_85`, `ENTRY_EXPIRED_Q3_END`,
  `ENTRY_EXPIRED_UNFILLED`, `ENTRY_PARTIAL_REMAINDER_CANCELED`. Deterministic and restart-safe (derived in the engine, hence the WAL).
- Reprice dwell per level: not named by the owner; [ENG] unchanged `entry_reprice_ms = 1000`, with a per-trade cap on entry
  orders so a refused/rejected rung cannot loop.

## 3. Hedge (opponent B reaches 36¢)

Goal after the trigger: get the residual original-A exposure fully paired by buying B YES as a post-only maker.

- `hedge_qty = max(0, A_long - B_long)` at every step, from authoritative fills. Never the originally requested quantity.
- Every reprice: **cancel → reconcile B fills/late fills → residual → new maker order for the residual**.
- **Price (adaptive aggressive maker), every fresh B book:**
  `candidate = min(best_bid + 1¢, best_ask − 1¢)`; never at or above the ask; if the spread is 1¢ stay at the best bid.
  When urgency rises (B moving against A so the normal price is being left behind, or the soft timeout), use
  `best_ask − 1¢`. Never cross the ask.
- B rising is **not** a trigger to abandon the hedge. B falling: follow it down with the passive hedge.
- **Two-sided operating region:** `25¢ < B <= dynamic economic ceiling`, hard ceiling **50¢**.
  - `B <= 25¢` (major recovery in A): stop chasing, cancel, reconcile, manage/exit residual A (existing floor-25 path).
  - **Dynamic ceiling:** before each upward reprice compare, using actual prices and fees (no midpoints):
    `pairing = 100 − candidate_B − hedge_fees` versus `direct_exit = executable A bid(s) for the residual − exit_fees`.
    Continue only while `pairing >= direct_exit`. If the exit needs more than the top bid, price it from the executable
    depth ladder. If the test fails or `B > 50¢`: cancel, reconcile, recompute residual, direct-exit only that residual.
  - Both alternatives are recorded in the ledger for every ceiling decision (`HEDGE_DECISION`).
- **Staged timeout, one clock from the first valid 36¢ trigger (repricing and partial fills never reset it):**
  - soft **15 s**: not paired → increase urgency (most aggressive legal maker price, `ask − 1¢`, subject to the ceiling).
  - hard **60 s**: any residual unpaired → cancel, reconcile, recompute residual, direct-exit **only that residual**.
  - A hedge that completes (residual 0) makes the timeout irrelevant.
- Earlier termination (passive hedge abandoned, then cancel → reconcile → direct exit of the reconciled residual):
  `B <= 25¢`, economic comparison fails, `B > 50¢`, stale/sequence-uncertain feed, insufficient collateral,
  market paused/closed, any explicit risk/integrity incident.
- Elapsed time is measured on the supervisor's engine clock (wall clock clamped never to go backwards) and persisted in the
  WAL, never on the ESPN game clock; a restart cannot reset it. [ENG] This is the engine clock rather than an OS monotonic
  clock because a monotonic reading cannot survive a process restart.
- [ENG] `hedge_stale_ms = 20 000`: an opponent book older than this while a hedge is live counts as stale (the 5 s quote bound
  is shorter than the 5 s polling cadence plus latency and would false-trigger).
- V1 values `15 s / 60 s / 50¢` are conservative execution parameters, not proven optima; fill progress and market state are
  recorded so challengers (30/45/90/120 s) can be compared in shadow research.

## 4. Direct exit

Unchanged and owner-resolved: residual original A YES, reduce-only IOC, 25¢ stepping down one cent at a time to 1¢, every
size taken from the current reconciled residual.

## 5. Sizing and compounding (unchanged, restated by the owner)

Entry = 6% of the **frozen** epoch equity. A new epoch becomes eligible only after 10 further **authoritative completions**
(exchange completion/settlement + reconciliation; duplicates never count twice) and commits only inside 01:00 ≤ LA time < 03:00
using reconciled equity. Equity changes, deposits, withdrawals or unrealised P&L never resize by themselves. Every admitted
trade keeps the epoch and budget it was admitted under. All counters survive restart from durable evidence.
