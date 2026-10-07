# Shadow research tables v1 (`shadow-v1.0.0`)

Status: **v1, written by `momento_archive/shadow.py` (+ `shadow_tables.py`)**. **Research only.** Nothing here submits,
amends or cancels an order and nothing here knows how to: a *virtual maker intent* is a **record** computed after the
fact from public data. `LIVE EXECUTION = FALSE`. Nothing in this layer has been checked against a real capture yet
(see Limitations).

Inputs are the compacted game tables (`compact.load_game_tables`: `topbook`, `trades`, `deltas`, `snapshots`,
`book_generations`, `quality_events`, `status`) and the game's ESPN state rows (`espn.StateRow`, or dicts with the
`espn_state` table columns). The replay semantics they rest on are in `replay_v1.md`, the table conventions in
`tables_v1.md`. Files: `<game_dir>/derived/v1/shadow/<table>.parquet` (Tier 2, regenerable) plus `_shadow.json`.

## Conventions

* **Integers only.** Prices `*_e4` (USD x 10 000, one cent = 100), quantities `*_h` (hundredths of a contract), times
  integer nanoseconds (`*_wall_ns`) or milliseconds (`*_ms`), money in **centicents** ($0.0001). ESPN clocks are integer
  milliseconds remaining in the period (`clock_ms`). No floats anywhere in the tables or the hash input.
