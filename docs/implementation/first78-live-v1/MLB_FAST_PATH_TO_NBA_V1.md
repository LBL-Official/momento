# MLB 001 fast path → NBA 001 V1

Release commit `8690635`. Deployed binary `beae5282f53ae0d9329b92b7f269b0e0123b775daf61305bae9925dffe6e3269`
(build `nba001-20261003T070419Z`), contract sha256 `59e081028694d3f8e077681577c3c5c67da93cf856db88330d1958cdaf1e0a21`,
policy hash `5466ce8e7360ac0376fa31b0846262ce63b0c6a6369938255d592230e453a8ec`, config hash
`2c9e259e7731d4bfc0f5420ec27dcd964fa1a7e0902ab9827bd75cfacac60807`, unit sha256
`c517a785f374ca9ec70eb8cfe9dbd27939055cfa0f7053390b95a5b8571d3fa7` (host `i-0f0849d5829476c31`).
The host runs this build **disarmed in shadow** (authorization still bound to the previous binary); **feed authority is REST**.
No software number below is a claim of "HFT speed": they are p50/p95/p99/max of a defined benchmark.

## 1. MLB 001's actual hot path (read from `apps/trading-engine/src/live.rs`, `crates/kalshi/src/{ws,book}.rs`)
```
ProductionWs::read()  (blocking socket, 250 ms read timeout; Idle when nothing arrives)
 -> handle_ws_text(): parse_ws_frame -> parse_orderbook_{snapshot,delta}
 -> LocalOrderBook::apply_{snapshot,delta}(sid, seq, msg)    [SeqTracker per sid]
 -> observe_book_quote(): skip if (bid,ask) unchanged; lookup ticker; build MarketEvent
 -> observe_one(): MlbStrategy::observe -> directives
 -> Build:   risk.decide_entry -> submit_approved -> KalshiVenue::submit_post_only -> transport.execute (blocking HTTPS POST)
 -> Cancel/Stop: cancel_entry_orders / submit_liquidation (REST GET orderbook best bid, then reduce-only POST)
 -> eprintln!("momento yes_bid_update ...") on every applied update
```
- **Runtime/concurrency:** one thread, blocking I/O, **no async runtime, no channels, no locks, no actors**. The socket read, book mutation,
  strategy, risk and order send are all direct calls on that thread. That is the whole "fewer hops" advantage: zero hops.
- **Persistence:** none in the decision path. State is `InMemoryPositionTracker` plus `persist_all` (JSON files) only at the housekeeping
  period; `append_audit` appends a line (no fsync). There is **no durable intent before send**.
- **Blocking work inside the same loop:** market discovery (REST event listing) every 30 s, `run_desk_housekeeping` (REST order/fill/position sync,
  file persistence) every heartbeat period, a REST `get_orderbook_best_yes_bid` inside `submit_liquidation`. While any of them runs, the socket is
  not read, so book events queue behind them (tails of tens to hundreds of ms).
- **Allocation in the hot path:** `LocalOrderBook::apply_delta` clones the whole `MarketBook` (two BTreeMaps) for every delta; `parse_orderbook_delta`
  re-deserializes from a cloned `serde_json::Value`; a stderr write per applied update.
- **Order transport:** `ProductionTradingTransport` (signed blocking `ureq`, keep-alive agent), the **same primitive NBA 001 uses**.
- **Sequence handling (weaker than NBA's):** `SeqTracker::check`: `seq <= prev` is treated as a *duplicate and ignored* (a reordered/old message is
  silently dropped, not a gap); `seq > prev+1` sets `gap`, the socket is dropped and rebuilt with a doubling backoff (1→30 s, not reset until a
  connect succeeds). No snapshot-vs-synced-book comparison, no per-market uncertainty, prices must be whole cents. I found no "history
  uncertain" concept in this path (the MLB strategy crate was not audited in depth): a resync snapshot simply becomes the next observation.

## 2. NBA 001 before this release
Per-game REST polling (fast tiers ~1 s) → `Input` queue → `Pipeline::feed` (reducer on a cloned engine state, WAL row + **fsync**, outbox row
**+ fsync + directory fsync**, `Sending` row + fsync, boundary call, `Acked` row + fsync, outbox updates + fsyncs) → blocking ESPN/recon inside the
same loop. Six fsyncs on the order path; `persist_epochs` rewrote a JSON file after **every** input.

