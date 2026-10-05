# Stream-trust architecture audit (V5) — 2026-10-05

Invariant: **a local data-quality problem has a local consequence.** One bad market must not disable another; a diagnostic mismatch is
never a connection failure; a new trade with uncertain history fails closed; an existing position keeps being managed.

## 1. Incident
Root cause: a diagnostic (WS vs a REST read sampled at another instant, 1c, two in a row) was wired to economic policy (reconnect the shared
socket). With WS authority a reconnect is a fleet-wide observation gap, so every in-game game became `FIRST78_HISTORY_UNCERTAIN`. 772 logged
disagreements in 16 h (median 3c) produced 84 reconnects; GSW@LAC and UTA@DEN could not take their genuine Q3 touches.

## 2. Failure classes (explicit scope, transition, recovery, consequences)
| class | detection | scope | state transition | recovery | new entry | existing position |
|---|---|---|---|---|---|---|
| A WS_TRANSPORT_FAILURE | disconnect, subscribe error/ack timeout, connect failure | connection (all markets) | stream `Reconnecting→Resyncing→Synced`; authority leaves WS; reducer `Gap` | reconnect + fresh snapshots | blocked; in-game games stay `HISTORY_UNCERTAIN`, pregame re-establishes | REST management immediately; books kept |
| B WS_SEQUENCE_GAP | per-subscription seq (gap, reorder) | the subscription (every market on it) | as A | rebuild from snapshots | as A | as A |
| B' WS_PROTOCOL_FAULT | frame/protocol fault naming no market | connection | as A | reconnect | as A | as A |
| C WS_LOCAL_BOOK_CORRUPTION | invalid delta, delta without snapshot, snapshot ≠ synced book | **one market** | book `Uncertain` (quarantined: further deltas ignored, reported once); game REST-fed; `GameHistoryUncertain` if in game, no touch consumed, no position | next snapshot restores the book for management; entry never heals | that game blocked only if a touch could have been hidden | managed from REST |
| D WS_REST_CONVERGENCE_MISMATCH | quiet-window, in-game, >6c, 5 consecutive | **one game** | `Healthy→Suspect→WsDegraded` | 10 consecutive quiet matches resume stream for MANAGEMENT only | game blocked (no position); entry never heals | managed from fast REST |
| E REST_STALENESS | read error / slower than 2 s | one game | comparison skipped (`SkippedRestInvalid`); quotes age out by `quote_max_age` | next good read | no entry on stale quotes | management uses last books until `hedge_stale_ms` |
| F MOVING_MARKET_COMPARISON | top-of-book generation changed during the REST read, or connection/trust changed | one sample | `SkippedMovingMarket`/`SkippedWsUntrusted`, visible in telemetry | n/a | none | none |
| G SPORTS_STATE_UNCERTAINTY | ESPN stale/regressed per game | one game | `SPORTS_STATE_STALE`/`SPORTS_STATE_REGRESSION`; stale `pre` is unverifiable (never a touch) | next fresh state | that game's entry paused/blocked | entry order paused; hedge/exit continue |
| H ACCOUNT_STATE_UNCERTAINTY | reconciliation stale/unclean | fleet (account is global) | `account_ok=false` | next reconciliation | entries paused fleet-wide | management continues (hedge cost uses last cash) |

## 3. Tolerance from evidence (quiet windows only; `testdata/convergence_2026-10-04.csv`; the tape logged only >1c disagreements)
| stratum | n | bid p50/p75/p90/p95/p99/max | ask p50/…/max | mid p50/…/max |
|---|---|---|---|---|
| all quiet | 760 | 2/4/14/15/16/36 | 2/4/14/15/16/36 | 1.0/2.0/3.0/5.0/7.5/16.5 |
| in-game quiet | 67 | 2/2/3/3/4/4 | 2/2/3/3/3/4 | 2.0/2.0/2.5/3.0/3.5/4.0 |
| pregame quiet | 693 | 2/4/14/15/16/36 | 2/4/14/15/16/36 | 1.0/1.5/3.0/5.0/7.5/16.5 |
| pregame, REST spread ≥10c | 543 | 2/4/14/14/17/36 | 2/4/13/15/23/36 | 1.0/1.5/3.0/5.0/7.5/16.5 |
Pregame disagreement is structural (REST reports a wide book for thin markets) and irrelevant to FIRST78 (a pregame price is never a touch): telemetry
only. In game the maximum quiet disagreement was 4c (n=67, two games — thin evidence): threshold **6c on either side**, **5 consecutive** quiet samples
(≥ ~50 s at the 10 s in-game cadence). The token is the market's top-of-book generation, not the sequence: on one subscription the sequence is shared by
every market and changes with every message, so a per-market sequence is never stable (documented deviation from "gen AND seq").

