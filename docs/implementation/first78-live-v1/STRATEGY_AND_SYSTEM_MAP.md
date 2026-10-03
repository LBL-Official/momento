# NBA Bot 001 — strategy, code map, data map, system map

Paths are under `/Users/user/Desktop/Momento`. `L:` = line in the file at release `2df7317`.
Core files: **`strategies/nba/src/live_v1.rs`** (the pure reducer = the whole strategy), `apps/nba-001/src/v1/*` (runtime around it).

## 1. The strategy in one page (FIRST78)
1. **Universe:** Kalshi `KXNBAGAME` winner markets. Each game = two complementary YES contracts (A, B), mapped to ESPN event/team ids by explicit ids only.
2. **Signal ("FIRST78"):** the first time, after the game starts, that **either** team's YES midpoint is **>= 78¢**. It is a one-time event per game. If that first touch happens outside Q3, or without trustworthy history, the game is blocked for good.
3. **Entry:** buy the touched team's YES as a **post-only maker**, first at 78¢; price moves only when the book moves above us (best bid + 1¢, never above 82¢, never at the ask). Quantity = frozen 6%-of-equity budget ÷ price.
4. **Entry stop:** cancel the unfilled remainder when the team's midpoint reaches **>= 85¢** or **Q3 ends**; a partial fill is kept as a smaller position. No re-entry in that game.
5. **Hedge:** if the **opponent's** midpoint reaches **>= 36¢** (our team is deteriorating), cancel any entry remainder and buy the opponent's YES as a post-only maker for exactly the unpaired quantity (`A_long − B_long`). Price `min(bid+1, ask−1)`, urgent `ask−1`. A pair locks a small loss instead of risking the whole stake.
6. **Hedge limits:** stop chasing if B <= 25¢ (our side recovered), if pairing is no better than selling A (fees + depth), or B > 50¢. Soft timeout 15 s (more urgent), hard timeout 60 s from the first 36¢ trigger.
7. **Direct exit:** sell only the reconciled unpaired A with **reduce-only IOC**: 25¢, then 24, 23 … 1¢, reconciling after every attempt.
8. **Portfolio rules:** 20 filled trades per session (04:00 LA), 8 concurrent, collateral reserve for entry + hedge, sizing resets every 10 completed trades (01:00–03:00 LA only), settlement only from exchange evidence.

## 2. Strategy part → exact code
| Strategy part | Code |
|---|---|
| Reducer state and inputs/actions | `Policy` `live_v1.rs` L:20 · `Trade` L:237 · `Engine` L:292 · `Input` L:303 · `Action` L:366 |
| Quote handling, first touch (`mid2 >= 156` = 78¢), history/blocker reasons | `Input::Quote` L:617, touch test L:647 |
| ESPN state, history coverage, regression checks | `Input::Sports` L:542 · `Input::Gap` L:504 |
| Entry window / Q3 end | `window` L:1469, `window_ended` L:1461 |
| Admission: session cap, 8 slots, collateral, 85¢, account fresh | `admit` L:803, `session_key` L:796, `holds_slot` L:1320, `remaining_reservation_cc` L:1332 |
| Sizing epochs (6%, 10 completions, 01:00–03:00 LA) | `strategies/nba/src/sizing_epoch.rs` (`admission_budget` L:147, `record_completion` L:157, `in_resize_window` L:181), `Input::Complete` L:706, `Input::Resize` L:746 |
| Entry order logic, cancel→reconcile→resize→replace | `manage` L:908; price rule `entry_improvement` L:1275; remainder from fills `entry_spent_cc` |
| Entry stop (85¢ / Q3 end), partial accepted | `manage` terminal block; `close_entry` L:1354 |
| Hedge trigger (`mid2 >= 72` = 36¢), quantity | `manage` L:1015; `reconciled_residual` `strategies/nba/src/exposure.rs` L:181 |
| Hedge price, urgency, 15 s / 60 s, ≤25¢, 50¢ ceiling | `manage` hedge supervision block |
| Pairing vs direct exit (fees, depth) | `pairing_vs_exit` L:1380; fees `strategies/nba/src/fees.rs` L:155 |
| Direct exit ladder 25→1, residual-only | `emergency_ioc_cents` L:1455; `plan_emergency` `exposure.rs` L:212 |
| Order state machine (UNKNOWN, late fills, dedupe) | `strategies/nba/src/orders.rs` |
| Policy values (all owner numbers) | `research/vital/bots/nba-001/strategy/execution_contract_v1.json`, `docs/implementation/first78-live-v1/PRODUCTION_POLICY_V1.md` |

