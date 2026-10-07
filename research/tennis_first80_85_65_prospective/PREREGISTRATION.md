# PREREGISTRATION - Tennis FIRST80 -> 85 / 65, prospective, SHADOW execution

| item | value |
|---|---|
| strategy version | `TENNIS_FIRST80_85_65_V1` (code version `tfx 1.0.0`) |
| **study start (UTC)** | **2026-10-07T01:16:55.302396Z** (first book observation at or after this instant = clean prospective sample) |
| freeze cut from git HEAD | `65179761a93a4756d6368c321bb4994cf9af82db` (the parent of the freeze commit) |
| freeze commit | recorded in `FREEZE_COMMIT.txt` and the git tag `tennis-first80-85-65-v1-freeze` (a commit cannot contain its own hash) |
| file hashes | `FREEZE.sha256` (this file, every `src/`, `tests/`, `tools/`, the vendored archive modules, the collector source hash) |
| frozen-parameter hash | `9fa6c551440a830f0bbff1d80f0b94eb46cc6782edd27a83682ddfdd15f9e3f8` (`tfx.config.frozen_hash()`) |

**Research / SHADOW only.** No order is ever sent. Nothing here changes NBA, NCAAB, FIRST78_67, FIRST80_40, live sizing or risk,
production order submission, or any existing dataset. Every fill is labelled `SHADOW`; `ACTUAL` exists only if a separate owner
instruction authorises live capital (then it is a NEW version).

This file is hashed before any prospective outcome exists. Once collection starts it is not edited. Any material change is a new
version, a new git hash and a new prospective sample (section 17).

---

## 1. Questions

1. Does FIRST80 have a genuine **structural** continuation effect (85 midpoint before 65 midpoint, midpoint only, no fills)?
2. Can an 80c **maker entry** actually capture it (a proven / queue-credible fill before the market escapes)?
3. At ~**1,250 contracts / $1,000**, how much of the structural edge survives real liquidity, queueing, fees and stop slippage?

The false result this study exists to prevent: *"the one-minute candle touched 80 and later had a 90 high, therefore the strategy won."*
A market that rockets through 80 without giving a realistic fill is **NO TRADE**. It is a signal, never strategy profit.

## 2. Honest disclosure: what was looked at before this freeze

Data-structure and measurement diagnostics only. **No FIRST80 outcome, no 79/80/85/65 touch statistic, no win rate and no EV was computed or viewed on any tennis data.**

1. Repository reconnaissance (`WAREHOUSE_RECON.md`): the Momento tennis warehouse holds ATP/WTA tour match-winner 1-minute candles and last-trade series 2025-06-18 -> 2026-09-12, **no L2, no order book, no sub-minute data, no taker side, no Challenger or ITF series**. It cannot answer the questions; prospective capture is required.
2. Kalshi public API shape: the six singles match-winner series, per-series `fee_type` (ATP/WTA tour `quadratic_with_maker_fees`; Challenger and ITF `quadratic`), event / market / milestone / `live_data` schemas.
3. **A 16-match timing calibration** comparing Kalshi's `occurrence_datetime` with the first / last trade minute (timing and volume only). Result: `occurrence_datetime` is NOT a usable start time (some matches ended before the stated time; ITF matches traded for hours before it). Hence the in-play gate in section 6.
4. The earlier exploratory tennis observation, including the **11-0 sequence**, was made outside this study with an unknown definition. It is `PRE_STUDY_EXPLORATORY`: excluded from every inference number, shown only as context.
5. The sibling basketball preregistration (`research/basketball_first80_85_65_engine/PREREGISTRATION.md`) was read for repository conventions (in-game-only touches, market not beginning above the line, no search around a consumed first touch, conservative candle ambiguity). **No basketball result informs any tennis parameter.**

## 3. Frozen strategy (not optimised, ever)

| item | value |
|---|---|
| entry region | 79c -> 80c; **maximum entry price 80c**; never pay above 80c |
| entry order | post-only (maker) BUY YES; rests at 79 and climbs to 80 (section 8) |
| target | resting maker SELL YES @ **85c**, placed immediately after every entry fill; structural target = YES midpoint >= 85 |
| stop | YES **midpoint <= 65**; execution = aggressive taker liquidation through the displayed bid book |
| nominal economics | 80 -> 85 = +5c; 80 -> 65 = -15c; **gross breakeven p0 = 15/20 = 75%** |
| not searched | entries 77/78/81/82, targets 84/86/87/90, stops 60/62/67/70, or any other threshold. Diagnostics (MAE ladders, flat stop-exit sensitivities) are descriptive and select nothing. |

