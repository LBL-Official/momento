# FIRST78 fleet V2 — four lanes, one global first touch, integer capacity

Status: implemented and tested locally (2026-10-04). **Not deployed.** The armed canary binary on the host was not touched. Any deployment must
happen flat, leave the new binary DISARMED, and be followed by an explicit owner authorization (see §10).

## 1. The four lanes
One strategy family (`strategies/nba/src/live_v1.rs`). A lane is only a sports window, an entry budget and a capacity weight; entry, hedge, recovery, exit
ladder, fees, persistence, governor and settlement are shared code and unchanged.

| strategy_id | sport | FIRST78 window (clock = seconds remaining) | entry budget | capacity units |
|---|---|---|---|---|
| `NBA_FIRST78_Q3_6` (existing) | NBA | Q3: period 3, clock ≤ 720 | 600 bps = 6% | 3 |
| `NBA_FIRST78_Q2_4` (new) | NBA | Q2: period 2, 0 < clock ≤ 720 | 400 bps = 4% | 2 |
| `NCAAB_FIRST78_H2_FIRST10_6` (existing) | NCAAB, P5 vs P5 | H2 first ten: period 2, 600 ≤ clock ≤ 1200 | 600 bps | 3 |
| `NCAAB_FIRST78_H1_SECOND10_4` (new) | NCAAB, P5 vs P5 | H1 second ten: period 1, 0 < clock ≤ 600 | 400 bps | 2 |

The lane table lives in the authoritative contract (`execution_contract_v1.json` → `v1_runtime_policy.lanes`) and in `Policy.lanes` (`LaneTable`, validated:
every lane exactly once, units ≥ 1, units ≤ portfolio). The sport and window of a lane are fixed by its identity in code, so the contract cannot point a lane at
the wrong clock. `max_concurrent_positions` no longer exists: it is replaced by `portfolio_capacity_units`.

**NCAAB is dormant in production.** The deployed config discovers `series = "KXNBAGAME"` only, and NCAAB additionally needs current-season P5 membership evidence
(`strategies/nba/src/p5.rs`). Both NCAAB lanes are fully implemented and tested but cannot fire until a separate, deliberate config change adds the NCAAB
series and the P5 manifest. This task did not broaden the universe.

## 2. Global first-touch ownership (one trade per game)
There is exactly one FIRST78 event per game (`Game.first_touch`, set once). The sports state at that touch classifies it (`LaneTable::classify`):
a lane, or `OUTSIDE_WINDOW`. Either way the game is consumed forever.

| first touch | result |
|---|---|
| NBA Q1 / halftime (Q2 0:00) / Q4 | consumed, no trade, no later lane |
| NBA Q2 (clock > 0) | `NBA_FIRST78_Q2_4` may trade; Q3 can never trade the game |
| NBA Q3 with no earlier touch | `NBA_FIRST78_Q3_6` |
| NCAAB H1 opening ten (clock > 600) / H1 0:00 / halftime / late H2 (clock < 600) | consumed, no trade |
| NCAAB H1 second ten | `NCAAB_FIRST78_H1_SECOND10_4`; H2 can never trade the game |
| NCAAB H2 first ten with no earlier touch | `NCAAB_FIRST78_H2_FIRST10_6` |

`Game.trade` is a single `Option<Trade>`, so `economic_first78_positions_per_game ≤ 1` holds structurally; the trade's `lane` is written at admission and never
changes. Zero fill and partial fill do not reopen the game. The state is plain engine state, so restart/replay/duplicate events reproduce it exactly
(tests: `nba_8`, `ncaab_10`, `lane_identity_capacity_and_first_touch_ownership_survive_a_wal_restart`, adversarial `ONE_PER_GAME`).

