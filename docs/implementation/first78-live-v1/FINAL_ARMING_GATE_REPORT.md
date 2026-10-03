# FINAL ARMING GATE REPORT — NBA Bot 001, binary `24ec2235…`

Audit time: 2026-10-03 06:27–06:40 UTC, read-only (no authorization, config, unit or binary was changed).
Evidence: live SSM reads of host `i-0f0849d5829476c31`, repository code, and test runs (strategy crate 172/172 pass; nba-001 crate 205/205 pass incl. `production-orders`).

> **Read this first: the host is already ARMED.** `/etc/momento/nba-001/authorization.json` was written at
> `2026-10-03T06:23:10Z` with `armed: true`, bound to this exact binary (the owner's re-arm command ran about a minute
> after the 06:22 deploy). `v1_control_room.json` reports `FIRST78_LIVE_V1_ARMED`, all 23 gates passing, 0 live trades,
> 0 orders sent. This audit did not change that. If the verdict below should stop trading, the owner can run
> `nba001-authorize.sh disarm` (stops new entries, keeps managing open positions).

## 1. Exact release identity — PASS
| Item | Value | Result |
|---|---|---|
| Binary on disk | `24ec22356cf40f78155da1124f7b5565b0bef313d1e9f03682e59c8f556cb635` | PASS |
| Binary systemd is executing (`sha256sum /proc/1950443/exe`) | same hash; exe = `/usr/local/bin/momento-nba-001` (not "deleted"); process start 06:22:07 after binary mtime 06:22:05 | PASS |
| `status.json` binary_sha256 | same | PASS |
| Build git SHA embedded in binary | `2f462d030210da8458fd72d507ad03e8677ba1e4` ("WS shadow + comparison + fast REST dashboard panels…", build `nba001-20261003T061718Z`) | PASS |
| Repo HEAD | `8376ede` = release commit + one docs-only file (`git diff --stat`: 1 file, +56 lines, no code) | PASS |
| Policy hash | `2592279a65690c67de53346a0305b2bd79320cadfff2095582038524dcfde44a` (running = authorization file) | PASS |
| Execution contract sha256 | `5d94229460138354d53955edf261150ba6dd4721f6d8ce5ca23191666ce4ab46` (host file = repo `.sha256`) | PASS |
| Config hash | `2c9e259e7731d4bfc0f5420ec27dcd964fa1a7e0902ab9827bd75cfacac60807` (running = authorization file) | PASS |
| Service unit sha256 | `c517a785f374ca9ec70eb8cfe9dbd27939055cfa0f7053390b95a5b8571d3fa7` (host = repo `deploy/momento-nba-001.service`) | PASS |
Authorization file binds binary, policy, config and contract; all four equal the running values. No stale binary/config pair.

## 2. FIRST78 entry contract — 1 FAIL
| Rule | Evidence | Result |
|---|---|---|
| FIRST78 not FIRST77 | `quote.mid2() >= 156` (78¢), `strategies/nba/src/live_v1.rs` Quote handler | PASS |
| First valid event-wide midpoint touch | `first_touch` set once, on whichever side first reaches mid2>=156 in game; later touches inert | PASS |
| Maker entry starts at 78 | `price = 78` when no rung started | PASS |
| Ladder 78→79→80→81→82, max 82 | `last_entry_price + 1`, `.min(82)`; wire body test pins post-only | PASS |
| **Event/book-driven repricing, not blind fixed-time escalation** | **Not met.** Rung N+1 is staged when `now - last_entry_ms >= entry_reprice_ms` (1000 ms, an engineering default the owner never named) and price+1 < ask. It climbs one cent per second whether or not the book moved, and never steps down. It is a time ladder gated only by maker intent. | **FAIL** |
| One economic remaining-entry quantity | one entry order at a time; qty = (budget − spent on *filled* entries)/price, recomputed after every fill | PASS |
| Cancel → reconcile late/partial fills → resize → replace | cancels return early; no new order while any order is unsettled; qty from reconciled fills | PASS |
| Selected mid ≥ 85¢ cancels remainder, no re-entry | `PRICE_85`, `entry_closed` terminal (tests `selected_midpoint_85_…`, `midpoint_85_with_no_fill_is_terminal_…`) | PASS |
| Q3 end cancels remainder, no Q4 entry | `window_ended` (period>3 or period 3 at 0:00) (test `q3_ending_cancels_the_entry_and_there_is_no_q4_reentry`) | PASS |
| Partial fill at abandonment is a real smaller position, only remainder cancelled | `EntryPartialRemainderCanceled` (85¢ test with partial) | PASS |