* **Receive order is canonical.** Events are ordered by tape `rec_idx`. Time arithmetic uses an *effective* wall clock:
  `wall_ns` made monotone with a running maximum over the game's data records (`topbook`, `deltas`, `trades`, `snapshots`,
  `status`), so a wall-clock step backwards never reorders history. A quality row (which can carry another process's clock)
  is placed by its own wall time clamped between its neighbouring data records. ESPN rows join on their own
  `recv_wall_ns` (same host clock). No interpolation anywhere: a state is "the last known row at or before the time", with
  its age.
* **Determinism.** Every table is sorted by its declared key (all keys are unique) and hashed with
  `parquet_io.content_hash`. `SHADOW_HASH = SHA-256(SHADOW_ALGO_VERSION || content_hash(first_touch_events) ||
  content_hash(virtual_maker) || content_hash(latency_counterfactuals) || content_hash(wick_support))` (raw 32-byte
  digests, declared order), exactly as `REPLAY_HASH` is built. `SHADOW_ALGO_VERSION` is bumped whenever any rule below
  changes. `_shadow.json` records `algo_version`, the input `replay_hash`, the ESPN-rows fingerprint, the parameters, the
  per-table hashes and `shadow_hash`; `run_game_shadow` skips the rewrite when the inputs fingerprint is unchanged and every
  file is intact (`status = UNCHANGED`).

## 1. First touches (`first_touch_events`)

For each threshold `T` in 77..83 (cents) and each **definition**, the first in-game top-of-book observation of **either**
contract of the game:

| definition | rule (units e4) |
|---|---|
| `BID_GE_T` | `best_bid_e4 >= T * 100` (matches the first-touch hold study) |
| `MID_GE_T` | `mid2_e4 >= 2 * T * 100`, `mid2_e4 = best_bid_e4 + best_ask_e4`, both sides present (matches `SIGNAL_MID2` in `strategies/nba/src/live_v1.rs`) |

Only **TRUSTED** book states are observations (an `UNCERTAIN` row repeats the last known values and is never one).
There is no spread filter (the 1-minute bar studies used one); the spread is recorded.

**One latch per (game, threshold, definition).** A touch outside every lane still consumes it (`lane = OUTSIDE`,
`in_lane = false`), as in the live worker.

**In-game gating.** An observation counts when the ESPN state in force (last row received at or before it) is

* `status_state = 'in'`, **not** `STATUS_HALFTIME` (ESPN reports halftime as `in`; nobody is playing), not `completed`, and
* at most **60 s** old (`STATE_FRESH_MS`).

Pre-game, halftime and post-game observations are ignored (not reported). A **missing or stale** state cannot verify an
in-game observation: the first such qualifying observation per (threshold, definition) is reported as a
`row_kind = UNVERIFIED_CANDIDATE` row (`state_verified = false`, `consumed_latch = false`, `lane = NULL`) and does **not**
consume the latch. Exceptions that are provably not in-game and are not reported: a last known state of `post`/completed
(any age), and any observation before the game's `scheduled_start_utc` when no fresh state exists.

**Carry-in observation.** The book state in force when the gate opens (tip-off, the end of halftime, ESPN returning after a
stale spell) is observed too (`obs_kind = STATE_UPDATE`): a market already above `T` at tip-off latches at tip-off
(`wall_ns` = the ESPN receive time, `touch_rec_idx` / `book_wall_ns` = the book row in force). A book change is
`obs_kind = BOOK_UPDATE`. Without this a quiet book that is above `T` at tip-off would only latch at its next change.

**Lanes** (`lane_for`; `apps/nba-001` / `strategies/nba/src/live_v1.rs` `LaneWindow::contains`, `backtest.py lane_for`;
clock = seconds remaining in the period):

| lane | rule |
|---|---|
| `NBA_Q2` | NBA, period 2, `0 < clock <= 720` |
| `NBA_Q3` | NBA, period 3, `clock <= 720` |
| `NCAAB_H1_SECOND_TEN` | NCAAB, period 1, `0 < clock <= 600` |
| `NCAAB_H2_FIRST_TEN` | NCAAB, period 2, `600 <= clock <= 1200` |
| `OUTSIDE` | in-game, none of the above (consumes the latch) |
| `UNKNOWN_CLOCK` / `UNKNOWN_SPORT` | period/clock missing, or a sport other than NBA/NCAAB (labelled, never forced into a lane; `in_lane = NULL`) |

Boundaries are pinned by tests (clock exactly 720 / 0 / 600 / 1200). The clock is the one in the ESPN state in force, up to
a poll old (`sports_state_age_ms`).

**`first_touch_certainty`** says whether an *earlier* touch could have been missed. `CERTAIN` needs, for **both**
contracts, a chain of book generations that is proven (`book_generations.verified_rec_idx`) continuously from before the
in-game start (first counting ESPN state) through the touch, and no earlier unverified candidate. Otherwise, in this
precedence:

| value | meaning |
|---|---|
| `UNCERTAIN_NO_PREGAME_BOOK` | a contract's book was first seen after the in-game start (or never) |
| `UNCERTAIN_GAP_BEFORE_TOUCH` | a proven chain does not cover the in-game start through the touch (a gap/disconnect/untrusted generation; a matching `NEW_SNAPSHOT` resync does **not** break the chain) |
| `UNCERTAIN_STATE_UNVERIFIED` | an earlier qualifying observation could not be verified (stale/missing ESPN), or the row itself is an unverified candidate |

The three causes are also given as booleans (`cert_no_pregame_book`, `cert_gap_before_touch`, `cert_earlier_unverified`).
Proven coverage is `[start_rec_idx, verified_rec_idx]` per generation (`END_OF_DATA` is covered to the end of the data);
generations join when the next starts at or before the previous frontier.

Context columns: `touch_on_ask_side` (the previous state of the contract had the same bid, so the ask caused the touch;
NULL without a previous state), `last_trade_price_e4` / `last_trade_age_ms` (last WS trade of the contract, any side),
depth at 1 (`bid_qty_h`, `ask_qty_h`), 3 and 5 levels, `gen`, `trust`, `conn_gen`, scores, period, `clock_ms`.

## 2. Virtual maker (`virtual_maker`)

One **virtual BUY YES limit at `T` cents** (`order_price_e4 = T * 100`) per latched first-touch row (any lane, including
`OUTSIDE`) and latency `L` (default 0, 50, 250, 1000 ms), placed at `touch wall + L`. The state at placement is the last
known top of book of the touched contract at that receive position (`state_age_ms`). `order_size_h` is 100 (one
contract) by default; any hundredths quantity works and partial fills happen. `queue_position_exact = false` always: an
exact queue position is never claimed.

* **WOULD_CROSS**: best ask at placement `<= T`. The intent would take liquidity; the ask is recorded
  (`place_best_ask_e4`) and nothing is simulated.
* **Q0 (`queue_ahead_h`)**: the displayed YES-bid quantity at exactly `T` at placement, rebuilt from the replayed snapshots
  and applied deltas (so it is exact for a price below the best bid too); 0 when `T` is above the best bid (we would be
  first). Checked equal to `bid_qty_h` when `T` is the best bid.
* **Order life** ends at the earliest of: `PRICE_85` (the first TRUSTED state with `best_bid >= 85c` or `mid2 >= 170c`,
  `EXPIRY_MID2_E4 = 17000`; that state is included in the path statistics), `LANE_END` (the ESPN period/half ends: a
  period change, `STATUS_END_PERIOD` or `STATUS_HALFTIME`; detected up to one poll late), `GAME_END` (ESPN `post`/completed,
  or the market's `determined`/`settled`/`closed`/`finalized` status or a `result`), `MAX_LIFE` (150 minutes), `DATA_END`
  (the data stops first: the order never ended, see UNDETERMINED).
* **Qualifying prints.** Only a trade where **the taker bought NO** (a taker selling YES, hitting resting YES bids) can fill
  the order (`qualifying_side`, pinned by a golden test): `taker_side = 'no'` qualifies, `'yes'` does not, anything else is
  unknown (not qualifying, counted in `n_unknown_trades` when it could matter, i.e. its price is `<= T` or unknown). The
  raw `taker_outcome_side` stands in only when `taker_side` is absent, and a disagreement makes the print unknown; a row
  whose yes+no prices do not sum to 10 000 is unknown; `side_raw` never decides (its meaning on a trade frame is
  unverified). `is_block_trade = true` is excluded (`n_block_trades_excluded`). WS trades are de-duplicated by `trade_id`
  (the replay keeps unsequenced duplicates as evidence). REST trades whose id is not a WS trade are placed by their exchange
  time (`src_ts_ms`); they never repair a gap.
* **Fill rules.** Let `P_at` be the cumulative qualifying print quantity at exactly `T` since placement, `R` the
  cumulative applied book reduction at `T` (cancels **or** trade consumption), and `U = max(0, R - P_at)` the reductions
  that no print explains. A reduction caused by a print is therefore **never counted twice** (it is part of `R` and of
  `P_at`, so `U` does not see it, whichever frame arrived first). The quantity reaching us under a bound is
  `clamp(P_at - max(0, Q0 - credit), 0, size)` with

  | bound | `credit` (cancels ahead of us) |
  |---|---|
  | `CONSERVATIVE` | 0 |
  | `CENTRAL` | `U // 2` (the midpoint; see "Interpretation notes") |
  | `OPTIMISTIC` | `U` (every unexplained reduction was ahead of us) |

  A qualifying print **strictly below** `T` fills the order for certain under every bound (every bid at `T` was consumed
  first), whatever the queue. Cancels alone (no print) never fill under any bound.
* **Classes** (`fill_class`):

  | class | meaning |
  |---|---|
  | `CERTAIN_FILL` | a qualifying print strictly below `T` during the life |
  | `HIGH_CONFIDENCE_FILL` | no such print, but the CONSERVATIVE bound is exhausted (`P_at > Q0`) |
  | `POSSIBLY_FILLED` | only the OPTIMISTIC bound is exhausted |
  | `DEFINITELY_NOT_FILLED` | even the OPTIMISTIC bound fails at the order's end, with complete data |
  | `UNDETERMINED` | see below; `undetermined_reason`, and `class_before_gap` when a gap made it so |
  | `WOULD_CROSS` | the ask was at or below `T` at placement |

  The class says whether *any* quantity filled under the bound; `fill_qty_{conservative,central,optimistic}_h` give the
  amount (a partial fill is `0 < qty < order_size_h`) and `fill_wall_ns_*` the first time each bound became positive.
  `ms_to_possibly_fillable` is the OPTIMISTIC first fill, `ms_to_definitely_fillable` the earlier of the certain print and
  the CONSERVATIVE first fill. The time of a fill that depends on a reduction is the time of the book frame that completes
  the evidence.
* **UNDETERMINED.** The life must be fully observed. A gap makes the order UNDETERMINED unless a `CERTAIN_FILL` or
  `HIGH_CONFIDENCE_FILL` was already established before it; only events received before the fault was detected count.
  A gap is: the proven book coverage of the contract ends before the order's end (`BOOK_GAP`: disconnect, sequence gap,
  reorder, corruption, a resync that does not match); any quality row in `TRADE_LOSS_EVS` (`WS_DISCONNECT`, `WS_RECONNECT`, `CONN_GEN_CHANGE`, restarts, torn
  tails, `DROPPED_BACKPRESSURE`, `HOST_SLEEP_GAP`, `STALE_FEED`, `NOT_JSON`, `RESYNC_REQUESTED`, sequence gaps, quarantines...,
  and a ticker-less `MALFORMED_FRAME`) naming the contract or the connection (`TRADE_DATA_GAP:<ev>`; the trade channel is
  not sequence-checked, so these rows are the only evidence; the names come from the collector's `core.rs` and the replay);
  the data ending before the order (`DATA_END`); an untrusted or missing book state at placement
  (`PLACEMENT_STATE_UNTRUSTED` / `PLACEMENT_STATE_UNAVAILABLE`); a price level whose queue cannot be rebuilt (`QUEUE_LEVEL_UNKNOWN`, only
  when the generation table is missing); an unclassifiable trade at or below `T` in the life
  (`UNKNOWN_TRADE`); or a game with no WS trade rows at all (`NO_TRADE_DATA`).
* **Ordering ambiguity** (`ordering_ambiguous`). Trade and book frames come from different sids with no ordering
  guarantee, so the receive order between them is not trusted. Inside the life the totals `P_at` and `R` decide the fill
  and do not depend on that order; what can flip is which events fall inside the life. A row is flagged when a qualifying
  print at or below `T`, or a book reduction at `T`, lies within 250 ms (`AMBIGUITY_MS`) of a boundary of the life: the
  placement, the end (not `DATA_END`) or the start of a gap. It is a label; the class is not changed.
* **Path.** `max_bid_in_life_e4`, `min_bid_after_touch_e4` (the "pullback"), `ran_away` (the best bid exceeded `T + 3c` and
  never came back to `<= T` for the rest of the life).
* **Settlement and P&L.** `settle_result` is the last `yes`/`no` in the `status` table for the contract, else NULL.
  `fee_nominal_cc` is the maker fee for the full order at `T`. `pnl_nominal_cc` is the P&L in centicents of the full order
  held to settlement (`(payout_e4 - price_e4) * size_h / 100 - fee`, payout 10 000 for `yes`, 0 for `no`), and
  `pnl_{conservative,central,optimistic}_cc` the same for each bound's filled quantity (0 when nothing filled); all NULL
  when unsettled.

## 3. Fees

Integer centicents, a port of `FeeModel::order_fee_centicents` (`strategies/nba/src/fees.rs:155-181`):
`centicents = ceil(coef * M * C * p * (100 - p))` with `coef = 7/100` (taker) or `7/400` (maker), `M` the series multiplier
(KXNBAGAME: 1, `quadratic_with_maker_fees`, verified in `research/vital/bots/nba-001/FEES.md`), `C` whole contracts, `p`
whole cents in 1..=99, rounded **once per order**, `CENT` precision rounds up to whole cents. `shadow.order_fee_centicents`
is the whole-contract port (the Rust unit test values are reproduced: 1538 contracts at 78c = 184 745 taker / 46 187 maker);
`order_fee_centicents_h` is the same formula for hundredths and an e4 price in exact rational arithmetic (equal on whole
contracts at whole cents, tested). How the venue rounds a **fractional** fill is unverified, and the fee type/multiplier of
the NCAAB series is not verified either (the same model is applied). The float `maker_fee_cents` of
`research/first_touch_shadow` is not used.

## 4. Latency counterfactuals (`latency_counterfactuals`)

For each latched first touch and `L` in 0, 10, 25, 50, 100, 250, 500, 1000 ms: the touched contract's last known book at
`touch + L` (`state_label = LAST_KNOWN_STATE`, `state_age_ms`, `state_trust`), never interpolated. `entry_ask_e4` (the best
ask) and `maker_price_e4` (best bid + one tick) are NULL unless the state is TRUSTED; the tick (`tick_e4`) is 100 only when
every observed 10-90 cent level of the contract (snapshots and deltas) is a whole cent, else NULL (the series' tick structure
is not in the archive), and `maker_price_e4` is also NULL when it would reach the ask. `ask_delta_e4` / `bid_delta_e4` are
against the touch observation, `ask_le_threshold` says a limit at `T` would cross.

## 5. Wick support (`wick_support`)

Per ticker per UTC minute that has at least one event: the first time the YES bid made the minute's **lowest** value
(`low_bid_e4`, `low_wall_ns`; a carry-in state counts from the minute start), the depth then (`low_bid_qty_h`,
`depth_bid_3/5_qty_h`), `dwell_ms` (how long the bid stayed within 1 cent of that low; it may run past the minute;
`dwell_end_reason` is `ABOVE_LOW_PLUS_1C`, `NO_BID`, `UNTRUSTED` or `DATA_END`), the **opposite market's** last known best
ask at that moment (`opp_*`, the other ticker of the game, with its state age and trust), `wick_depth_e4` (minute open minus
low) and `recovery_ms` (until the bid is back at the minute's open, `recovered` false when never). Only TRUSTED states
count; `open_bid_e4` is the bid of the first state of the minute (the carry-in if any). An optional candle table
(`candles_1m`, or venue candles with `yes_bid_low_e4`) adds `candle_yes_bid_low_e4` and `low_matches_candle`. **Data
retention only: no stop is defined, evaluated or recommended.**

## Public API (`momento_archive/shadow.py`)

```python
detect_first_touches(tables, game, espn_states, thresholds=(77..83), *, fresh_ms=60000) -> pa.Table
virtual_maker(tables, touches, espn_states, game, latencies_ms=(0, 50, 250, 1000), bounds=BOUNDS, *,
              size_h=100, ambiguity_ms=250, max_life_ms=9_000_000, expiry_mid2_e4=17000, fee_model=NBA_FEES) -> pa.Table
latency_counterfactuals(tables, touches, latencies_ms=(0, 10, 25, 50, 100, 250, 500, 1000), *, game=None) -> pa.Table
wick_support(tables, venue_or_archive_candles=None, *, game=None) -> pa.Table
run_game_shadow(archive_root, game, espn_states, *, write=True, force=False, thresholds=..., latencies_ms=...,
                counterfactual_latencies_ms=..., venue_or_archive_candles=None) -> dict
shadow_tables_for_game(tables, game, espn_states, ...) -> dict[str, pa.Table]      # the four tables, one pass over the data
shadow_hash(table_hashes) -> str
qualifying_side(trade_row) -> bool | None          classify_print(trade_row) -> str          lane_for(sport, period, clock_ms) -> str
order_fee_centicents(liquidity, qty, price_cents, model=NBA_FEES) -> int       order_fee_centicents_h(liquidity, qty_h, price_e4, model) -> int
maker_fee_cc(qty_h, price_e4, model=NBA_FEES) -> int
```

`tables` is the dict returned by `compact.load_game_tables` (or a replay result's `tables`); `touches` is the
`first_touch_events` table (only latched, verified rows drive the other tables). `run_game_shadow` returns
`{status: WRITTEN | UNCHANGED | COMPUTED | NOT_COMPACTED | NO_DATA, algo_version, replay_hash, inputs_fingerprint,
shadow_hash, table_hashes, tables: {name: {file, rows, content_hash, sha256, bytes}}, params, counts, generated_at}`;
`counts` has first touches per `threshold/definition`, unverified candidates, certainty and lane histograms and the
`fill_class` histogram per `threshold/definition/L<latency>`.

Cost: all four tables of a synthetic game with 502 000 top-of-book rows (516 000 tape records, 14 000 trades, 1 445 ESPN
rows) take about 2 s from the compacted tables (first touches 0.6 s, virtual maker 0.6 s incl. the book arrays, wick
support 0.6 s, latency 0.05 s); the worst case for the detector (no ESPN state at all, every row above the threshold) is 1.8 s.
Memory is about 230 MB above the loaded tables. No numpy: `pyarrow` compute and `array.array` only.

## Interpretation notes and deviations from the design

1. **CENTRAL** is the midpoint of the two bounds (`credit = U // 2`). The shadow spec's wording for the central rule ("strictly
   below, or at-price after the displayed queue is consumed") is what the CONSERVATIVE bound computes here (credit 0), so a
   distinct midpoint was needed (`central_credit`); change it only with a `SHADOW_ALGO_VERSION` bump. Class decisions use only the
   CONSERVATIVE and OPTIMISTIC bounds.
2. `lane` is `OUTSIDE` for a verified touch outside every lane (it consumes the latch) and NULL only for unverified rows.
3. `ordering_ambiguous` is boundary based (see above): a print/reduction pair closer than the window inside the life is *not*
   flagged because every fill with its own book reduction would be, and the totals do not depend on that order.
4. "Best bid mid >= 85" is implemented as `mid2 >= 170c` or `best_bid >= 85c` on TRUSTED states of the touched contract.
5. UNDETERMINED also covers `UNKNOWN_TRADE` and `NO_TRADE_DATA` (a "definitely not filled" claim needs usable trade data).
6. `wall_ns` of a touch row is the observation time (running-max corrected); `book_wall_ns` is the raw receive time of the
   book row.

## Limitations (nothing here has been run on a real capture)

* **Queue position is a bound, not a fact.** Cancels cannot be told from trades without prints; the three bounds are
  assumptions about where cancels sat in the queue, nothing more.
* The **trade channel is not sequence-checked**: trade-frame loss is only detectable through quality rows. Lost frames the
  collector never noticed are invisible.
* Verified coverage is **per sid** (`replay_v1.md`): a quiet sid under-claims it, which can turn an order UNDETERMINED that a
  perfect observer could classify.
* ESPN state is a poll (about 5 s): lane, halftime and period-end boundaries are as late as the poll; the 60 s freshness
  limit is a heuristic. `STATUS_HALFTIME` is the only non-play status excluded.
* REST trades are placed by the exchange clock, whose offset to the collector clock is not measured here.
* The fee for a fractional quantity and for NCAAB series is unverified; `tick_e4` is inferred from observed levels.
* The `OUTSIDE`-lane rows are simulated too (they only carry the lane label); the live worker would not trade them.
* A touch is a signal on the public book, not an order: `first_touch_events` is not a record of what the bot did.

## Tables

All integer/string/bool columns as declared in `python/momento_archive/shadow_tables.py` (the source of truth; the tables
below are generated from it).

#### `first_touch_events` columns

Sort key: `(threshold, definition, touch_rec_idx, ticker, row_kind, wall_ns)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `game_key` | string | no |
| 2 | `ticker` | string | no |
| 3 | `threshold` | int32 | no |
| 4 | `definition` | string | no |
| 5 | `row_kind` | string | no |
| 6 | `consumed_latch` | bool | no |
| 7 | `state_verified` | bool | no |
| 8 | `obs_kind` | string | no |
| 9 | `touch_rec_idx` | int64 | no |
| 10 | `wall_ns` | int64 | no |
| 11 | `book_wall_ns` | int64 | no |
| 12 | `mono_ns` | int64 | no |
| 13 | `incarnation` | string | no |
| 14 | `conn_gen` | int32 | no |
| 15 | `gen` | int32 | no |
| 16 | `trust` | string | no |
| 17 | `espn_status_state` | string | yes |
| 18 | `espn_status_name` | string | yes |
| 19 | `sports_state_age_ms` | int64 | yes |
| 20 | `sports_state_recv_wall_ns` | int64 | yes |
| 21 | `period` | int32 | yes |
| 22 | `clock_ms` | int64 | yes |
| 23 | `home_score` | int32 | yes |
| 24 | `away_score` | int32 | yes |
| 25 | `lane` | string | yes |
| 26 | `in_lane` | bool | yes |
| 27 | `best_bid_e4` | int32 | yes |
| 28 | `bid_qty_h` | int64 | yes |
| 29 | `best_ask_e4` | int32 | yes |
| 30 | `ask_qty_h` | int64 | yes |
| 31 | `mid2_e4` | int32 | yes |
| 32 | `spread_e4` | int32 | yes |
| 33 | `depth_bid_3_qty_h` | int64 | no |
| 34 | `depth_bid_5_qty_h` | int64 | no |
| 35 | `depth_ask_3_qty_h` | int64 | no |
| 36 | `depth_ask_5_qty_h` | int64 | no |
| 37 | `touch_on_ask_side` | bool | yes |
| 38 | `last_trade_price_e4` | int32 | yes |
| 39 | `last_trade_age_ms` | int64 | yes |
| 40 | `first_touch_certainty` | string | no |
| 41 | `cert_no_pregame_book` | bool | no |
| 42 | `cert_gap_before_touch` | bool | no |
| 43 | `cert_earlier_unverified` | bool | no |
| 44 | `ingame_start_wall_ns` | int64 | yes |

#### `virtual_maker` columns

Sort key: `(threshold, definition, touch_rec_idx, ticker, latency_ms)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `game_key` | string | no |
| 2 | `ticker` | string | no |
| 3 | `threshold` | int32 | no |
| 4 | `definition` | string | no |
| 5 | `lane` | string | yes |
| 6 | `touch_rec_idx` | int64 | no |
| 7 | `touch_wall_ns` | int64 | no |
| 8 | `latency_ms` | int32 | no |
| 9 | `order_price_e4` | int32 | no |
| 10 | `order_size_h` | int64 | no |
| 11 | `queue_position_exact` | bool | no |
| 12 | `placed_wall_ns` | int64 | no |
| 13 | `placed_rec_idx` | int64 | no |
| 14 | `state_trust` | string | yes |
| 15 | `state_age_ms` | int64 | yes |
| 16 | `place_best_bid_e4` | int32 | yes |
| 17 | `place_best_ask_e4` | int32 | yes |
| 18 | `place_bid_qty_h` | int64 | yes |
| 19 | `queue_ahead_h` | int64 | yes |
| 20 | `fill_class` | string | no |
| 21 | `undetermined_reason` | string | yes |
| 22 | `class_before_gap` | string | yes |
| 23 | `end_reason` | string | yes |
| 24 | `end_wall_ns` | int64 | yes |
| 25 | `life_ms` | int64 | yes |
| 26 | `fill_qty_conservative_h` | int64 | yes |
| 27 | `fill_wall_ns_conservative` | int64 | yes |
| 28 | `fill_qty_central_h` | int64 | yes |
| 29 | `fill_wall_ns_central` | int64 | yes |
| 30 | `fill_qty_optimistic_h` | int64 | yes |
| 31 | `fill_wall_ns_optimistic` | int64 | yes |
| 32 | `certain_fill_wall_ns` | int64 | yes |
| 33 | `ms_to_possibly_fillable` | int64 | yes |
| 34 | `ms_to_definitely_fillable` | int64 | yes |
| 35 | `n_prints_below` | int32 | no |
| 36 | `qty_prints_below_h` | int64 | no |
| 37 | `n_prints_at` | int32 | no |
| 38 | `qty_prints_at_h` | int64 | no |
| 39 | `reductions_at_t_h` | int64 | no |
| 40 | `unexplained_reductions_h` | int64 | no |
| 41 | `n_unknown_trades` | int32 | no |
| 42 | `n_block_trades_excluded` | int32 | no |
| 43 | `ordering_ambiguous` | bool | no |
| 44 | `ran_away` | bool | yes |
| 45 | `min_bid_after_touch_e4` | int32 | yes |
| 46 | `max_bid_in_life_e4` | int32 | yes |
| 47 | `settle_result` | string | yes |
| 48 | `fee_nominal_cc` | int64 | yes |
| 49 | `pnl_nominal_cc` | int64 | yes |
| 50 | `pnl_conservative_cc` | int64 | yes |
| 51 | `pnl_central_cc` | int64 | yes |
| 52 | `pnl_optimistic_cc` | int64 | yes |

#### `latency_counterfactuals` columns

Sort key: `(threshold, definition, touch_rec_idx, ticker, latency_ms)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `game_key` | string | no |
| 2 | `ticker` | string | no |
| 3 | `threshold` | int32 | no |
| 4 | `definition` | string | no |
| 5 | `touch_rec_idx` | int64 | no |
| 6 | `touch_wall_ns` | int64 | no |
| 7 | `latency_ms` | int32 | no |
| 8 | `state_label` | string | no |
| 9 | `query_wall_ns` | int64 | no |
| 10 | `state_rec_idx` | int64 | yes |
| 11 | `state_age_ms` | int64 | yes |
| 12 | `state_trust` | string | yes |
| 13 | `state_gen` | int32 | yes |
| 14 | `best_bid_e4` | int32 | yes |
| 15 | `bid_qty_h` | int64 | yes |
| 16 | `best_ask_e4` | int32 | yes |
| 17 | `ask_qty_h` | int64 | yes |
| 18 | `mid2_e4` | int32 | yes |
| 19 | `spread_e4` | int32 | yes |
| 20 | `entry_ask_e4` | int32 | yes |
| 21 | `tick_e4` | int32 | yes |
| 22 | `maker_price_e4` | int32 | yes |
| 23 | `ask_delta_e4` | int32 | yes |
| 24 | `bid_delta_e4` | int32 | yes |
| 25 | `ask_le_threshold` | bool | yes |

#### `wick_support` columns

Sort key: `(ticker, period_end_ts)`

| # | column | type | null |
|--:|--------|------|------|
| 1 | `game_key` | string | no |
| 2 | `ticker` | string | no |
| 3 | `period_end_ts` | int64 | no |
| 4 | `open_bid_e4` | int32 | yes |
| 5 | `low_bid_e4` | int32 | no |
| 6 | `low_wall_ns` | int64 | no |
| 7 | `low_rec_idx` | int64 | no |
| 8 | `low_bid_qty_h` | int64 | no |
| 9 | `depth_bid_3_qty_h` | int64 | no |
| 10 | `depth_bid_5_qty_h` | int64 | no |
| 11 | `dwell_ms` | int64 | no |
| 12 | `dwell_end_reason` | string | no |
| 13 | `opp_ticker` | string | yes |
| 14 | `opp_best_ask_e4` | int32 | yes |
| 15 | `opp_ask_qty_h` | int64 | yes |
| 16 | `opp_state_age_ms` | int64 | yes |
| 17 | `opp_trust` | string | yes |
| 18 | `wick_depth_e4` | int32 | yes |
| 19 | `recovery_ms` | int64 | yes |
| 20 | `recovered` | bool | no |
| 21 | `n_events` | int32 | no |
| 22 | `n_untrusted_events` | int32 | no |
| 23 | `candle_yes_bid_low_e4` | int32 | yes |
| 24 | `low_matches_candle` | bool | yes |

