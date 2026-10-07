# REPORT - Tennis FIRST80 -> 85 / 65 (prospective, SHADOW execution)

*Generated 2026-10-07T03:52:27Z from raw tape through None.  Study start (UTC) **2026-10-07T01:16:55.302396Z**, freeze commit `2885cdb9a4e5e6bd7bf6f53a49063851cd2f3448` (cut from `65179761a93a4756d6368c321bb4994cf9af82db`), frozen-parameter hash `9fa6c551440a830f`.*

> RESEARCH / SHADOW only. No order is ever sent; every fill below is `SHADOW` (queue-model), never `ACTUAL`. PRE_STUDY_EXPLORATORY observations (including the earlier 11-0 sequence) are excluded from every number here.

## CONCLUSION: **INSUFFICIENT DATA**

- 0 execution-realistic trades (< 25) and 0 primary signals (< 100)

## 1. PROSPECTIVE COVERAGE
| item | count |
|---|---|
| markets (matches) discovered with data, prospective | 0 |
| matches with book data | 0 |
| matches with live-state polls | 0 |
| matches fully captured (min-ticker book coverage >= 99%) | n/a of 0 |
| matches with gaps (coverage < 100%) | 0 |
| canonical signals (any eligibility), prospective | 0 |
| signal-primary (in-play confirmed) | 0 |
| entry FULL fills (primary shadow, 1,250) |  |
| entry any fill (strategy trades) |  |
| NO fills |  |

Dispositions of every prospective match: 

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
| one_canonical_signal_per_match | PASS | 0 signals / 0 matches |
| no_trade_created_after_target_reached_before_fill | PASS | 0 violations |
| target_reached_before_fill_is_no_trade | PASS |  |
| unfilled_quantity_never_generates_pnl | PASS |  |
| exits_never_exceed_filled_quantity | PASS |  |
| midpoint_85_not_treated_as_target_fill | PASS |  |
| stop_not_assumed_at_65 | PASS | 0 of 0 stops fill exactly at 65 (book-derived) |
| shadow_labelled_not_actual | PASS |  |
| pre_study_not_merged | PASS |  |
| coverage_dispositions_reconcile | PASS | 0 vs 0 |
| exec_sample_reconciles_with_ledger | PASS |  |
| aggregate_reconciles_with_ledgers | PASS |  |
| freeze_intact | PASS | {"frozen": true, "changed": ["COLLECTOR_SOURCE.sha256", "VENDOR_SOURCE.sha256", "src/tfx/match_engine.py", "src/tfx/reports.py", "src/vendor/momento_archive/config.py", "src/vendor/momento_archive/replay.py", "src/vendor/momento_archive/tables.py", "src/vendor/momento_archive/tape.py", "tests/helpers.py", "tests/test_stream.py", "tools/DEPLOY.md"], "missing": [], "added": ["tools/make_archiver_secret.sh"], "unlogged": []} |
| no_order_or_signing_code_in_study_source | PASS |  |
| frozen_parameters_hash | PASS | 9fa6c551440a830f0bbff1d80f0b94eb46cc6782edd27a83682ddfdd15f9e3f8 |
| all_tests_pass | PASS | {"passed": 110, "failed": 0, "exit": 0} |

## 10. PRE_STUDY_EXPLORATORY (context only)
- 358 matches / 0 signals observed before the freeze timestamp; labels {}. PRE_STUDY_EXPLORATORY: shown for context only, never merged into any inference.

_CONCLUSION is one of: SUPPORTED | PROMISING BUT INCONCLUSIVE | NO EVIDENCE OF EDGE | EXECUTION DESTROYS STRUCTURAL EDGE | INSUFFICIENT DATA | DATA QUALITY FAILURE (rule: PREREGISTRATION s13)._