## 3. Integer capacity (no `0.67`)
`STANDARD_6_PERCENT_CAPACITY_UNITS = 3`, `EARLY_4_PERCENT_CAPACITY_UNITS = 2`, `PORTFOLIO_CAPACITY_UNITS = 24` (8 × 3: the old eight-position limit is preserved).
Admission requires `Σ units(open or reserved trades) + units(new) ≤ 24`; otherwise `CONCURRENT_HEDGE_CAPACITY_LIMIT`. Accepted: 8×3, 12×2, 4×3+6×2, 6×3+3×2.
Rejected: 7×3+2×2 = 25, 5×3+5×2 = 25 (tests `capacity_accepts_*`, `capacity_rejects_25_*`). All four lanes share the one pool.

Lifecycle (`holds_slot`, unchanged semantics): units are taken at admission; released only when the entry is closed with **zero** fills and every order is reconciled
terminal, or at authoritative completion. ACK, a canceled-by-intent, UNKNOWN, ESPN final or "expected to settle" never release; any fill keeps them; a late fill after a cancel
reacquires them (tests `capacity_lifecycle_*`, `a_late_fill_after_a_cancellation_*`, `settlement_completion_releases_*`).

**Counts are not weighted.** The 20-trade session cap, the 10-completion resize gate, the N = 1/5/10/20/50/100 checkpoints, win/loss and settlement counts all count
one actual trade as 1 (`the_session_cap_counts_trades_not_capacity_units`, `...completions: 1`).

## 4. Exact hedge collateral (independent of the 24 units)
Capacity is a coarse limit only. Every admission must also pass collateral:
1. **Conservative frozen reserve** (existing mechanism): `entry budget + hedge reserve`, the hedge reserve scaled by the lane (`hedge_reserve_bps × lane_bps / 600`, so 600 → 6%, 400 → 4%), against
   `cash − Σ remaining reservations`. Before any fill the reservation is this frozen amount; after authoritative A fills it is recomputed from the actual residual.
2. **Exact proof** (new, independent): `Σ exact_required(trade) + exact_required(new) ≤ authoritative cash`, where
   `exact_required = unspent entry + residual × 50¢ (the hard B ceiling) + maker fees` and
   `residual = max(0, A_long + potential A buys − B_long)`; paired trades need 0. For the new trade the worst fill is `floor(budget / 78¢)` contracts. Integer centicents and the existing fee model throughout.

As B fills, residual falls and the excess is released; a late A fill raises it before the next admission is considered. Failure is `INSUFFICIENT_HEDGE_COLLATERAL` /
`INSUFFICIENT_EXACT_HEDGE_COLLATERAL` = NO_NEW_ENTRY_CAPACITY for the *new* entry; existing exposure is never force-liquidated and management never stops
(`a_balance_reduction_stops_new_admissions_but_never_manages_existing_exposure_away`). The exact check is shown to bind on its own when the frozen reserve is weak
(`the_exact_hedge_reserve_binds_on_its_own...`). With the account unreconciled the fleet view reports `UNKNOWN`, not `YES`.

## 5. Sizing
Same frozen-epoch architecture. `SizingEpochs::admission_budget_bps(bps)` evaluates the existing integer formula (`starting_equity × bps / 10000`, floored, never rounded up)
at 600 for the late lanes (identical to `admission_budget()`) and 400 for the early lanes. A deposit cannot resize an epoch; the 10-completion / 01:00–03:00 LA rules are untouched.
With the live canary epoch ($57.97): 6% = $3.47, 4% = $2.31.

## 6. Identity end to end
`Trade.lane` (WAL/engine state) → `Action::Admitted` (strategy_id, bps, units, budget, epoch, first-touch period/clock) → `V1_ACTION` ledger rows (`strategy_id` added from engine state for every
action of the game) → `FeeCompare.strategy_id` (fee audit) → evidence packages (`strategy` block) → scaling checkpoints (`by_strategy`, per-trade `strategy_id`, `fleet`) → Control Room.
The client order id format is unchanged (it is parsed by the venue boundary); identity is never inferred from timestamps. Realized P&L feeds the one portfolio loss breaker (global), unchanged.