## 4. Fault-domain table
| fault | current scope (before) | correct scope | before | correct | fix |
|---|---|---|---|---|---|
| WS/REST convergence mismatch | whole socket | one game | reconnect, all in-game games uncertain | that game degraded/blocked | `convergence.rs`, no reconnect path |
| one market's invalid delta | whole socket | one market | reconnect + fleet failover | quarantine that market, REST feeds it | `ws_book`/`ws_shadow` per-market |
| snapshot corrects one synced book | whole socket | one market | reconnect | book corrected, event, history uncertain for that game | `BookCorrected` |
| quarantined market keeps streaming deltas | n/a | one market | fault per message | ignored, reported once | `delta_while_quarantined` |
| stalled REST read | one game | one game | looked fresh (stamped at return) | stamped at request start | `read_started_ms` |
| stale ESPN for one game | one game | one game | — | — | no change (already per game) |
| one account read failure | fleet entries | fleet entries only | entries paused | same; management continues | no change |
| evidence/logging error | non-economic | non-economic | `degrade!` (counted, not fatal) | same | no change |
| stream Gap sets `account_clean=false` | fleet entries until next reconciliation | none (a feed gap is not account evidence) | entries paused ≤60 s | none | **not changed**: altering it changes replay of existing WAL rows; WAL-versioned migration recommended |

## 5. Trust-state model (cause, scope, start, evidence, recovery — no bare booleans)
`MarketTrust::{Healthy, Suspect{streak,since}, WsDegraded{reason,since,quiet_matches}}` per game; `GameFeedAuthority::{Ws, RestManagementOnly,
BlockedHistoryUncertain, Terminal}` per game (Control Room `GAME_FEED_AUTHORITY`, `market_trust`); first-touch history stays in the engine
(`blocker = FIRST78_HISTORY_UNCERTAIN:<reason>`, reason preserved: `WS_REST_CONVERGENCE_MISMATCH`, `WS_LOCAL_BOOK_CORRUPTION`, `WS_GAP`, …).
FIRST78 history transitions: `PRE_GAME_CLEAN → IN_GAME_COMPLETE_HISTORY → FIRST78_CONSUMED | FIRST78_HISTORY_UNCERTAIN → TERMINAL`; there is no
transition out of `HISTORY_UNCERTAIN` once in game (property-tested; mutant "heal from a later snapshot" is killed).

## 6. Diagnostics that can change economics (audited chain)
| diagnostic | threshold | can change | now |
|---|---|---|---|
| convergence mismatch | 6c/5 quiet in-game | one game's feed + entry | contained, never socket |
| stream last-message age | 30 s | fleet authority (REST fallback) | unchanged: connection-level |
| status heartbeat age | 5 s | fleet authority | unchanged |
| quote gap | 30 s per side | one game's history | per game |
| sequence gap | any | subscription | connection-level, correct |
| book delta invalid | any | one market | **now one market** |
| ws_rest_diverged counter | none | nothing | telemetry |

## 7. Temporal consistency
| comparison | time basis | bound | rule |
|---|---|---|---|
| WS book vs REST book | WS generation before/after the REST interval, connection generation | REST ≤ 2 s | skipped unless the market was stationary for the whole read |
| REST quote → reducer | stamped at request start (older end) | `quote_max_age` | a stall cannot look fresh |
| quote vs sports state | `sports_max_age_ms` per game | fresh at the decision | stale `pre` unverifiable, never a touch |
| account vs live quote | `account_max_age_ms` (120 s) | admission/resize | entries only |
| WS now vs REST earlier | never compared across a changed generation | — | `SkippedMovingMarket` |

## 8. Shared connection (kept)
One subscription, 70 markets, avg ~20 msgs/s (peak top-change rows 333/s; p99 90/s), reconnect ≈ 565 ms (113 reconnects, max 585 ms), sequence is
per subscription. Decision capacity ≈ 350 000 no-action events/s, socket channel 200 000 with a drop counter (0 dropped). Splitting connections
would cut the remaining *genuine* connection-level blast radius but multiplies sessions and sequence domains; with per-market trust now isolated from the
connection, no structural change is recommended until a real connection-level fault pattern is observed.

## 9. Findings
| # | sev | finding | status |
|---|---|---|---|
| 1 | high | convergence diagnostic reconnected the shared socket | fixed |
| 2 | high | one market's invalid delta / corrected snapshot reconnected the socket and triggered fleet failover | fixed (class C contained) |
| 3 | med | quarantined market would report a fault per message | fixed |
| 4 | med | REST quote stamped at response time overstated freshness after a stall | fixed |
| 5 | low | `Gap` sets `account_clean=false` (feed fault → account trust) | documented, WAL-versioned fix recommended |
| 6 | info | no per-market resubscribe: a quarantined market returns at the next connection-level snapshot (REST feeds it meanwhile) | recommended: delete/add_markets resubscribe after probing the API |
| 7 | info | incident tapes preserved on the host: `/var/lib/momento/nba-001/incidents/2026-10-04-ws-rest-convergence/` (+MANIFEST.sha256); the host cannot write the artifact bucket | done |