## 4. Universe and metadata

* Series (singles match winners, two mutually exclusive YES markets per event): `KXATPMATCH`, `KXWTAMATCH`, `KXATPCHALLENGERMATCH`, `KXWTACHALLENGERMATCH`, `KXCHALLENGERMATCH`, `KXITFMATCH`, `KXITFWMATCH`, `KXDAVISCUPMATCH`, `KXUNITEDCUPMATCH`, `KXLAVERCUPMATCH`, `KXSIXKINGSMATCH`, `KXSIXKINGSSLAMMATCH`. Doubles, exhibitions, table tennis, pickleball and `KXATPGAME`/`KXWTAGAME` (derivative series) are out of scope.
* **Every** open event of those series is registered at discovery (no liquidity, price, tier or ITF filter). Events without exactly two distinct markets are logged `NONSTANDARD_EVENT` and not simulated.
* Descriptive fields (tour, tournament, tier, round, best-of, surface, names) come from Kalshi's raw milestone / event metadata and are stored verbatim; **tier / surface are derived at report time** (`classify.py`, mapping version in every report), so a mapping correction can never change a signal, fill or P&L. Rankings are not available from Kalshi and are not invented.

## 5. Data capture and the clean-sample boundary

* Capture reuses the Momento archive collector (`research/kalshi_archive`, Rust `momento-tape`): verbatim WebSocket frames (`orderbook_snapshot`, `orderbook_delta`, `trade`, `ticker`, `market_lifecycle_v2`) in an **append-only, hash-chained, zstd-block tape**, with sequence-gap detection, reconnect, REST/WS resnapshot, backpressure accounting and heartbeats. A separate tape stream (`rest`) records every `/live_data` poll verbatim (request-start and response-receive wall clocks) **and periodic full REST order-book snapshots** of every active ticker (every 600 s in play, 3,600 s before play; the collector itself snapshots only on (re)subscribe, so these are the independent recovery points required for restart). Each REST book is **reconciled** against the replayed book: a mismatch is declared only if the book was quiet (no change within +/- 0.5 s of the request); a busy book is counted `busy`, never convicted. A mismatch is the flag `BOOK_RECONCILE_MISMATCH` (an exclusion). Raw data is never rewritten.
* The study uses a **vendored, hash-pinned copy** of the archive Python modules (`src/vendor/momento_archive`, hashes in `VENDOR_SOURCE.sha256`) so the live working tree cannot alter a frozen study. The collector source tree hash is in `COLLECTOR_SOURCE.sha256`.
* **Clean sample = matches whose first book observation is at or after the study start.** Anything earlier is `PRE_STUDY_EXPLORATORY` (labelled in every ledger row, shown separately, never merged). If `FREEZE.json` is absent every observation is pre-study.
* Archive root `~/MomentoArchive/tennis-2026-27` (separate from the NBA/NCAAB archive): `tape/{kalshi,rest}/`, `registry/games/`, `metadata/{matches,series_fees,discovery,audit_missed}.jsonl` (append-only), `health/`, `alerts/`.

## 6. In-play gate (Kalshi `live_data`)

`GET /live_data/batch` (100 matches per request) for every registered match every 10 s, recorded verbatim. Explicit status vocabulary observed on the live API (2026-10-06): `PRE` = `not_started`; `LIVE` = `live` / `started` / `inprogress`; `INTERRUPT` = `interrupted` / `suspended` / `postponed` / `delayed` / `paused` (play halted: ineligible); `FINISHED` = `closed` (widget `finished`); `CANCELLED` = `cancelled`; anything else is `UNKNOWN` and **fails closed** (never assumed live). A crossing is classified with the last poll at or before it **and the first poll after it** (a label only; no decision uses the future):

`INPLAY_CONFIRMED` (last poll LIVE and <= 45 s old) | `PREMATCH` (PRE then PRE) | `INPLAY_BOUNDARY_UNCERTAIN` (PRE then LIVE: the crossing cannot be placed on either side of the first point) | `INTERRUPTED` | `LIVE_STATE_STALE` | `LIVE_STATE_UNAVAILABLE` | `POST_MATCH_OR_CANCELLED`.

## 7. Canonical FIRST80 (one match = at most one signal)