## 7. Control Room
`v1_control_room.json → fleet`: `portfolio_capacity_units`, `capacity_units_used / _reserved / _available`, `exact_required_hedge_reserve_cc`, `conservative_reserved_cc`,
`exact_available_collateral_cc` (null = UNKNOWN), `hedge_capacity_safe` (true/false/null), `lanes[]` (strategy_id, bps, units, candidate_games, consumed_games, open_positions, reserved_positions,
completions, realized_pnl_centicents, sizing_epoch), `games[]` (first78_consumed, timestamp, period, clock, classification ∈ OUTSIDE_WINDOW | NBA_Q2_4 | NBA_Q3_6 | NCAAB_H1_SECOND10_4 | NCAAB_H2_FIRST10_6 | NOT_TOUCHED).

## 8. Unchanged (frozen)
78¢ threshold, maker ladder 78→82, 82¢ max entry, never cross the ask, book-driven reprice, 85¢ abandon, 36¢ hedge trigger, hedge quantity `max(0, A−B)`, 25¢ recovery boundary,
pairing-vs-exit comparator, 50¢ ceiling, 15 s / 60 s timers, 25→1 IOC ladder (finite), fee coefficients, loss limits (still unset/inert), session limit, resize cadence, REST authority / WS shadow,
write governor P0–P4 (all lanes use the same one; `a_mixed_lane_burst_cannot_starve_hedge_traffic...`).
Only observable change to the late lanes: after authoritative fills the hedge reservation is the exact residual-based figure instead of the frozen 6% (it can only be smaller once fills exist), and
admission additionally has to pass the exact proof. Reason codes and the `Q3_END` entry-end code of the NBA Q3 lane are byte-identical; early lanes end entries with `WINDOW_END` / `EntryExpiredWindowEnd`.

## 9. Research ↔ live equivalence (code-traced, not inferred from prose)
Research code: `ROLLER/roller/choosin_texas/first78/eligibility.py` (`find_entry`, `window_bucket`), `research/first78_67_bt/backtest.py` (`scan_contract`, window test `period in (2, 3) and rem > 0`),
`research/first78_67_bt/backtest_ncaab.py` (H1_2: `period == 1 and 0 < rem <= 600`; H2_1: `period == 2 and 600 <= rem <= 1200`).

| property | result |
|---|---|
| 1. global first-ever 78 touch | **MATCH.** `find_entry`/`scan_contract` take the contract's first up-cross over the whole game with no window argument; the window is applied afterwards. Live: one `first_touch` per game. |
| 2. earlier outside-window touch excludes later admission | **MATCH.** Research records `OUT_OF_WINDOW_P*` for that first cross and never looks at a later one (227 NBA Q1 and 329 Q4 first-crosses are excluded this way); live consumes the game. |
| 3. period/clock boundaries | **MATCH for the lanes as implemented**, using the code that generated the cohorts: NBA Q2 = period 2, rem > 0; NCAAB H1_2 = period 1, 0 < rem ≤ 600; H2_1 = period 2, 600 ≤ rem ≤ 1200 (also the owner contract). **Research-internal inconsistency found:** the canonical ROLLER `ncaab_bucket` (and `strategy.json`) put rem == 600 of H2 in H2_2 and rem == 0 of H1 in H1_2, unlike `backtest_ncaab.py`. 2 of the 231 NCAAB cohort trades sit exactly on rem = 600. Live follows `backtest_ncaab.py` + the contract. |
| 4. selected-team identity | **MATCH.** One candidate per game: research the earliest eligible contract (ts, then ticker); live the side whose quote made the first touch. |
| 5. event eligibility | **KNOWN DIFFERENCE (owner-resolved earlier):** research excludes PRESEASON and requires matched play-by-play; live includes preseason ("PRESEASON and REGULAR use the same window") and uses ESPN state. |
| 6. NCAAB P5 vs P5 | **MATCH.** The NCAAB research warehouse is already the frozen P5-vs-P5 universe: 231/231 cohort trades are P5-vs-P5 (`P5_CODES`, 70 codes). Live additionally blocks on unverified membership. |

