# REPORT - Tennis FIRST80 -> 85 / 65 (prospective, SHADOW execution)

*Generated 2026-10-07T05:28:03Z from raw tape through 2026-10-07T05:19:30.064012Z.  Study start (UTC) **2026-10-07T01:16:55.302396Z**, freeze commit `2885cdb9a4e5e6bd7bf6f53a49063851cd2f3448` (cut from `65179761a93a4756d6368c321bb4994cf9af82db`), frozen-parameter hash `9fa6c551440a830f`.*

> RESEARCH / SHADOW only. No order is ever sent; every fill below is `SHADOW` (queue-model), never `ACTUAL`. PRE_STUDY_EXPLORATORY observations (including the earlier 11-0 sequence) are excluded from every number here.

## CONCLUSION: **INSUFFICIENT DATA**

- 0 execution-realistic trades (< 25) and 0 primary signals (< 100)

## ENTRY CLASS TABLE (the critical diagnostic; fills decided from information available at the entry decision only)

| Entry class | N | A/B: 85-before-65 (midpoint) | win rate (target fully filled / stop fired) | C: actual resting-85 fill before stop | net EV | net $ / signal |
|---|---|---|---|---|---|---|
| All FIRST80 signals | 0 | - | - | - | - | - |
| Actual (shadow-proven) filled | 0 | - | - | - | - | - |
|   Full filled | 0 | - | - | - | - | - |
|   Partial filled | 0 | - | - | - | - | - |
| No-fill RIP-THROUGH | 0 | - | - | - | - | - |
| No-fill, no escape (other) | 0 | - | - | - | - | - |
| Indeterminate (data fault in the entry window) | 0 | - | - | - | - | - |
| Pre-entry high-confidence fillable (no actual order) | 0 | - | - | - | - | - |

_INDETERMINATE exposure: no primary signals yet._

Full audit: see `FILL-CONDITIONING BIAS AUDIT` below and `FILL_CONDITIONING_AUDIT.md`.

## 1. PROSPECTIVE COVERAGE
| item | count |
|---|---|
| markets (matches) discovered with data, prospective | 361 |
| matches with book data | 361 |
| matches with live-state polls | 360 |
| matches fully captured (min-ticker book coverage >= 99%) | 100.0% of 361 |
| matches with gaps (coverage < 100%) | 1 |
| canonical signals (any eligibility), prospective | 14 |
| signal-primary (in-play confirmed) | 0 |
| entry FULL fills (primary shadow, 1,250) |  |
| entry any fill (strategy trades) |  |
| NO fills |  |

Dispositions of every prospective match: `INCOMPLETE_PENDING` 347, `MIDPOINT_UNAVAILABLE` 2, `SIGNAL_INELIGIBLE_DISCOVERED_AFTER_START` 2, `SIGNAL_INELIGIBLE_LIVE_STATE_UNAVAILABLE` 1, `STARTED_IN_REGION` 9