## 3. What was reused / not reused from MLB
Reused: the **venue transport** (`ProductionTradingTransport`: signing, keep-alive, post-only/reduce-only bodies), the **WebSocket client**
(`ProductionWs`: auth, subscribe, `add_markets`), and the single-writer idea (one thread owns engine + WAL + venue; everything else is a worker that
sends plain results). Not reused: `LocalOrderBook` (per-delta clone, silent reorder handling, whole-cent only), the in-loop REST calls, the lack of
durable intent. NBA's own `ws_book::Feed` is 1.8–2× faster per message and strictly safer.

## 4. NBA-specific changes in this release
- **Event-driven decision path (switch, default REST).** `feed_authority = "WS"` in the hash-bound authorization file makes a synchronized book change a
  `Quote` input straight into the reducer on the supervisor thread (`WsMsg::Update{recv}` → `pipe.feed(...)`). The reducer is transport-blind: the same
  `Input::Quote` type, whole-cent conservative conversion (bid floors, ask ceils; sub-cent counted). No polling timer sits between the book event and
  the decision. The supervisor **waits on the WS channel instead of sleeping**.
- **Unchanged books stay true.** A synchronized, unchanged book is re-fed on a schedule (1 s with open risk, 2 s in game, 4 s otherwise) so the reducer's
  freshness bounds and 30 s quote-gap rule never read a quiet side as a feed gap.
- **Fallback and verification.** Any unsynchronized book, gap or dead socket returns that game to fast REST. While WS is authoritative REST re-reads a game every
  10 s (30 s quiet) and compares within 1¢; two consecutive divergences force a resync. `Input::Gap` is fed on a gap: in-game FIRST78 history is permanently
  uncertain (no entries), pre-game history re-establishes. A resync snapshot never creates a first touch (test).
- **ESPN and account reconciliation moved to worker threads.** Results come back as messages; nothing slow runs between a book event and the decision.
- **Persistence profiled and trimmed, one durable boundary kept.** The row carrying a `Submit`/`Cancel` action (the intent) is fsynced before anything is
  sent. Pure market rows and order-state rows (`Sending`, `Acked`, fills, ...) are appended but fsynced in groups (≤ 1 s); the order outbox is written without
  fsync (the WAL is its source of truth). A staged order is **looked up on resume, never blindly re-sent** (new fault test). `persist_epochs` only runs on inputs
  that can change epochs. Order path fsyncs: 6 → 1.
- **Entry repricing is book-driven.** The timer ladder is gone: replace only when the best bid is above our price and a better maker price exists
  (best bid + 1¢, ≤ 82¢, < ask); cancel → reconcile → resize → replace. Contract `entry_reprice_ms` 1000 → 250 (minimum spacing only; policy hash changed).
- **Engine clock is anchored monotonic** (wall time once at start + OS monotonic), so hedge deadlines cannot be shifted by a wall-clock step; skew vs wall is exposed.

## 5. Sequence / recovery differences vs MLB
| | MLB | NBA |
|---|---|---|
| duplicate seq | ignored | ignored, counted, never applied twice |
| older seq (reorder) | ignored as duplicate | `OUT_OF_ORDER` gap → books uncertain → rebuild |
| gap | drop socket, backoff doubling, books cleared | books `UNCERTAIN`, message refused, socket rebuilt, `Input::Gap`, REST fallback |
| delta before snapshot | `Unready` | book uncertain + rebuild |
| snapshot vs synced book | silently replaced | mismatch counted, rebuild |
| prices | whole cents (error otherwise) | exact fixed point (1/10,000 $), sub-cent rounded against us for the reducer |
| history after resync | not modelled in this path | in-game FIRST78 history uncertain, entries blocked |
| ack timeout on connect | none | 10 s subscribe-ack deadline; idle > 45 s ⇒ dead |