## 3. Portfolio limits (separate controls) — PASS
Tests in `strategies/nba/tests/oct3_policy.rs` (21/21 pass).
- Session: `max_filled_trades_per_session = 20` (`the_session_cap_counts_filled_trades_not_attempts_and_defaults_to_twenty`); boundary 04:00 America/Los_Angeles, DST-aware (`session_boundary_is_04_00_los_angeles_and_dst_aware`); zero-fill cancels do not count (`a_zero_fill_attempt_that_is_released_does_not_use_the_session_cap`); a trade counts once at first fill. PASS
- Concurrent: 8 open/reserved (`eight_open_positions_is_the_hard_limit_and_only_settlement_frees_a_slot`); fewer than 8 positions is not proof of capacity (`fewer_than_eight_positions_is_not_proof_of_hedge_capacity`); entry+hedge reserve at admission (`working_entries_reserve_capital_before_they_fill`, 6% + 6%); zero-fill reconciled cancel releases (`midpoint_85_with_no_fill_…`); a filled trade keeps its slot until authoritative completion. PASS

## 4. Epoch / compounding — PASS
`strategies/nba/tests/sizing_epoch.rs` and `live_v1.rs`: 6% of frozen epoch equity (epoch 1: starting equity 5,797¢, trade budget 347¢); no per-trade compounding (`deposits do not bypass frozen epoch`, live_v1.rs:165); resize only after 10 further authoritative completions (`tenth_and_extended_epoch_keep_old_size_until_window`); duplicates cannot count twice (`fewer_than_ten_and_duplicate_completions_cannot_resize`, `restart_roundtrip_preserves_pending_and_duplicate_memory`); window `01:00 <= LA < 03:00` incl. both DST transitions (`boundaries_and_both_dst_transitions_use_local_time`); a deposit alone does not promote (`a_deposit_before_the_threshold_does_not_promote_early`, `settlement.rs`); trades keep the epoch they were admitted under.

## 5. Hedge trigger and quantity — PASS
Opponent mid2 >= 72 (36¢) starts the hedge and closes the entry (cancel → reconcile first); `hedge_qty` = reconciled `unhedged_original` = max(0, A−B) (`hedge_quantity_is_always_the_reconciled_residual_never_the_requested_size`); a fully paired position needs no hedge (`a_fully_paired_position_is_untouched_by_the_timeout`).

## 6. B maker pricing — PASS
normal `min(bid+1, ask−1)`, urgent `ask−1`, never at/above the ask, post-only; every reprice is cancel → reconcile → recompute residual → replace (`soft_timeout_at_15_seconds_…`, wire test).

## 7. Hedge operating region — PASS
No abandonment on B rising (no such trigger in `manage`); lower boundary B mid2 <= 50 (25¢) → direct exit (`b_at_or_below_25_cents_stops_the_chase_…`); dynamic pairing-vs-exit comparison with fees and the depth ladder, both alternatives recorded (`economic_ceiling_uses_the_depth_ladder_…`, `thin_depth_values_the_unsellable_remainder_at_zero_so_pairing_wins`); hard ceiling 50¢ (`hard_ceiling_50_cents_abandons_the_chase_…`); skewed A/B books never decide economics.

## 8. Hedge timeout — 1 FAIL
| Rule | Result |
|---|---|
| Soft 15 s from the first 36¢ trigger: more urgent, not abandoned | PASS (`soft_timeout_at_15_seconds_…`) |
| Hard 60 s from the original trigger; partial fills/reprices never reset it | PASS (`hard_timeout_is_one_clock_from_the_trigger_…`) |
| At 60 s cancel/reconcile B, direct-exit only residual A | PASS (same test: IOC qty = residual, 25¢, reduce-only) |
| Restart does not restart the timer | PASS — the trigger time is part of the persisted engine state; new test `a_restart_in_the_middle_of_the_hedge_window_does_not_restart_the_timeout` serialises the engine mid-window, restores it, and the 60 s deadline still counts from the original trigger |
| **Timeout uses a monotonic clock** | **Not met.** The engine clock is the wall clock clamped never to go backwards (`crate::engine::now_ms()` + `last_at.max`), recorded in PRODUCTION_POLICY_V1 as an engineering choice because an OS monotonic reading cannot survive a restart. It is not immune to a wall-clock *step*. Mitigation observed: chrony is slewing, offset 0.0000007 s. | **FAIL** (as worded) |