**Not a structural property, but a measured difference that exists in the already-live Q3 lane and now also applies to Q2:** research triggers on a 1-minute **bid close** up-cross with spread ≤ 10¢ and volume
quality filters; live triggers on the first in-game **midpoint** ≥ 78¢ from any poll. Minute-candle approximation over 1,309 NBA games: NBA Q2 research 232 trades vs 251 live-like, 223 in both (96% of research);
NBA Q3 research 246 vs 232 live-like, 213 in both (87%). 9 research Q2 trades and 33 research Q3 trades would be skipped by an earlier midpoint touch; 27 / 19 live-like entries have no research counterpart.
This is a definitional difference, not a window or ownership difference; it is reported here for the owner and was not changed.

Historical sanity (identity verification only, no tuning). Re-running the frozen logic reproduces the stored cohorts exactly:
- NBA (regular season + playoffs, 2025-10-22 → 2026-06-13): 478 trades = **Q2 232** (132 research + 100 OOS) + Q3 246 (153 + 93). Skips: Q1 227, Q4 329, `UNPROVEN_FIRST` 205.
- NCAAB P5-vs-P5 (2025-11-07 → 2026-04-04): 231 trades = **H1 second-ten 121** (60 + 61 OOS) + H2 first-ten 110 (40 + 70 OOS); 2 trades at rem = 600.
- Existing documented 478 / 232 / 246 counts match; no discrepancy to explain.

## 10. Deployment plan (when flat) — nothing has been deployed
The policy hash and the execution-contract hash change by design (lane table, `max_concurrent_positions` removed). Consequences, as with every previous policy change:
the WAL rows carry the old policy hash, so recovery would fail closed; the established procedure quarantines the WAL (stop service, move `replay.jsonl wal_genesis.json snapshot*.json outbox wal-archive`
into `quarantine-*`, deploy). That is acceptable only with **no live exposure, no UNKNOWN order, no unresolved intent**, and **no game in progress** (in-game history cannot be rebuilt). The deploy guard
(`DEPLOY_ABORT_LIVE_EXPOSURE`) stays mandatory. The new binary comes up DISARMED; the old authorization is not copied; the owner authorizes the new binary explicitly.

## 11. Release candidate (built, NOT deployed)
Built on the throwaway ARM64 builder from the committed tree (`NBA001_PRODUCTION=1`, build id `nba001-20261004T063538Z` (source commit `6c283bd`), bundle `s3://momento-paper-artifacts-895492487332/m10/nba-001/build/20261004T063538Z/`):

| | value |
|---|---|
| binary sha256 | `7d73b1e323bb1c0ca06a6bf714a11ff1e61f452403360501a361e7445173f889` |
| policy hash | `63353115465e55a781c8c370a9084de46fcbce1ecd5c553dbc3da9198a9c7e29` (computed by running the release binary on the new contract) |
| execution-contract sha256 | `5f49aca586ab0cf202a3d5352a0cfacd6dfa320e3d4ab3d55f18f3d1212e4eec` (`execution_contract_v1.json`) |
| config hash | unchanged template ⇒ expected `2c9e259e7731d4bfc0f5420ec27dcd964fa1a7e0902ab9827bd75cfacac60807` on the host (computed from the installed toml at deploy) |
| running production binary | untouched: `f3010e4a6997e1a3…`, armed, 0 restarts since 2026-10-03 20:03Z |

Deploy only when: flat (deploy guard `FLAT`/`DEPLOY_GUARD_OK`), no order/UNKNOWN/intent, **no game in progress**, current canary evidence preserved. Because the policy hash changes, quarantine the WAL first
(`systemctl stop`; move `replay.jsonl wal_genesis.json snapshot.json snapshot.prev.json outbox wal-archive` to `quarantine-fleet-<ts>/`), then `nba001-atomic-deploy.sh <bundle>/ 7d73b1e3…f889 first78_live_v1`.
The new binary starts DISARMED; the old authorization is not copied. After the owner has verified the gates in the Control Room:
`/tmp/ssm.sh "/usr/local/libexec/nba001-authorize.sh write true <expiry> owner-chat-approval"`.