## 10. Fault-injection matrix (new entry / existing position / unrelated games) and evidence
Unrelated games are unaffected in every row except the connection-level rows (11, 13, 15–16, 30), which are fleet-wide by nature.
| # | case | entry | position | evidence |
|---|---|---|---|---|
| 1 | normal moving market | n/a | n/a | soak (30 skips/20 min) |
| 2 | thin market | n/a | n/a | tape fixture (pregame structural) |
| 3 | wide spread | telemetry | none | `ordinary_asynchronous_disagreement…` |
| 4 | REST arrives late | skipped | none | `a_late_or_failed_rest_read…` |
| 5 | REST stalls | skipped | none | same + soak (1/120 reads stall 3 s) |
| 6 | WS moves during REST | skipped | none | `a_moving_market_is_skipped…` |
| 7 | one quiet 3c mismatch | none | none | `one_quiet_3c_mismatch…` |
| 8 | repeated quiet mismatch | that game blocked | REST management | `repeated_quiet_in_game_mismatch…`, event tests |
| 9 | one-market WS corruption | that game blocked (in game, no touch) | REST management | `one_markets_corrupt_delta…`, `respond_market_fault` tests |
| 10 | one-market sequence gap | sequence is per subscription: row B | row B | `a_sequence_gap_rebuilds_the_connection…` |
| 11 | socket disconnect | fleet blocked until synced | REST management | `disconnect_marks_books_uncertain…` |
| 12 | reconnect | history proof required | continues | `reconnect_discards_the_old_book…` |
| 13 | auth failure | fleet REST | REST | `connect_failures_back_off_boundedly…` |
| 14 | duplicate WS message | idempotent | idempotent | `duplicate_frames_do_not_republish…` |
| 15 | reordered WS message | gap → fleet | REST | `a_reordered_message_is_a_gap…` |
| 16 | missing sequence | gap → fleet | REST | `a_gap_can_never_yield_a_synced_update` |
| 17 | stale REST snapshot | skipped; quotes age | last books | `SkippedRestInvalid`, request-start stamp |
| 18 | stale ESPN | that game paused | hedge continues | `SPORTS_STATE_STALE` tests |
| 19 | stale account | entries paused | management continues | `a_stale_account_stops_new_entries…` |
| 20 | disk fsync delay | decision waits (persist-before-send) | same | measured (LATENCY_V4); no skip path exists |
| 21 | WAL failure | fail closed | fail closed | `disk_full_blocks_the_decision…`, `corrupt_wal_row_fails_closed…` |
| 22 | outbox failure | fail closed | fail closed | `alert_and_order_outboxes_roll_back…` |
| 23 | 429 | entries deferred | risk probes first | `a_429_drains_the_bucket…` |
| 24 | ACK timeout | UNKNOWN, no blind retry | same | `timeout_is_unknown_not_rejected` |
| 25 | UNKNOWN order | blocked | looked up by client id | `crash_before_request_is_unknown…` |
| 26 | hedge during feed failover | n/a | trigger kept, REST hedge | `a_gap_with_a_live_position…`, timers test |
| 27 | partial hedge during failover | n/a | residual re-derived | `crash_after_partial_fill_recovers…` |
| 28 | simultaneous entry + hedge | hedge outranks | priority | `simultaneous_nba_q2_entry_and_q3_hedge…` |
| 29 | multiple market degradation | each game alone | each game alone | soak (2 structural + 11 corruptions, no cross-talk) |
| 30 | fleet transport loss | fleet blocked | REST | `a_stream_gap_before_or_around_the_touch…` |

## 11. Persistence of the optimized path
Trust state affecting economics is persisted before it can matter: `GameHistoryUncertain` is a WAL input (replayed on restart, tested). The runtime-only
`degraded` flag and the convergence latch only *restrict* (REST feed), they never grant; a restart returns a healthy game to the stream while the engine's
history block remains. `Undo`-based in-place apply publishes nothing before the row is durable (unchanged since V4; property-tested including aborted commits).

## 12. Backpressure
Observed peak 333 top-change rows/s against ~350 000/s decision capacity (1000x headroom); socket channel bounded at 200 000, drops counted (0). Soak: 23 games,
peak 1 948 msgs/s burst, no drops, decision p99 18 µs (debug build). REST, ESPN, depth, discovery and fee reads stay on worker threads; the decision thread
never waits on HTTP, evidence or dashboards.