## 3. System map (what runs where)
```
Kalshi REST (events/orderbook, 4 workers)     ESPN scoreboard/summary (worker thread)     Kalshi WS (orderbook_delta, shadow thread)
        │ fastpoll.rs                                │ espn.rs (clock: structured → display)          │ ws_shadow.rs → ws_book.rs
        ▼                                            ▼                                                ▼
   runtime.rs  run_supervised (single decision thread; owns engine, WAL, venue)  ◄── authz.rs (authorization file ⇒ ARMED, feed authority)
        │  Input::{Quote,Sports,MarketStatus,Depth,Account,Order,Complete,Gap,Tick}
        ▼
   pipeline.rs feed() → wal.rs apply(): reducer on cloned state → WAL row (hash chain; fsync when it carries an action) → Actions
        │ Action::Submit/Cancel → outbox.rs (projection) → send_submit()
        ▼
   venue_switch.rs (live only for trades opened while armed; durable mark in live_trades.json)
        ▼
   kalshi_boundary.rs → crates/kalshi/src/venue.rs (NbaVenue) → ProductionTradingTransport (signed HTTPS; POST create, DELETE cancel)
        ▲ order evidence back: reconcile_orders() reads orders+fills by client order id → Input::Order
   settlement.rs (settlement rows + market finalized ⇒ Input::Complete / Resize)      recon.rs (account/positions/orders reads, every 20 s, worker thread)
```
- **Host:** one AWS instance `i-0f0849d5829476c31` (us-east-1), systemd unit `momento-nba-001.service` (watchdog, restart, 190 MiB cap); secrets fetched to `/dev/shm`; chrony time.
- **Arming:** `/etc/momento/nba-001/authorization.json` bound to binary/policy/config/contract hashes (`authz.rs` L:139); kill switch file `DISARM`.
- **Observation only:** ROLLER (Python, SSM read-only) → Momento bracket dashboard (TypeScript). Neither can trade.
- **Build/deploy:** throwaway ARM64 builder → S3 bundle → `deploy/nba001-atomic-deploy.sh` via SSM.

## 4. Data map
| Data | Source | Enters at | Becomes | Stored |
|---|---|---|---|---|
| Market list, team ids | Kalshi events + `espn_mappings.json` + `nba_teams_v1.json` | `discovery.rs`, `mapping.rs` | `Mapping` (event, two tickers, ESPN ids) | `state/espn_mappings.json` |
| Books (bid/ask) | Kalshi REST event read (fast tiers ~1 s) or WS (shadow) | `quotes_inputs` / `ws_handle!` in `runtime.rs` | `Input::Quote{side,bid,ask,receive_ms}` | WAL; REST/WS tapes in `state/feedtape/` |
| Exit depth | Kalshi REST orderbook | `runtime.rs` | `Input::Depth` | WAL |
| Sports state (status, period, clock, score) | ESPN scoreboard (all dates, 3 s) + summary fallback | `espn.rs` `parse_summary` (clock `clock_ms` L:97) | `Input::Sports{status,period,clock_seconds}` | WAL; `game_transitions.jsonl` |
| Market active/closed/finalized | Kalshi event status | `quotes_inputs` | `Input::MarketStatus` | WAL |
| Account (cash, equity, positions, resting orders, fills, settlements) | Kalshi authenticated GETs | `recon.rs` → `runtime.rs` | `Input::Account`, settlement evidence | `portfolio.jsonl`, WAL |
| Order evidence | Kalshi create/cancel/orders/fills | `kalshi_boundary.rs`, `pipeline.rs reconcile_orders` | `Input::Order{Acked,Fill,Cancelled,…}` | WAL, outbox |
| Completion / PnL | settlement rows + finalized market | `settlement.rs` `evaluate` L:190 | `Input::Complete`, `Input::Resize` | WAL, `sizing_epochs.json`, evidence packages |
| Policy + epochs | contract JSON, account snapshot | `load_policy`, `restore_epochs` | `Policy`, `SizingEpochs` | `sizing_epochs.json`, `wal_genesis.json` |
| Decisions | reducer | `Action::{Submit,Cancel,Block,EntryState,HedgeDecision}` | outbox rows, venue calls, ledgers | WAL (source of truth), `outbox/`, `development.jsonl`, `execution.jsonl` |
| Health/Control Room | all of the above | `v1_control_room.json` (1 s), `status.json`, `poll_tape.json` | dashboard | state dir |
| Research comparison | REST vs WS tapes | `feedcmp.rs`, `feedtape.rs` | `reports/WS_VS_REST_FIRST78_REPORT_*.{md,csv,json}` | state dir |

## 5. Invariants the code enforces
Intent row fsynced before any send (`wal.rs`); never blind-retry an UNKNOWN or staged order (`pipeline.rs`); hedge/exit quantity always from reconciled fills, never the request; completion only from exchange evidence; any gap in in-game history ⇒ that game cannot enter; only `ARMED` trades go live, and a live trade keeps being managed even if disarmed.