Units: prices e4 (1c = 100), `mid2 = best_bid + best_ask` (twice the midpoint, never rounded), `best_ask = 100 - best NO bid`.

1. The market must be observed from **before the match starts** (first poll PRE and within 300 s of the first book) and be a prospective match; otherwise no signal (`DISCOVERED_AFTER_START` / pre-study).
2. If the first decidable midpoint of **either** ticker is >= 79 the match is `STARTED_IN_REGION`: no signal and no search for a later touch by either player (Momento convention).
3. The candidate is the **first** time either ticker's midpoint rises from < 79 to >= 79 (`mid2 >= 15 800`), by receipt order. It is the only candidate: a recross, the opponent's later touch, another set or game never create a second.
4. A candidate whose phase class is `PREMATCH` is `PREMATCH_IN_REGION` (no signal). Any other class except `INPLAY_CONFIRMED`, a crossing across a book sequence gap (`CROSSING_ACROSS_DATA_GAP`), or a match without a pre-match observation, **consumes the match's candidate** and is logged but not simulated and not counted (`in_signal_primary = false`).
5. Decidable midpoint: book TRUSTED (replay generation intact) and both sides present and uncrossed; otherwise `MIDPOINT_UNAVAILABLE` (counted).
6. SIGNAL != TRADE: every candidate is a signal-ledger row; only a shadow fill is a strategy trade.
7. **Completeness.** A match enters any result only when it is OVER: the live feed said FINISHED / CANCELLED, or a market carries its `result`, or no event has arrived for 24 h (`ABANDONED_NO_EVENTS_24H`, counted). Until then it is `INCOMPLETE_PENDING` (a partial path would bias toward fast outcomes). Coverage and gap accounting stop at the end of the match: a later sequence fault on the shared subscription is not a gap of a finished match.
8. Market end: Kalshi `market_lifecycle_v2` `event_type` `determined` / `settled` (or any frame with a `result`) ends a market; `deactivated` is a pause, not an end.

## 8. Shadow execution model `SHADOW_QUEUE_V1`

Replays what a post-only maker bid, a resting 85 sell and a 65 taker stop would have done on the captured L2 and trade tape. Operational assumptions (not strategy parameters): submit 250 ms, cancel 250 ms (fills inside the window still count), TTL 600 s, retry spacing 1 s. Latency sensitivity (0 / 250 / 1000 / 2000 ms) is reported beside the primary.

* **Entry plan.** At the trigger submit BUY YES @ 79 (@ 80 if mid >= 80 already), size = requested contracts, post-only. When the midpoint first reaches >= 80 the unfilled remainder is **cancel-replaced at 80** (loses queue priority). Never above 80. If the price would cross the best ask at activation: `POST_ONLY_REJECT` (logged); the plan re-submits when the ask is above the bid price again, at most every 1 s. Every submit, ack, reject, amend, cancel request/effective, partial and full fill is logged with price, size and the queue-relevant book state.
* **Queue.** An order joins the BACK of the displayed level at its activation (`ahead` = displayed quantity at that price). A taker SELL print (`taker_side = no`) at a price **below** our bid fills us fully (the whole level was hit); a print **at** our price consumes `ahead` first, then fills us. Primary variant `PESSIMISTIC`: `ahead` shrinks only by prints at our price (cancellations are assumed to be behind us). `PRO_RATA` and `OPTIMISTIC` (every unexplained cancellation was ahead) are reported as bounds on the unknowable cancel placement. After a resync snapshot everything displayed at our price is ahead of us.
* **Target-before-fill.** Midpoint >= 85 before any fill -> cancel the entry, **NO TRADE** (`TARGET_REACHED_BEFORE_ENTRY_FILL`). With a partial fill the remainder is cancelled and only the filled quantity is a position; unfilled quantity is never backfilled and never earns hypothetical P&L. A fill that still arrives inside the cancel window after the abandonment (`CANCEL_RACE_FILL`) is a real hypothetical position but violates the no-trade rule: it is excluded from strategy trades and reported separately. Midpoint <= 65 before any fill -> `STOP_REACHED_BEFORE_ENTRY_FILL` (same treatment).
* **Rip-through.** No fill while the best bid went above 80 before the plan ended -> `RIP_THROUGH_80_NO_FILL` (a flag; NO TRADE). With one-minute candles only, an entry bar that originates below 80, reaches 80 and also reaches 85 is `ENTRY_TARGET_SAME_BAR_UNCONFIRMED`: no confirmed trade. Finer sequence proving the 80 fill before the escape overrides candle ambiguity; its absence leaves NO TRADE. `MISSED_WIN_NO_FILL` / `MISSED_LOSS_NO_FILL` = no strategy trade and the midpoint later reached 85-before-65 / 65-before-85.
* **Target.** After every entry fill an immediate resting SELL YES @ 85 for exactly that quantity (live 250 ms later; marketable at activation -> taker walk). It fills only on buyer prints at or through 85 after its queue. `TARGET_MID_REACHED_NO_FILL` is a separate flag: midpoint 85 is **not** a fill.
* **Stop.** Midpoint <= 65 with an open position: cancel targets and entry (acknowledged after the cancel latency), then SELL the remainder through the displayed YES bids **with no price floor**; liquidity already consumed is deducted on retries; an unfilled remainder retries on each book change for 300 s. The 65 trigger never implies a 65 fill. Stop VWAP, worst fill, bid depth, latency and slippage vs 65 are recorded.
* **Partial target then stop.** Contract-level P&L is quantity-weighted over the actual fills; the trade-level barrier label is separate (`PARTIAL_TARGET_THEN_STOP`).
* **Faults.** Book untrusted (sequence gap, reorder, corruption, disconnect): no fill or decision is credited inside the gap; flags `ENTRY_/TARGET_/STOP_SEQUENCE_UNCERTAIN`; recovery is the next snapshot.
* **Market end.** Remaining position settles at the Kalshi `result` (100 / 0, no fee); no result -> `SETTLEMENT_UNKNOWN` (no net P&L).

