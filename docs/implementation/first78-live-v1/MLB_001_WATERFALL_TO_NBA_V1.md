# MLB 001 working waterfall → NBA Bot 001 FIRST78 Live V1

This is the **execution** waterfall that made MLB 001 work. It is not the
research backtest `W# → A# → S#` stream. Do not start W9. Do not remount
NBA into `apps/trading-engine`. Do not copy MLB 80/81/89 prices, $50
bankroll, or 12.5% allocation onto FIRST78.

```
LIVE EXECUTION = FALSE
CANDLE PATH ≠ FILL
MLB 80/81/89 ≠ FIRST78 78–82 / 36–35 / 25¢
crates/risk ≠ portfolio_v1 Orchestra
momento-live.service ≠ momento-nba-001.service
```

## MLB 001 skeleton (the working path)

Owner: Vital. Host: `momento-live.service`. Factory: `mlb_factory_v1`.

```
public + signed market events
  → strategies/mlb (80→81 YES, lock 89)
  → TradeIntent
  → crates/risk (PaperRiskEngine::decide_entry)
  → ApprovedTradeIntent | Rejected
  → apps/trading-engine submit_approved / submit_liquidation
  → Kalshi Create V2 (only if live.mode + live.enabled + ENABLE_LIVE_TRADING)
  → ack / fill / unknown
  → InMemoryPositionTracker
  → GET recon (timeout = UNKNOWN, never retry-blind)
  → Vital execution ledger (observe fills; does not submit)
  → dashboard observes
```

Architecture rule from `AGENTS.md`:

> Strategy proposes. Risk approves. Execution executes.
> Position Tracker reconciles. PNL calculates. Dashboard observes.

MLB milestones that actually shipped that path:

| # | Layer | MLB artifact |
|---|---|---|
| 1 | Domain types | money, side, client order id |
| 2 | Snapshot + config | $50 weekly snapshot, 12.5% allocation in config not strategy |
| 3 | Audit events | append-only host journal |
| 4 | TradeIntent | `MlbDirective::Build` |
| 5 | Risk | `decide_entry` mandatory; no strategy submit |
| 6 | Paper execution | paper cannot reach production Create V2 |
| 7 | Kalshi adapter | post-only entry, reduce-only IOC liquidation |
| 8 | Position / recon | tracker + UNKNOWN on timeout |
| 9 | Strategy | 80/81/89 factory |
| 10 | AWS paper | `momento-live` us-east-1 |
| 11 | Demo validation | Kalshi demo |
| 12 | Prod read-only | GET account |
| 13 | Live arm | three gates; first order a real 80→81 |

## NBA V1 mapping (same stages, different objects)

NBA stays `apps/nba-001` + `strategies/nba` + `momento-nba-001.service`.
`portfolio_v1` Orchestra is the V1 risk authority. `crates/risk` is not
the Dynamic Risk Engine and is not this bot's entry gate.

| MLB stage | NBA V1 object | Status |
|---|---|---|
| 1 Domain types | `money_v1` centicents; `OrderSpec`; `GameBook` | IMPLEMENTED |
| 2 Snapshot + config | GET-only recon → `Input::Account`; frozen 6% epoch; no $20 / $20k fallback | IMPLEMENTED in source; RECONCILED on host = no |
| 3 Audit | execution / portfolio / development ledgers; outbox persist-before-send | IMPLEMENTED |
| 4 Intent | `Action::Submit` from `live_v1::Engine` | IMPLEMENTED (shadow) |
| 5 Risk | Orchestra `Normal/Caution/NoNewEntries/ExecutionLocked`; admission blockers | IMPLEMENTED; owner limits still blank |
| 6 Paper / shadow | `PRODUCTION_ORDERS_COMPILED=false`; outbox dispatch blocked | IMPLEMENTED |
| 7 Venue adapter | isolated NBA adapter; production orders compiled out | fixture/demo only |
| 8 Recon | paginated GET; HTTP timeout = unknown | IMPLEMENTED in source; host still FIRST78_67 |
| 9 Strategy | Q3 / H2-first-10; first event-wide mid ≥78; entry 78–82 post-only; 36/35 hedge; 25¢ residual trigger | IMPLEMENTED reducer |
| Sports clock | ESPN summary, explicit event/team IDs, no name-join | adapter + supervisor poll; empty `espn_mappings.json` ⇒ nothing applied |
| Quotes | Kalshi public event YES bid/ask into `Input::Quote` | supervisor refresh; not the host binary |
| 10 AWS | `momento-nba-001.service` | DEPLOYED binary is FIRST78_67 SHADOW, not this source |
| 11 Demo | Kalshi demo adapter tests exist | not a V1 canary |
| 12 Prod observe | host GET heartbeat `balance_total_cents=5797` (2026-09-30) | not V1 RECONCILED |
| 13 Live arm | owner price protection + remaining checklist | **ARMED = no** |

## What we copy from MLB 001 (behavior, not prices)

- Strategy never submits.
- Risk (Orchestra) can refuse after a valid signal.
- Persist intent before any send.
- Timeout is UNKNOWN; reconcile; do not blind-retry.
- Paper/shadow cannot compile or reach production Create V2.
- Three explicit live gates; a calendar date is not a gate.
- One logical book per game; complement is evidence, not a name match.
- Dashboard / Systimo observes. Drevo and Positman stay `UNAVAILABLE` research.

## What we must not copy

- 80→81 YES maker and lock 89.
- $50 bankroll and 12.5% allocation.
- `momento-live.service` process or WNBA-inside-live coupling.
- `crates/risk` as this bot's DRE.
- ITI live path.
- Treating candle path or ESPN clock as a fill.

## Preseason vs regular season

FIRST78 Live V1 eligibility is the sports clock:

- NBA: `period == 3` and `clock_seconds <= 720`
- NCAAB: H2 first 10, same reducer window helper

ESPN `header.season.type` (`1` preseason, `2` regular, `3` postseason) is
**observation only**. It is written to the control room. It does not
change the window. October 3, October 10, and October 20 are not
switches. Discover open `KXNBAGAME` events; do not assume a game exists
on a date.

## Downstream loop (NBA supervisor)

```
Kalshi public open events
  → explicit espn_mappings.json join (name-join REFUSED)
  → Register
ESPN summary (explicit IDs)
  → Input::Sports
Kalshi public event quotes
  → Input::Quote
GET recon
  → Input::Account
Tick
  → live_v1 Engine
  → Action
  → outbox (blocked while production compiled out)
  → v1_control_room.json + Systimo /systimo/nba-001/v1
```

Pushing this repo does not deploy. Deploying the V1 binary still does
not arm. A genuine eligible-signal canary is the first production order
shape, and only after the unresolved checklist is closed.