## 12. Stale-pre / pregame fix (release candidate only)
FIRST78 is the first verified IN-GAME touch. Implemented in `strategies/nba/src/live_v1.rs` (`Input::Quote`, `Input::Sports`, `Game.unverified_touch_ms`):

| situation | behaviour |
|---|---|
| A. fresh ESPN `pre` + midpoint >= 78 | ignored: no touch recorded, game not consumed, eligible once it starts |
| B. stale (or missing) state whose last word was `pre` + midpoint >= 78 | NOT in-game and NOT a touch; the quote is only recorded as `unverified_touch_ms`; nothing can be admitted without a fresh state (`UNVERIFIED_SPORTS_STATE_HIGH_QUOTE`) |
| C. a fresh `pre` later | proves the earlier quote was pregame (status only moves forward): flag cleared, clean pregame tracking restored |
| D. fresh in-game state, no high quote and no quote gap across the tip | `history_complete` stays true: normal in-game observation |
| E. a high quote during the unverifiable interval and the game is then proven in progress (or a quote gap / restart spans the tip) | `FIRST78_HISTORY_UNCERTAIN`: fail closed, no invented touch, never retroactively tradable |
| stale state whose last word was in-game | unchanged: a real in-game touch we cannot classify is consumed and refused (`SPORTS_STATE_STALE`) |

Regression tests (`strategies/nba/tests/first78_pregame.rs`, 15): fresh pre + 78; stale pre + 78; stale pre + repeated 78/80 books; stale pre → fresh pre; stale pre → fresh Q1 with no gap; stale pre → interval spanning the tip; quote gap across the tip;
restart while definitely pre; restart close to tip; pregame 78 then first true Q1 78; pregame >= 78 then first Q2 crossing (Q2 lane trades); exact BKN @ CHA (76/80 at 9.996 s stale ESPN state); no pregame/unverified quote can create `PRIOR_FIRST78_OUTSIDE_WINDOW` or consume the token
(36 fresh/stale x book combinations); stale in-game state still fails closed; global first in-game touch / one trade per game. 4 mutants of the new logic killed. The adversarial suite additionally asserts no pregame state ever holds a first touch.

## 13. Midpoint vs bid-close (PROXY_NOT_EXACT)
Full table: `research/first78_67_bt/midpoint_study/REPORT.md` (script `midpoint_vs_bidclose.py`). The warehouse has 1-minute top-of-book bars, **not** tick/book data, so the live midpoint trigger cannot be reproduced exactly; the live-like cohort is bracketed (LOWER_DEFINITE / CLOSE / UPPER_POSSIBLE).
Fee-adjusted EV (¢/contract, candle-path proxy; hedge trigger = opponent close mid >= 36c): research NBA combined +2.28 [0.45, 4.14] (N 478); live-like LOWER/CLOSE +2.09/+2.05 [0.25, 3.94] (N 483/484, 91% game overlap); UPPER_POSSIBLE +0.10 [−1.75, 1.95] (N 475, 84% overlap).
Q2: +1.64 [−0.99, 4.25] vs +1.07..1.14 [−1.3, 3.8] (96% overlap); Q3: +2.88 [0.21, 5.48] vs +3.11 [0.25, 5.71] (87% overlap). NCAAB combined +1.87 [−0.93, 4.56] vs +2.01 [−0.77, 4.64] (93% overlap); H1_2 +0.81 vs +0.84; H2_1 +3.03 vs +3.39.
Reading: the midpoint trigger reproduces the research cohort and its EV closely when the touch is observed at minute resolution, but only NBA Q3 and NBA combined have a fee-adjusted EV whose interval excludes zero; Q2 and every NCAAB window are not distinguishable from zero even in the frozen research.
The UPPER bound shows that if the real-time midpoint catches many intra-minute spikes the cohort shrinks and EV falls to about zero. Touch spreads are tight (median 1c, 0% > 10c NBA), so wide-book false midpoints are not a historical issue.