## 9. Samples and outcome definitions

* **Signal-primary** = prospective AND `INPLAY_CONFIRMED` AND no gap at the crossing. Structural statistics use it.
* **Execution-realistic** = signal-primary AND primary shadow (1,250 contracts, `PESSIMISTIC`, 250 ms) holds a strategy trade AND none of: `ENTRY_/TARGET_/STOP_SEQUENCE_UNCERTAIN`, `ORDERBOOK_GAP`, `STALE_BOOK`, `BAD_SEQUENCE_NUMBER`, `TRADE_FEED_GAP`, `CLOCK/TIMESTAMP_GAP`, `STRUCT_PATH_GAP`, `TRADE_SIDE_MISSING`, `SETTLEMENT_UNKNOWN`, `MIDPOINT_UNAVAILABLE` (>= 30 s), `TRADE_ON_UNTRUSTED_BOOK_NOT_CREDITED`, `BOOK_RECONCILE_MISMATCH`, AND resolved net P&L. Every excluded primary signal is counted under an explicit reason; nothing is silently discarded. `DUPLICATE_EVENT` is informational (the duplicate was not applied).
* **WIN** = every filled contract exited on the resting 85. **LOSS** = the 65 stop fired with zero contracts on the target (including `TARGET_MID_REACHED_NO_FILL_THEN_STOP`). Partial-target-then-stop and settlement-resolved trades are reported separately and are not forced into W/L.
* **Structural label** (midpoint only, from the trigger and from the structural 80): `85_BEFORE_65`, `65_BEFORE_85`, `NEITHER`, `UNCERTAIN` (a gap before a barrier).

## 10. Fees

Kalshi sports schedule, repository-verified (`strategies/nba/src/fees.rs`, `research/vital/bots/nba-001/FEES.md`): taker `0.07*M*C*P*(1-P)`; maker `0.0175*M*C*P*(1-P)` **only if the series `fee_type` is `quadratic_with_maker_fees`** (ATP and WTA tour today); `quadratic` (Challenger, ITF today) charges makers 0; each fill's fee rounded up to $0.000001; settlement carries no fee; any other type is `FEE_UNVERIFIED` (gross only). The fee type and multiplier are read per series at discovery time and stored with the match (`series_fees.jsonl`), so a later change never rewrites history. Gross and net P&L are always both reported. Net breakeven `p_BE_net = L / (W + L)` from the observed mean net winner and mean absolute net loser.

## 11. Statistics (single primary test)

**Primary:** the execution-realistic win rate (binary W/L) tested against **p0 = 75%** (exact one-sided binomial) and against **p_BE_net**, with 90% and 95% exact Clopper-Pearson intervals. Also reported: gross / net cents per contract (contract-weighted), return per dollar deployed, EV per filled trade, EV per signal including no-fills, EV per requested 1,250-contract opportunity, match-level percentile bootstrap (5,000 draws, seed 20261006) and a player-clustered bootstrap, player concentration. All other tables (tour, MAE, speed, microstructure, queue variants) are descriptive.
**Adverse selection:** P(target before stop) for all signals, filled, full-fill, partial-fill, no-fill.

