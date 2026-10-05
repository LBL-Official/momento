# FIRST79 LIVE V2 — strategy, execution, risk, reliability

Status label: CURRENT_BEST_TESTED (never "optimal"). Built on the V5 infrastructure
(`dcb3f080…`, source `09c52ca`). All economic policy below is owner-resolved (spec Section 97) and was
implemented as given; nothing here changes a threshold.

## 1. Policy as implemented

| Item | Value |
|---|---|
| Signal | first verified in-game midpoint >= 79 (`bid+ask >= 158`) |
| Entry | maker, 77–83 inclusive, join best bid clamped into range, strictly below ask, never >= 84 |
| Repricing | event-driven up and down; anti-thrash dwell 250 ms (entry), 50 ms (hedge); no 1 s ladder |
| Signal dead | best ask > 86, or the final execution window ends |
| NBA Q2 | 4% / 2 units (may fill in Q3, remains Q2); NBA Q3 6% / 3 units; entry ends end of Q3 |
| NCAAB | H1 second-10 4% / 2 (may fill H2-first10, remains H1); H2 first-10 6% / 3; P5 vs P5 only |
| Ownership | one global FIRST79 owner per game; a later lane never takes over |
| Stop buckets | by ACTUAL confirmed A fill price: 77–78 -> B best bid >= 34; 79–83 -> >= 32; no VWAP |
| Stop | opponent BEST BID, immediate, sticky; stops new A; cancels/reconciles A; joins B best bid, follows up event by event |
| B75 | B best bid >= 75 with A unpaired -> cancel/reconcile B -> exact unpaired A reduce-only IOC at 25, finite 24 -> 1 (`B75Catastrophe`, label LOSS_CONTAINMENT_STOP) |
| Capacity | 24 units + exact collateral (reserve recomputed, not inherited) |
| Batch | first A fill counts the trade once; 10 completions -> resize eligibility; session max 20 |
| Write priority | P0 emergency, P1 stop hedge/cancel/risk, P2 UNKNOWN recovery, P3 new entry, P4 entry improvement |

Hedge ceiling is 74 (`hedge_ceiling_cents`), hedge floor is the triggered bucket's stop (34 or 32; 34 if
both triggered). `hedge_need` = triggered A - B bought - A sold, capped by the unpaired A.

## 2. Trust separation

`MARKET_TRUST` (feed, books, sports state) and `ACCOUNT_TRUST` (balances, positions, orders) are exposed
separately in the Control Room. A market-data `Gap` no longer sets `account_clean=false`; it blocks only
the affected game's entries. This is the fix for the GSW@LAC / UTA@DEN incident class: the incident tape
test now proves both games are admitted when the false global gap is absent and blocked when the defect
is injected. The incident replay is a release gate (`deploy/nba001-release-gate.sh`), not merely `#[ignore]`.

## 3. Availability accounting

`apps/nba-001/src/v1/availability.rs`: union of unavailable causes over eligible game-seconds, restart
gaps charged, SLO verdict is `INSUFFICIENT_EVIDENCE` until enough eligible time exists. The 99.99% target
is an engineering goal, not a guarantee; no verdict of MET is emitted without evidence.

## 4. Kalshi API notes (amend / queue / resubscribe)

- Amend: price change or size increase loses queue priority; size decrease keeps it. Classification:
  SUPPORTED_NOT_ADOPTED (cancel/reconcile/replace keeps the persist-before-send and reconcile invariants
  simple; revisit with measured queue-loss data).
- WS `update_subscription` (`get_snapshot`, `add_markets`, `delete_markets`) is documented; seq is per sid.
  Per-market resubscribe is UNVERIFIED on this account and not enabled.

## 5. Research (PROXY_NOT_EXACT)

Method: 1-minute top-of-book candles, lower-bound fills (ask-low <= price). Output:
`research/first78_67_bt/first79_study/first79_study.json`, script `first79_study.py`.

Per FILLED trade, net cents:

| Variant | Net ¢ |
|---|---|
| V2 entry + owner stop (B34/B32) | -1.03 |
| V2 entry, hold to settlement | +0.18 |
| V2 entry + old B36 hedge | -1.05 |
| V2 entry + research-only 50%-of-winner schedule | -0.96 |

Optimistic fills (every signal fills): owner stop +1.33¢, hold +2.85¢, old hedge +1.50¢.
Owner stop rate 53.9%; 64.8% of stopped trades would have won if held. Fill rate lower bound 74%
(143 signals died ask > 86, 55 hit window end). By lane (owner stop net ¢): NBA Q2 -0.35, NBA Q3 -1.15,
NCAAB H1 -3.13, NCAAB H2-first10 +0.03. By entry price: 82 is best (+5.4¢), 80/81 worst (≈ -3.5¢);
small N at 77.

B75 tail: INSUFFICIENT_EVIDENCE. 1-minute candles cannot see transient B moves; the proxy shows 0 of 304
stops reaching 75, which is not evidence that the tail is absent.

**Honest classification:** under this proxy the owner stop policy is MIXED / UNSUPPORTED (negative net
EV versus holding). This is a measured proxy result, not a live result, and the thresholds were not
changed autonomously; they remain owner policy. Per project doctrine (never select negative-drift
strategies), the owner should weigh this before sustained full-size use. The first real signals / stops /
B75 events must be captured as exact evidence to replace the proxy.

## 6. Verification gates

fmt, clippy `-D warnings`, full tests twice, release-mode ignored suites (incident replay both
directions, FIRST79 pipeline chaos soak 40 slates, stream-trust soak) all pass; zero duplicate orders,
wrong ownership/sizing, overhedge, oversell, capacity/collateral violations, unmanaged positions or
double completions. Golden WAL/engine/outbox digests re-pinned to the FIRST79 baseline.