## 9. Direct exit — PASS
Only reconciled residual A (`exit_qty <= residual`; `property_conservation_and_exit_never_exceed_residual`, `cross_race_fills_before_cancel_ack_sizes_ioc_from_current_residual`, stale staged exit withdrawn); reduce-only IOC ladder 25→24→…→1 (`owner_named_emergency_ladder_starts_at_25_and_stops_at_1`, `ladder_never_submits_below_one_cent`); reconcile between attempts (`ladder_sizes_each_ioc_from_current_residual_and_steps_one_cent`); stops when flat (`ladder_stops_when_flat`); timeout/UNKNOWN is never "not filled" without a read (`ladder_timeout_halts_until_snapshot_then_sizes_from_it`, `timeout_is_unknown_not_rejected_then_found`). Note: there is no separate "normal" exit path ahead of the ladder; the first IOC at a 25¢ limit already takes the best executable bids at or above 25¢, which is how "best executable price first" is achieved under the owner's resolved ladder.

## 10. Feed authority — PASS
- `FAST_REST = ACTIVE` (entry-window tier engages when a game enters Q2 ≤5:00 / Q3; idle now, 24 games OTHER), `WS_SHADOW = ACTIVE` (48/48 books synced, 2,960 messages, 0 gaps, 0 reconnects, 0 malformed, 0 dropped), `REST_VS_WS_COMPARISON = ACTIVE` (tape rows 1,476 written, 0 dropped; 0 FIRST78 events yet).
- Production FIRST78 decisions use REST only. `ws_book.rs`, `ws_shadow.rs`, `feedcmp.rs`, `feedtape.rs` import no engine, pipeline, outbox or venue code; they cannot create orders, slots, holdings or P&L. Control Room says `feed_authority: REST (approved)`, `promotion: NOT_ELIGIBLE_SHADOW_ONLY`.
- Fast-tier cadence on AWS (150 s load test, 4 forced games): per-game interval p50 1,001 ms / p95 1,188 ms / max 1,552 ms, 0 of 144 cycles late, 0 HTTP 429. A real Q3 game has not occurred yet. Idle cadence right now: p50 10.2 s, p95 15.2 s, max 15.2 s (under the 30 s history-gap bound).
- Recent 429s: none (`http_429: 0`; 0 matching journal lines in the last 20 min).

## 11. Persistence / recovery — PASS with one conservative behaviour
| Item | Evidence | Result |
|---|---|---|
| WAL active | seq 79,844, healthy, tail 19,821 rows | PASS |
| Snapshots active | recovered from snapshot seq 60,023 at start; compaction at 16 MiB/30,000 rows; archives kept | PASS |
| Restart replay tested | `restart_replays_and_corruption_fails_closed`, `compacted_log_replays_to_exactly_the_uncompacted_state`, `every_crash_point_in_snapshot_and_rotation_recovers_the_same_state` | PASS |
| SIGKILL recovery tested **on the deployed binary** | scratch instance of `24ec2235…` on the host: 263 rows written, `kill -9`, a torn final row appended, restart → repaired 19 bytes, healthy, seq continued 263→579 | PASS |
| Duplicate writer refused | second instance on the same state dir → `ALREADY_RUNNING`, exit 78 (unit also has `RestartPreventExitStatus=78`) | PASS |
| Order/fill dedupe persists across restart | `duplicate_delivery_after_restart_changes_nothing`, `crash_after_partial_fill_recovers_every_fill_…` | PASS |
| FIRST78 history across restart | Pre-game restarts re-establish history at the next observed pre-game state (post-kill run showed `COMPLETE`). A restart *during a game* marks that game's history uncertain and blocks it (`a_restart_makes_replayed_history_uncertain_but_a_first_start_does_not`). The REST path has no authoritative continuity source for the downtime, so this is the intended conservative behaviour, not a defect. | PASS (conservative) |

## 12. Account immediately before authorization — PASS
Fresh authenticated reconciliation (GET only, age 5.5 s at read, repeated every 20 s): `ok=true`, `non_get_sent=false`.
| Field | Value |
|---|---|
| Cash | 579,782 centicents = **$57.9782** |
| Position value | $0.00 |
| Equity | $57.9782 |
| Available collateral | $57.9782 (reserved $0.00) |
| Open positions | **0** |
| Open orders | **0** (outbox 0) |
| UNKNOWN orders | **0** |
| Current epoch / frozen trade budget | epoch 1 / 347¢ ($3.47), starting equity 5,797¢ |
| Completions toward next 10 | 0 / 10 |
| Fills read / settlements read | 235 / 0 (no settlement row has ever been ingested) |
Required `positions=0, orders=0, UNKNOWN=0`: met, no exception.