## 2. SIGNAL-LEVEL PATH (midpoint only; NOT a fill)
- N primary signals: **0**
- 85-before-65 structural rate from the trigger: n/a (n=0); counts {}
- from the structural 80 (mid reached 80 in 0 signals): n/a (n=0)
- rip-through rate (no fill and the market escaped above 80): n/a (n=0)
- same-minute target rate (the trigger's one-minute bar also reaches mid >= 85): n/a (n=0)

## 3. EXECUTION-REALISTIC (primary SHADOW: 1,250 contracts, pessimistic queue, 250 ms latency)
- execution-realistic filled trades: **0** (of 0 primary signals); wins 0, losses 0, partial-target-then-stop 0, settlement-resolved 0
- win rate (binary W/L): n/a (n=0)
- 90% CP n/a; net-breakeven p = n/a (avg net winner n/a, avg |net loser| n/a); vs net breakeven: n/a (n=0)
- target (resting 85) fill rate of filled: n/a (n=0); stop rate: n/a (n=0)
- P(structural 85 before 65 | filled): n/a (n=0)
- **P(actual 85 maker fill before 65 stop | entry fill)**: n/a (n=0)
- gross EV n/a c/contract, **net EV n/a c/contract**, return per $ deployed n/a, EV per filled trade $n/a
- net c/contract bootstrap 95%: match-level None; player-clustered None
- exclusions of the other primary signals: {}

## 4. CAPACITY - 1,250 CONTRACTS (~$1,000 at 80c)
- no data yet

## 5. RIP-THROUGH / MISSED TRADES (all are NO TRADE, zero strategy P&L)
| label | count |
|---|---|
| RIP_THROUGH_80_NO_FILL | 0 |
| TARGET_REACHED_BEFORE_ENTRY_FILL | 0 |
| MISSED_WIN_NO_FILL (no fill, then 85 before 65) | 0 |
| MISSED_LOSS_NO_FILL (no fill, then 65 before 85) | 0 |
| CANCEL_RACE_NO_TRADE_FILLS (reported, excluded) | 0 |

No-trade reasons: 

## 6. TOUR BREAKDOWN (descriptive; nothing here selects a rule)
- none yet

## 7. MICROSTRUCTURE
- signals: 0; see `ORDERBOOK_ANALYSIS.md` (observable repricing behaviour only; no mechanism asserted).
- first fill -> mid 85: n/a
- first fill -> resting-85 fill: n/a

## 8. CHECKPOINTS (frozen descriptively; the strategy is never altered at a checkpoint)
- no checkpoint reached (first at N = 25 execution-realistic filled trades)

## 9. INVARIANTS (section 48, mechanically checked)
| invariant | ok | detail |
|---|---|---|
| no_pre_study_row_in_primary_sample | PASS | 0 violations |
| one_canonical_signal_per_match | PASS | 14 signals / 14 matches |
| no_trade_created_after_target_reached_before_fill | PASS | 0 violations |
| target_reached_before_fill_is_no_trade | PASS |  |
| unfilled_quantity_never_generates_pnl | PASS |  |
| exits_never_exceed_filled_quantity | PASS |  |
| midpoint_85_not_treated_as_target_fill | PASS |  |
| stop_not_assumed_at_65 | PASS | 0 of 0 stops fill exactly at 65 (book-derived) |
| shadow_labelled_not_actual | PASS |  |
| pre_study_not_merged | PASS |  |
| coverage_dispositions_reconcile | PASS | 361 vs 361 |
| exec_sample_reconciles_with_ledger | PASS | 0 + exclusions == 0 primary signals |
| entry_classes_are_exhaustive_and_exclusive | PASS | 0 vs 0 |
| fill_evidence_classes_are_exhaustive_and_exclusive | PASS | 0 vs 0 primary signals |
| censored_outcomes_are_bounded_not_dropped | PASS | 0 actual fills = 0 resolved + 0 censored |
| entry_class_consistent_with_its_fields | PASS | 0 inconsistent rows |
| entry_class_uses_no_future_information_ASSERTED_BY_TESTS | PASS | ASSERTED, not computed from these ledgers: established by tests/test_fill_audit.py (stream truncated at the entry decision leaves every entry-side field unchanged on 40 random streams that include faults, resnapshots and side-less prints; identical-prefix winner / loser fixtures get identical classes). Re-run `tools/run_all.sh` (it runs the tests first) to re-establish it. |
| aggregate_reconciles_with_ledgers | PASS |  |
| freeze_intact | PASS | {"frozen": true, "changed": ["COLLECTOR_SOURCE.sha256", "VENDOR_SOURCE.sha256", "src/tfx/aggregate.py", "src/tfx/lifecycle.py", "src/tfx/match_engine.py", "src/tfx/pathtrack.py", "src/tfx/reports.py", "src/tfx/study.py", "src/vendor/momento_archive/config.py", "src/vendor/momento_archive/replay.py", "src/vendor/momento_archive/tables.py", "src/vendor/momento_archive/tape.py", "tests/helpers.py", "tests/test_stream.py", "tools/DEPLOY.md"], "missing": [], "added": ["src/tfx/fillability.py", "src/tfx/fillaudit.py", "src/tfx/reconcile_exploratory.py", "tests/test_fill_audit.py", "tests/test_fill_review.py", "tests/test_reconcile_exploratory.py", "tools/make_archiver_secret.sh"], "unlogged": []} |
| no_order_or_signing_code_in_study_source | PASS |  |
| frozen_parameters_hash | PASS | 9fa6c551440a830f0bbff1d80f0b94eb46cc6782edd27a83682ddfdd15f9e3f8 |
| all_tests_pass | PASS | {"passed": 238, "failed": 0, "exit": 0} |

## 10. PRE_STUDY_EXPLORATORY (context only)
- 0 matches / 0 signals observed before the freeze timestamp; labels {}. PRE_STUDY_EXPLORATORY: shown for context only, never merged into any inference.

_CONCLUSION is one of: SUPPORTED | PROMISING BUT INCONCLUSIVE | NO EVIDENCE OF EDGE | EXECUTION DESTROYS STRUCTURAL EDGE | INSUFFICIENT DATA | DATA QUALITY FAILURE (rule: PREREGISTRATION s13)._

## FILL-CONDITIONING BIAS AUDIT

> **No strategy verdict is issued by this section.** The conclusion is set only by the preregistered rule (REPORT.md) and stays `INSUFFICIENT_DATA` until the preregistered checkpoint has enough resolved PRIMARY trades. Everything below is diagnostic.

Question: does conditioning on 'we were filled at 80' select weak paths and losers (the basketball pattern: no-fill rip-throughs win ~99%, retrospectively 'high-confidence 80 fills' win 60-64%)? Three probabilities are kept apart: **A** P(85 before 65 | signal), **B** P(85 before 65 | actual fill), **C** P(resting 85 FILLS before the stop | actual fill). **C is the deployable one.**

### Entry classes (decided from information available at the entry decision only)

| Entry class | N | A/B: 85-before-65 (midpoint) | win rate (target fully filled / stop fired) | C: actual resting-85 fill before stop | net EV | net $ / signal |
|---|---|---|---|---|---|---|
| All FIRST80 signals | 0 | - | - | - | - | - |
| Actual (shadow-proven) filled | 0 | - | - | - | - | - |
|   Full filled | 0 | - | - | - | - | - |
|   Partial filled | 0 | - | - | - | - | - |
| No-fill RIP-THROUGH | 0 | - | - | - | - | - |
| No-fill, no escape (other) | 0 | - | - | - | - | - |
| Indeterminate (data fault in the entry window) | 0 | - | - | - | - | - |
| Pre-entry high-confidence fillable (no actual order) | 0 | - | - | - | - | - |

_INDETERMINATE exposure: no primary signals yet._

_Why a pre-entry class exists at all: for historical / fallback data with no order, fillability must be judged from pre-entry evidence only. In this prospective L2 pipeline every primary signal has an actual (shadow) order, so the `PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE` row is empty BY CONSTRUCTION and the pre-entry model is calibrated against fills instead._

### 1. Did the fill classifier use future information?

**Method.** Every classification or exclusion that touches the fill was traced to the information it uses and to the time that
information exists. A fillability decision may use only what is available at or before the entry decision; the only later quantity
allowed is an actual (shadow-engine) fill, which is itself decided causally.

| # | what | used later information? | finding / action |
|---|---|---|---|
| F1 | **Shadow fill** (`lifecycle.on_trade`): a resting order fills only from prints at or through its price AFTER it went live, behind its queue | no: event-time ordered; the fill uses events up to the fill | **clean.** Proved by `tests/test_fill_audit.py`: stopping the stream at the entry decision leaves every entry-side field unchanged (60 random streams with sequence faults, resnapshots and side-less prints; amendment 8 closed a same-nanosecond tie that this found); identical-prefix winner / loser fixtures get identical fills |
| F2 | Order activation, post-only check, queue ahead, cancel on 85 / 65 / TTL | no: book and mid at the decision instant | clean |
| F3 | **Pull-back fills.** The 80 bid stays live until 85 / 65 / TTL, so a market that escapes above 80 and later falls back through 80 fills it | not a bias: it is a real fill of a real resting order | **kept and now measured**: `fill_phase` = `PRE_ESCAPE` vs `POST_ESCAPE_PULLBACK` (known at the fill) so the basketball mechanism, if present, is visible instead of hidden |
| F4 | **Data-quality exclusion window** (`_signal_flags`) | **YES.** The window ended at `_t_resolved`, built from the stop time, the 85 / 65 times and the final fill = the OUTCOME time. A long loser has more exposure to a gap than a quick winner, so exclusion was outcome-dependent | **FIXED (amendment 6).** Faults inside the ENTRY window (trigger -> first fill / plan end) make the class `INDETERMINATE` (information available to the decision). Faults after the fill censor the OUTCOME only: the trade stays, bounded, and a censoring-by-outcome table is published. Old behaviour: whole window to resolution, dropped silently into one bucket |
| F5 | Structural `UNCERTAIN` label (gap before a barrier) | YES, same cause (resolution time) | **bounded** in every structural proportion (lower: uncertain as 65-first; upper: as 85-first) |
| F6 | Drop of trades with no resolved P&L | YES (long positions more often unresolved) | **censored + bounded**, counted, never dropped |
| F7 | `rip_through_flag` / `RIP_THROUGH_NO_FILL` | partition of NO-FILL signals only, by an observed event (best bid > 80 while our order was live) | acceptable: it never gates a fill; it is the definition of the class |
| F8 | **Candle-only fallback** (`candle_only_class`, `naive_candle_outcome`: 'an entry bar that also reaches 85 is unconfirmed') | **YES, by construction**: it removes only fast winners (the bar's own high >= 85 is an outcome) while keeping slow paths and losers | **never used for inclusion or inference**; reported only in AMBIGUITY_REPORT. A historical candle win rate 'with same-bar entries removed' (context/) is therefore biased DOWN and must not be read as an executable estimate |
| F9 | Live-state eligibility (`classify_time` looks at the next poll) | uses a later poll, but only about whether play had started, never price | a label, price-independent: no outcome leak |
| F10 | Match completeness gate | uses end-of-match state | outcome-independent for the headline sample (every match eventually completes); prevents the opposite bias (judging unfinished paths). It DID bias the first-N checkpoints toward short matches: see F14 |
| F11 | `PRE_ENTRY_*` fillability class (new, `fillability.py`) | **no**: only features at or before the trigger (table below) | **clean by test**; validated (never fitted) against actual fills in the calibration table |
| F12 | **Fills credited from PRINTS only** (`lifecycle.on_trade`): a displayed sell at or below our live bid (or a displayed bid at or above our live 85 sell) with no print never fills a shadow order | not look-ahead; a MODEL OMISSION found in review: a collapse with no prints gives NO FILL ($0) where one 50-lot print gives a $-236.74 loss, so the no-fill group can hide would-be losers (and an 85 sell crossed by a new bid never fills) | **primary UNCHANGED (section 8 is frozen; changing it is a VERSION decision for the owner).** Amendment 8 adds a `CROSS_AWARE` SENSITIVITY order on the same stream and diagnostic counters on every signal (section 2b) so the size of the omission is measured, not argued |
| F13 | **The adverse-selection verdict** (`no-fill minus fill`, section 2 before amendment 8) | **flawed test**: in a driftless world with NO information it printed 'EVIDENCE OF MAKER ADVERSE SELECTION' (+36.9 pp, 95% [30.4, 43.3], 262 simulated signals) because a market that escapes up never fills a bid | **REPLACED** by a null-calibrated post-fill drift (zero for any driftless midpoint), mark-outs and fill-by-latency tables. The old gap is kept, labelled as the mechanical cost of passive entry |
| F14 | **Checkpoints vs the completeness gate** | a match enters the results only when over, so a short match completes before a long one with an EARLIER candidate: a checkpoint written then over-selects short matches | **FIXED (amendment 8):** a checkpoint is written only when no unresolved signal has a candidate time at or before the N-th trade's |
| F16 | **CROSS_AWARE queue rule and the drift verdict's blind spot** (re-review of 50f8312) | the sensitivity subtracted a never-shrinking queue, so it credited nothing where the level was deep; the drift D starts 1 s after the fill and cannot see the repricing that causes a bid fill | **FIXED (amendment 9):** effective-ahead rule for the main CROSS_AWARE (stale rule kept as a stricter variant); drift renamed post-reference, immediate fill impact and entry-price mark-outs added, power and excluded fills stated. The PRIMARY queue is unchanged (frozen) and a diagnostic counts levels that emptied while it still waited |
| F15 | **Excluded-share (DATA_QUALITY_FAILURE) and conclusion censoring guard** | the share still used the old outcome-window flags; the guard compared a win-rate bound with an uncensored breakeven and protected only the positive verdict | **FIXED (amendment 8):** the share is INDETERMINATE + censored; the guard bounds NET EV and protects BOTH directions |


Feature table for the pre-entry classifier:

| FEATURE | TIMESTAMP | AVAILABLE BEFORE/AT ENTRY? |
|---|---|---|
| history_s | <= trigger | YES |
| t_since_le{75,77,78}_s (up-velocity) | <= trigger | YES |
| n_quote_updates_{5,10,30}s | <= trigger | YES |
| spread_c | = trigger | YES |
| bid_depth_best / bid79 / bid80 / ask_depth3 | = trigger | YES |
| sell_through_30s (taker sells at <= 80c) | <= trigger | YES |
| buy_30s | <= trigger | YES |
| order resting? (shadow order live time) | trigger + submit latency (decided at trigger) | YES |
| queue ahead at activation | order live time (book at that instant) | YES |
| actual / shadow fill print | after entry: this IS the fill (causal; the exchange-ack analogue) | YES |
| later decline back through 80 | after entry | **NO (never used)** |
| eventual stop / target | after entry | **NO (never used)** |
| future low / future candles | after entry | **NO (never used)** |
| prints at 80 AFTER the trigger (as evidence of fillability) | after entry | **NO (never used)** |

### 2. Maker adverse selection

The old test (P(85 first | no fill) - P(85 first | fill)) is **not** evidence of adverse selection: a driftless world with no information at all produces it (the up-escapes are the no-fills by construction). Two things are measured instead. **Post-reference drift D** is calibrated against that null: **E[mid at the first 85/65 barrier - mid displayed 1 s after the fill] = 0 for any driftless midpoint, whatever the selection into fills**. It is blind to the first second, so the **immediate fill impact** is shown separately (its null is NOT zero: it is the selection into fills). The verdict is descriptive and re-evaluated at every run: read it at the checkpoints (25 / 50 / 100 / 200 fills), not as a hypothesis test with a preserved error rate.

- **Verdict: INSUFFICIENT_DATA (needs >= 10 actual fills with a post-fill reference and an observed barrier; have 0)**
- post-reference drift D: n/a (n=0); fills used 0 of 0 (no reference 0; reference but no observed barrier 0, whose last mid sits n/ac from their reference on average; barrier already reached at the reference, counted as exactly 0: 0)
- power: sd n/ac, se n/ac, minimum detectable drift at 80% power n/ac (the decisive range is about +/-1c: D cannot adjudicate before roughly 1,000 fills)
  - fill before the market ever left our bid: n/a (n=0)
  - pull-back fill after an escape above 80: n/a (n=0)
- **immediate fill impact** = reference mid (1 s after the fill) minus our entry price: n/a (n=0), against half the displayed spread n/a (n=0) (negative = the mid already sits below our entry price one second after the fill); net EV, not this, carries the economic verdict
- win-rate excess vs the continuous benchmark (ref - 65)/20 (approximate, ignores overshoot): n/a (n=0)
- P(85 before 65 | actual fill) n/a (n=0); | no fill n/a (n=0); | rip-through n/a (n=0)
- fill probability by where the signal went (descriptive, mechanical: a 65-first path must trade down through 80): P(fill | 85_BEFORE_65) = n/a (n=0); P(fill | 65_BEFORE_85) = n/a (n=0)

Post-fill mark-outs (mid at fill + h minus a baseline; negative = the market moved against the maker). Baseline 1: **our entry price** (net of the spread the maker captured). Baseline 2: the mid displayed 1 s after the fill (impact complete; zero in expectation for a driftless world). The mid AT the fill event is not used: whether the consumed level's delta precedes or follows the trade frame is unknown. **Descriptive: about twenty intervals are shown, none corrected for multiplicity, so about one in twenty can exclude 0 by chance; the fixed-horizon marks are the better-powered selection check (sd 1-2c), the net-EV bootstrap the economic one.**

| vs | horizon | all fills | fill before escape | pull-back fill |
|---|---|---|---|---|
| entry price | 1s | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| entry price | 5s | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| entry price | 30s | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| entry price | 60s | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| reference mid (+1 s) | 5s | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| reference mid (+1 s) | 30s | n/a (n=0) | n/a (n=0) | n/a (n=0) |
| reference mid (+1 s) | 60s | n/a (n=0) | n/a (n=0) | n/a (n=0) |

Fills by latency after the trigger (the 600 s TTL is frozen and unchanged; this shows how much comes from late pull-back fills):

| fill latency | fills | win rate | net c/contract | post-reference drift D | 30 s mark-out (vs +1 s) |
|---|---|---|---|---|---|
| <=10 s | 0 | - | - | - | - |
| 10-30 s | 0 | - | - | - | - |
| 30-60 s | 0 | - | - | - | - |
| 60-120 s | 0 | - | - | - | - |
| 120-600 s (TTL) | 0 | - | - | - | - |

Path metrics measured from the TRIGGER with identical definitions in every group:

| group | n | MFE from trigger (c) | MAE from trigger (c) | time to 85 (s) | time to 65 (s) |
|---|---|---|---|---|---|
| actual fills | 0 | n/a | n/a | n/a | n/a |
| no-fill (all) | 0 | n/a | n/a | n/a | n/a |
| rip-through | 0 | n/a | n/a | n/a | n/a |

**Pull-back mechanism** (fills before the market ever left our bid vs fills after it escaped above 80 and fell back through):

| fill phase | N | A/B 85-before-65 | win rate | C: target before stop | net EV | net $/signal |
|---|---|---|---|---|---|---|
| PRE_ESCAPE | 0 | - | - | - | - | - |
| POST_ESCAPE_PULLBACK | 0 | - | - | - | - | - |

### 2b. Print-only PRIMARY beside the quote-cross sensitivities (the primary is frozen and unchanged)

The primary credits a resting order from PRINTS only. A quote crossing our price is evidence that the market repriced through the level, not proof that our order was filled, so the CROSS variants are prespecified sensitivities on the SAME raw stream and are never merged into the primary. Actual exchange fill acknowledgements would supersede both inferences; no order is sent in this study, so none exist.

- no signals with sensitivity data yet.

### 3. Entry velocity: attractive-and-fillable, or attractive because it escapes?

Decided signals only. `p_fill` = ACTUAL_FILL share; `p_rip` = RIP_THROUGH share. If fast approaches have a low `p_fill` and a high structural rate, the effect is the escape itself (B); if `p_fill` stays high and fills keep the rate, it is fillable (A).

**pre_t_since_le75_s**
| bucket | n | p_fill | p_rip | 85-before-65 (all) | 85-before-65 (fills) | win rate (fills) | net c/contract (fills) |
|---|---|---|---|---|---|---|---|
| <10 s (jump from <=75) | 0 | - | - | - | - | - | - |
| 10-30 s | 0 | - | - | - | - | - | - |
| 30-120 s | 0 | - | - | - | - | - | - |
| >=120 s (slow / never <=75 in 300 s) | 0 | - | - | - | - | - | - |

**pre_t_since_le78_s**
| bucket | n | p_fill | p_rip | 85-before-65 (all) | 85-before-65 (fills) | win rate (fills) | net c/contract (fills) |
|---|---|---|---|---|---|---|---|
| <5 s | 0 | - | - | - | - | - | - |
| 5-15 s | 0 | - | - | - | - | - | - |
| 15-60 s | 0 | - | - | - | - | - | - |
| >=60 s | 0 | - | - | - | - | - | - |

**pre_n_quote_updates_30s**
| bucket | n | p_fill | p_rip | 85-before-65 (all) | 85-before-65 (fills) | win rate (fills) | net c/contract (fills) |
|---|---|---|---|---|---|---|---|
| 0-9 updates | 0 | - | - | - | - | - | - |
| 10-29 | 0 | - | - | - | - | - | - |
| >=30 | 0 | - | - | - | - | - | - |

**pre_sell_through_30s**
| bucket | n | p_fill | p_rip | 85-before-65 (all) | 85-before-65 (fills) | win rate (fills) | net c/contract (fills) |
|---|---|---|---|---|---|---|---|
| 0 contracts | 0 | - | - | - | - | - | - |
| 1-624 | 0 | - | - | - | - | - | - |
| >=625 (half the size) | 0 | - | - | - | - | - | - |

**struct_t80_s**
| bucket | n | p_fill | p_rip | 85-before-65 (all) | 85-before-65 (fills) | win rate (fills) | net c/contract (fills) |
|---|---|---|---|---|---|---|---|
| mid >=80 at once | 0 | - | - | - | - | - | - |
| <5 s | 0 | - | - | - | - | - | - |
| 5-30 s | 0 | - | - | - | - | - | - |
| >=30 s | 0 | - | - | - | - | - | - |

### 4. Fast-candle audit (signals whose trigger minute also reaches 85 / 87 / 90)

A high-90 candle is NOT rejected and NOT accepted by itself: the engine's event chronology decides. 'valid entry' = ACTUAL_FILL (order live before the move AND a proven fill before it left).

| bar | signals | order live before mid 85 | filled before mid 85 | full | partial | no fill | indeterminate | target filled | executable win | valid entry |
|---|---|---|---|---|---|---|---|---|---|
| bar high >= 85 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | n/a (n=0) |
| bar high >= 87 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | n/a (n=0) |
| bar high >= 90 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | n/a (n=0) |

### 5. Pre-entry classifier calibration (validated against ACTUAL fills; never fitted)

| pre-entry class | n | P(actual fill) | 85-before-65 |
|---|---|---|---|
| PRE_ENTRY_HIGH_CONFIDENCE_FILLABLE | 0 | n/a (n=0) | n/a (n=0) |
| PRE_ENTRY_LOW_CONFIDENCE | 0 | n/a (n=0) | n/a (n=0) |
| INDETERMINATE | 0 | n/a (n=0) | n/a (n=0) |
- fill-rate difference HIGH - LOW: n/a pp

### 6. Censoring (outcomes hidden after the fill are bounded, never dropped)

- actual fills 0, censored 0 (n/a); censored by structural label {} vs uncensored {}
- A gap or an unresolved settlement AFTER the fill hides the outcome; such trades are kept and bounded, never dropped. If the censored share differs by outcome, exclusion would have been outcome-dependent (this table shows it).
- **net EV per contract with every censored outcome bounded**: resolved only n/ac; worst case n/ac .. best case n/ac (0 resolved, 0 censored). lower = every censored position expires worthless; upper = every censored position settles at 100; fees already paid are charged in both. A conclusion that a censored outcome could flip is not drawn.

**INDETERMINATE exposure** (an entry-window data fault; duration-dependent, so its share is shown by structural label and by entry-window length, and every class share is bounded by treating all INDETERMINATE signals as in / out of the class):

- INDETERMINATE 0 of 0 signals (n/a)

| structural label | signals | INDETERMINATE | share |
|---|---|---|---|
| 85_BEFORE_65 | 0 | 0 | - |
| 65_BEFORE_85 | 0 | 0 | - |
| UNCERTAIN | 0 | 0 | - |
| NEITHER | 0 | 0 | - |

| entry window (trigger -> first fill / plan end) | signals | share INDETERMINATE |
|---|---|---|
| <=10 s | 0 | - |
| 10-60 s | 0 | - |
| 60-300 s | 0 | - |
| >300 s | 0 | - |

| class | share if no INDETERMINATE belongs to it | share if all do |
|---|---|---|
| ACTUAL_FILL | n/a | n/a |
| RIP_THROUGH_NO_FILL | n/a | n/a |
| NO_FILL_OTHER | n/a | n/a |

### 7. Net breakeven (observed economics: entry + target + taker-stop fees, actual slippage, partial fills)

- trade level: avg net winner n/a, avg |net loser| n/a, **p_BE_net = n/a**
- contract level (counts partial exits): n/a per contract exited on the target, n/a per contract exited on the stop, **p_BE_net = n/a**
- ACTUAL-fill win rate (trade count, clean wins / clean losses; 0 other resolved trades are outside it and bounded in the tables above) n/a (n=0)
- vs the TRADE-level breakeven: n/a
- vs the CONTRACT-level breakeven: n/a

### 8. Reconciliation of the exploratory 19-3 sample (kept OUT of every number above)

**INSUFFICIENT_DATA.** The 22 exploratory observations are not in the repository (searched the repo, ROLLER reports, logs and earlier session transcripts) and the tennis tape starts 2026-10-07 03:50Z. To audit them I need the 22 records: ticker (or match + date) and the recorded outcome. Put them in `context/exploratory_22.csv` (`ticker,recorded_outcome[,notes]`) and run `python -m tfx.reconcile_exploratory`, which rebuilds each one from Kalshi's public print tape with the SAME causal rules as the engine and classifies it ACTUAL_EXECUTABLE_TRADE / CREDIBLE_SHADOW_TRADE / RIP_THROUGH_NO_FILL / INSUFFICIENT_DATA (prints carry no queue, so a fill can only be credited when a sell print traded THROUGH our price, which is queue-independent).

### Conclusions (the five questions)

1. **Is the 19-3 observation mostly genuine executable trades?** UNANSWERED: the 22 records are not available (section 8).
2. **Do actual 80 fills preserve the FIRST80 continuation effect?** INSUFFICIENT DATA (only 0 actual fills; a verdict needs >= 25).
3. **Does maker adverse selection materially reduce the signal?** INSUFFICIENT_DATA (needs >= 10 actual fills with a post-fill reference and an observed barrier; have 0)
4. **Does the strategy remain positive EV after actual fees and slippage?** INSUFFICIENT DATA (no resolved actual fills).
5. **Is the prospective methodology free of retrospective fill-selection bias?** **Fill DETERMINATION: yes, free of retrospective fill-selection bias** (causal print-driven fills; the entry classification is unchanged when every later event is removed; identical-prefix winners and losers get identical classes). **Sample EXCLUSION was NOT free of it before amendment 6** (the data-quality window ended at the outcome time); it is now split into entry-side (decides fillability) and position-side (censors the outcome, bounded), and amendment 8 moved the excluded-share and the conclusion guard onto the same outcome-free clock. Candle-only fallbacks are biased by construction and are not used for inference. **Two known model limits remain and are measured, not hidden:** the primary fill model credits prints only (a quote-driven cross is not a fill in it; section 2b sizes the omission with a CROSS_AWARE sensitivity, and changing the primary is a version decision), and the pull-back fills are real and are reported by latency.

_This audit tries to kill the strategy: no number above is used to change 80 / 85 / 65, the order type, or the target / stop logic._