## 6. Measured latency (software overhead; no network; synthetic stream; `cargo test --release ... bench -- --ignored`)
Same generator, same 54 markets × 60 levels, 200,000 deltas, same measurement code shape in both crates.
| measurement | MLB | NBA |
|---|---|---|
| WS text → canonical book — Mac (M-series) p50 / p95 / p99 | 1.375 / 1.5 / 1.75 µs (712k msg/s) | **0.75 / 1.08 / 1.63 µs (1.19M msg/s)** |
| WS text → canonical book — AWS Graviton3 c7g.xlarge | 2.96 / 3.18 / 3.33 µs (334k msg/s) | **1.46 / 1.60 / 1.74 µs (670k msg/s)** |
| book event → order boundary returned — Graviton3 (cheap fsync) | 26.2 / 28.5 / 30.5 µs, **no durable intent** | 54.2 / 69.6 / 75.7 µs (**durable intent + outbox + order rows**) |
| book event → order boundary returned — Mac (fsync ≈ 4 ms) | 36 / 55 / 75 µs | 4.08 ms p50 (= 1 fsync + ~0.1 ms) |
| market-data row → committed state (NBA reducer + WAL append) | n/a (in memory) | 3.9 µs p50 / 5.0 p95 / 5.3 p99 (builder); max includes the ≤1 s group fsync |
| NBA event → send stages (builder, p50) | | decision 7 µs · signal→durable intent 20 µs · intent→boundary 34 µs |
| **Host durability primitive** (append 521 B + fsync on `/var/lib/momento`, xfs on the production EBS volume, 2,000 samples) | | **p50 1.95 ms / p95 2.15 / p99 2.72 / max 9.5 ms** |
**What this means.** On the production host the NBA decision path costs the MLB-equivalent software time (tens of µs) **plus one fsync (~2 ms)**: the durable-intent
premium is a measured ~2 ms, not hundreds of ms or seconds. Network send+ACK is a Kalshi round trip on top (measured separately as `intent_to_boundary` in the Control Room).
Not measured: the whole path on the host itself (the benchmark binary was not run there; the host number is builder software time + measured host fsync), CPU/allocation
profiles beyond the single-thread events/s above, and queue depth under a real burst.

**AWS soak, shadow, WS authority forced on in a scratch instance (unarmed, no runtime authorization), 4 games forced to fast tier, ~230 s:**
authority switched REST→WS once; WS books 48/48 synced, 1,931 messages, 0 gaps, 0 reconnects; 83 book changes fed to the reducer plus 2,278 scheduled
refresh feeds; **book event received → reducer returned p50 0.181 ms / p95 0.242 ms / p99 1.09 ms / max 1.62 ms**; reducer decision p50 26 µs; queue age p50 0 / p99 0.12 ms;
REST verification 160 converged / 3 diverged within 1¢ (divergences are now recorded as `WS_REST_DIVERGENCE` events for inspection); RSS 53 MB, CPU 2.3%, 0 HTTP 429.

## 7. Promotion gates (WS becomes the decision feed)
Promotion is **not** done; authority stays REST until the owner sets `feed_authority: "WS"` in the authorization file for a reviewed release.
| Gate | Status |
|---|---|
| snapshot + deltas deterministic; duplicate/missing/reordered sequence; reconnect/resnapshot; burst; sub-cent | PASS (`ws_book`, `ws_shadow`, `ws_path_tests`; 5,000-delta burst) |
| FIRST78 history uncertainty blocks entry after a gap; resync cannot create a touch | PASS (`ws_path_tests`) |
| A/B orientation, transport-blind reducer, replay deterministic | PASS |
| no duplicate strategy action / economic order under duplicate messages | PASS |
| restart recovery incl. staged-order lookup-first | PASS (fault tests) |
| fallback to REST | PASS by construction + test of the per-game authority predicate; **live fallback under a real disconnect not yet exercised on AWS** |
| REST and WS converge | PARTIAL: 160 / 163 verification samples within 1¢ in the soak; needs a live game |
| AWS soak | PARTIAL: ~4 min forced-tier shadow soak, shadow dual feed running continuously since 05:20Z |
| REST-vs-WS tape evidence (exact / late / price-late / missed / false-first) | COLLECTING: no FIRST78 touch has happened yet |
| Control Room exposes WS + hot-path health | PASS |
**WS_PRODUCTION_PROMOTION_ELIGIBLE = NO** (evidence still being collected; needs real-game convergence, a live disconnect/fallback exercise, and tape results).

## 8. How to turn it on later (owner action, not done)
Add `"feed_authority": "WS"` to `/etc/momento/nba-001/authorization.json` (it is already hash-bound; the control room shows `FEED_AUTHORITY` and
`authority_switches`). Remove it to return to REST instantly. The authorize script was not changed in this release.