## 13. Clock and host — PASS
- **`chronyd` problem resolved: YES.** `chronyd` active, "System clock synchronized: yes", NTP service active, leap status Normal, system time 0.0000007 s fast, last offset −0.00000046 s, 3 sources reachable (377), reference 169.254.169.123 (AWS time sync), stratum 4.
- systemd watchdog: `WatchdogUSec=5min`, `NotifyAccess=main`; `Restart=always`, `RestartUSec=10s`, `StartLimitIntervalUSec=0`, `NRestarts=0`.
- Disk: 4.8 GB free of 8 GB (41% used); state dir 90 MB; tape directory bounded (120 MB/day/file, 450 MB total).
- Memory under the new limit: `MemoryMax` 190 MiB, `MemoryHigh` 150 MiB, current 65 MB (RSS 44.7 MB); host 181 MB available.
- CPU quota 40%; process CPU 4.1 s in 18 min.
- Continuously polling: heartbeat age < 90 s, 62 cycles, 0 missed, `momento-live` inactive (sole writer for this credential), `momento-demo@atp-001` is a demo unit.

## 14. Final output
```
BIND_TO_BINARY                      = PASS
OWNER_POLICY                        = PASS   (all owner-resolved values match; see FAIL items below, which are engineering defaults)
ACCOUNT_RECONCILIATION              = PASS
ENTRY_PATH                          = FAIL   (entry repricing is a 1 s timer ladder, not book-driven)
HEDGE_PATH                          = FAIL   (hedge timers use the clamped wall clock, not an OS monotonic clock)
DIRECT_EXIT_PATH                    = PASS
PERSISTENCE_RECOVERY                = PASS
FEEDS                               = PASS
HOST_HEALTH                         = PASS
PRODUCTION_CANARY_ARMING_ELIGIBLE   = NO
```
### Exact remaining blockers (each needs an owner decision or a code change; none was changed in this audit)
1. **Entry repricing is time-driven.** To satisfy the checklist: stage rung N+1 only when the book moved (best bid/ask changed so the resting order is no longer competitive), not when 1 s elapsed; keep the one-order cancel → reconcile → resize → replace sequence. Until then the entry climbs 78→82 in about 4 s on a static book.
2. **Hedge/timeout clock.** To satisfy the checklist: drive engine time from an anchored monotonic source (wall time captured once at start plus `Instant` elapsed, re-anchored on restart and clamped against the last persisted time) so a wall-clock step cannot shorten or lengthen the 15 s / 60 s deadlines. Today the practical risk is small because chrony is slewing at microsecond offsets.

Owner option: accept both as documented, conservative-in-practice deviations for the $3.47 canary (the ladder pays at most 82¢ and still obeys the 85¢ and Q3 stops; the clock is within 1 µs of NTP), in which case every other gate is PASS and the existing arming can stand. Without that acceptance, the answer is NO, and `nba001-authorize.sh disarm` is the safe action.

---
## Addendum 2026-10-03 07:30Z — both blockers fixed in `beae5282…3269`; host is now disarmed
This report audited `24ec2235…`, which was armed at 06:23Z. Release `8690635` (binary `beae5282f53ae0d9329b92b7f269b0e0123b775daf61305bae9925dffe6e3269`) is deployed and:
1. **Entry repricing is book-driven.** Rung N+1 only when the selected best bid is above our resting price and a better maker price exists (bid+1¢, ≤82¢, <ask); nothing is replaced on a static book (`the_entry_price_does_not_climb_on_a_static_book`), the cancel → reconcile → replace sequence is tested (`a_book_move_above_our_order_reprices_…`), the 82¢ cap and ask guard are tested. Contract `entry_reprice_ms` is now a 250 ms minimum spacing (anti-thrash), contract sha `59e08102…`.
2. **Engine clock is wall-anchored OS-monotonic** (`engine::now_ms`, test `the_engine_clock_is_monotonic_…`); Control Room shows `engine_clock.skew_vs_wall_ms` (0 at deploy). The hedge soft/hard deadlines therefore run on a monotonic source; persisted trigger times still survive restart (test `a_restart_in_the_middle_of_the_hedge_window_…`).
Everything else in sections 1–13 was re-checked only where the change touches it: identity (new hashes above), persistence (fault tests pass, including the new staged-order lookup-first test), host health (service active, 0 restarts, chrony synchronized, MemoryMax 190 MiB).
**State now:** `FIRST78_LIVE_V1_PRODUCTION_CAPABLE_SHADOW`, armed false, executing false; failing gates `BOUND_TO_BINARY`, `BOUND_TO_POLICY`, `BOUND_TO_CONTRACT` (the previous authorization does not bind this build). No authorization was written by the agent.
A fresh audit of the new binary is a re-run of this report's host reads; the two previously failing lines are now PASS by construction and test, so `PRODUCTION_CANARY_ARMING_ELIGIBLE` is **YES once the owner writes a new authorization** and the gates in the Control Room all pass.