## 12. Capacity

Independent shadow order sets at 250 / 500 / 750 / 1,000 / **1,250** / 1,500 / 2,000 contracts on the same captured tape (no extrapolation from headline volume), plus the three queue variants and the latency set at 1,250. 1,250 is never required for a signal to exist; fill fraction, time to 25/50/75/100%, queue ahead, displayed depth at 79/80/85 and exit capacity at 85 are measured.

## 13. Conclusion (decided by rule, in this order)

1. `INSUFFICIENT_DATA`: < 25 execution-realistic trades and < 100 primary signals.
2. `DATA_QUALITY_FAILURE`: data-quality exclusions > 25% of primary signals, or median book coverage < 90%.
3. `SUPPORTED`: >= 100 execution-realistic trades, net EV > 0, exact one-sided p vs `p_BE_net` < 0.05, and the 95% match-level bootstrap interval of net cents/contract above 0.
4. `EXECUTION_DESTROYS_STRUCTURAL_EDGE`: the structural 85-before-65 lower 90% CP bound > 0.75 but executable net EV <= 0 (or p vs breakeven >= 0.5).
5. `NO_EVIDENCE_OF_EDGE`: structural point estimate <= 0.75 and net EV <= 0.
6. `PROMISING_BUT_INCONCLUSIVE`: otherwise.

## 14. Checkpoints and conduct

Descriptive checkpoints at **N = 25, 50, 100, 200** execution-realistic filled trades (ordered by candidate time), each written once (`checkpoints/`) and never altered. The strategy is **never** changed at a checkpoint and the study does not stop early because early numbers look good, except for a safety / data-integrity failure. Tier results are descriptive: the best tier is not promoted into the primary strategy. Manual audit at every checkpoint: `audits/AUDIT_checkpoint_N.md` is generated automatically when a checkpoint is first reached, as a **seeded, category-stratified sample** (winners, losses, midpoint-85-no-fill, rip-throughs, missed winners and losers, partial entries and targets, stops with slippage, thin ITF, liquid ATP/WTA/Slam, same-minute cases, flagged / settled) so the audit cannot be only attractive winners; each case is inspected with `research/replay_tennis_first80 --market <ticker>`.

## 15. Invariants verified before any result is presented

No pre-freeze row in the prospective sample; no 79->90 candle counted as an 80->85 trade without proven sequence; 85-before-fill is NO TRADE; unfilled quantity never earns P&L; partial fills use actual quantity; midpoint 85 is not a target fill; the 65 trigger never assumes a 65 fill; shadow is never labelled actual; one canonical signal per match; data gaps are reported; aggregates reconcile exactly with the ledgers; no threshold optimised; the 11-0 sample outside; the freeze is intact; all tests pass; the study source contains no order or signing code. They are checked mechanically in `aggregate.check_invariants` / `study.static_invariants` and shown in `REPORT.md`.

## 16. Known limitations (stated, not hidden)

* SHADOW is a model: queue position after cancellations is unknowable (hence three variants; the primary is the conservative one). A feed that delivers prints late relative to book deltas could mis-credit a fill; the 250 ms latency margin is the only guard.
* `live_data` is polled every 10 s: crossings within one poll of the first point are `INPLAY_BOUNDARY_UNCERTAIN` and excluded (counted). The provider's own latency is unknown.
* Rate and shared-account limits: one extra WebSocket connection and about 1 request/second of public REST.
* Tier mapping is by tournament name and is approximate (unmapped names default by elimination and are flagged in `tier_detail`).
* Matches are not independent (players repeat); the primary unit is the match and a player-clustered bootstrap is reported.
* A laptop collector can miss time (sleep); gaps are detected, counted and excluded, never filled.

## 17. Amendments

After the freeze, any change to a file in `FREEZE.sha256` must be logged in `CHANGELOG_AFTER_FREEZE.md` with what changed, why, and whether any outcome statistic had been viewed (`FREEZE verify` flags unlogged changes). A change to any strategy-material item (sections 3, 7, 8, 9, 10, 13) is not an amendment: it is a **new version** with a new freeze, new git hash and a **new prospective sample**.
