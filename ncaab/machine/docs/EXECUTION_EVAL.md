# Execution evaluation: hypothetical BUY 63c / SELL 69c, halftime -> first 2H media timeout (NCAAB)

Research only. No order was placed, nothing was submitted, no bot or collector was touched. This is the execution evaluation that spec section 5 (last paragraph) keeps separate from forecast scoring:
it says nothing about how good the SM halftime forecast is. A price touch or a favourable final score is **not** a fill; both are reported below only to show how far they overstate.
Written 2026-12-04. Code `ncaab/machine/execeval/` (`windows.py`, `make_jobs.py`, `hz_filter.py`, `evaluate.py`, `summarize.py`, `extras.py`, `run_all.sh`); outputs `docs/execution_eval/`.

## Bottom line
* Data coverage is good: 657 mapped NCAAB games with a halftime and a first-2H media-timeout time in the archive host's own clock, 655 with Kalshi book rows and 630 with trades inside the window; 466 (71 %) had a
  two-sided trusted book at halftime. The other 191 games had a one-sided 97-99c / 1-2c book (a decided game): nothing to trade, not a capture gap.
* Under the pre-specified rule (contracts whose mid at halftime is 60-70c: **83 games**, one contract each), a resting buy at 63c and sell at 69c completes a round trip in **37 %** of games (95 % CI 28-48 %) with
  trade-through-only fills and **48 %** (38-59 %) with touch fills, against **59 %** that merely touched both prices. A completed round trip nets **+5.2c per contract** (6.6c gross less 1.4c fees).
* The positions that do not complete are the problem: 28 of 59 entries (conservative) are filled and never exit inside the window; flattening them into the bid at the window end loses **16.6c** on average
  (96 % of them lose). Net per eligible game, closing at the window end: **-3.7c per contract (CI -6.7 to -1.1)** conservative, **-2.2c (-4.7 to +0.2)** optimistic. Holding to settlement instead: **+2.2c (-4.0 to +8.1)** /
  **+2.6c (-3.0 to +7.7)**: not distinguishable from zero, and it is a different (directional, full-game) bet whose per-position outcome is either about +37c or -63c.
* Verdict: no evidence that the 63/69 idea is profitable net of fees once fills are modelled; the intervals do not exclude a small positive result for the hold-to-settlement variant. Sample is 83 games
  (17 dates), one pass, rules fixed before looking, nothing tuned.

## Data and clocks
All Kalshi data comes from the hz-1 archive (`/var/lib/momento/archive-scratch/2026-27` plus the Storage Box copy `kalshi-archive/2026-27-cutover`, read-only pulls through the host; no AWS/S3 reads).
The capture exists for 2026-10-29..11-12 and 11-29..12-04 only (nothing was captured 11-13..11-28), which fixes the sample: 472 games in the first period, 185 in the second.
* **Window.** From the ESPN capture on the same host clock (`normalized/espn_plays`, `first_seen_ns`): `T0` = first sight of the period-1 `End Period` play (halftime start), `T1` = first sight of the first
  period-2 `OfficialTVTimeOut` (first 2H media timeout). 657 of 659 mapped games with plays have both (median window 22.2 min with the conservative end below). Because the archive polls NCAAB ESPN every 60 s
  (measured median 60.3 s) and ESPN itself publishes ~35-60 s after the play's wallclock, both times are late: the real events happened earlier. Using `T0` for the start is point-in-time safe (nothing is
  used before it was knowable); for the end the primary run uses `prev_poll_ns` of the timeout play (the last poll that did NOT yet contain it), so no fill after the true timeout is counted; the sensitivity run uses first sight (`--end seen`, median 23.2 min).
  The first 2H media timeout is the first period-2 `OfficialTVTimeOut`; the two games without one are excluded.
* **Book.** `normalized/topbook` (best bid/ask and quantity after every change, depth of the top 3 and 5 levels, `trust`); the state at `T0` is the last row at or before `T0` provided it is `TRUSTED` and both sides
  exist (a fault writes an `UNCERTAIN` row, so an old row with no later fault is still a valid, unchanged book). Median age of that row 1.4 s (p90 11.5 s). **Trades** `normalized/trades` (WS, price, count, `taker_side`).
* **Fees.** `KXNCAAMBGAME` is `quadratic_with_maker_fees`, multiplier 1 (Kalshi series API, one schedule entry since 2025-11-15). Formula exactly as the live bot's `apps/nba-001/src/account.rs::fill_fee_micros`:
  taker `0.07 x C x P x (1-P)`, maker `0.0175 x C x P x (1-P)`, rounded up, balance at cent precision (`FeeModel` `BalancePrecision::Cent`). Evaluated for a 100-contract order (e.g. 100 contracts at 63c: maker 0.408 -> $0.41,
  taker 1.632 -> $1.64: both reproduced by the bot's integer formula); the unrounded variant differs by 0.01c on round trips (5.189 vs 5.18). At one contract the cent rounding would dominate (a 1c maker fee on a 6c edge); results are per contract at 100-lot rounding.
  There is no fee on settlement.

## Pre-specified rules
* Unit: one contract of the YES market of one team in one game. Eligible: `mid` at `T0` in **60-70c** (chosen a priori around the two limit prices, not tuned; sensitivity 55-75). Two eligible contracts in one game cannot occur (the mids sum to ~100), so contracts = games; results are clustered by game anyway.
* Entry: limit BUY at 63c posted at `T0`. If the best ask is <= 63c it is marketable and fills as a **taker** at the ask (displayed size >= 100 in 96 % of those cases). Otherwise it rests.
* Exit: once filled, limit SELL at 69c posted immediately (marketable only if the bid is already >= 69: taker at the bid).
* Resting-order fill models (queue position is **unknown**; the book shows only the top level and level-3/5 totals):
  * **C conservative:** a resting order fills only when a trade goes strictly *through* its price (buy: a taker-sell below 63c; sell: a taker-buy above 69c). A touch never fills.
  * **Q visible-queue:** queue ahead = displayed size at our price when the book is at our price (0 when we improve the market), unknown (treated as through-only) when we are behind the touch; fills when trade volume at our price exceeds queue ahead + lot, or on any trade-through. Cancels ahead ignored. (In this sample Q is indistinguishable from C: every number matches to the cent, so only C is quoted below.)
  * **O optimistic:** a trade at our price or through it, or the opposite quote reaching our price, fills us at the front of the queue.
  Trade direction: `taker_side='no'` is a sell into the bid, `'yes'` a buy from the ask. 100 % fill of one lot is assumed once the condition holds (displayed depth at the levels is >= 100 contracts in 84-93 % of eligible books; through-volume is not size-checked beyond that).
* An exit that has not filled by `T1` leaves an open position: **(i) flatten** by selling into the best trusted bid at `T1` as a taker (no bid = worth 0), or **(ii) hold to settlement** (final score from the `End Game` play; 2 of 83 unknown).
* No latency, no market impact, one lot, no cancel/replace logic, no stop. Orders are assumed live at the instant `T0` is received.

## Coverage (how many games have usable book depth at those times)
| step | games |
|---|---|
| mapped NCAAB games with ESPN plays in the archive | 659 |
| with halftime + first 2H media timeout (window) | **657** (472 in 11-01..11-12, 185 in 11-29..12-04) |
| with any Kalshi book row in the window | 655 |
| with any trade in the window | 630 |
| with a two-sided TRUSTED book at halftime (both contracts) | **466** (323 of 472; 143 of 185) |
| remaining 191 games: one side empty (best bid 97-99c or best ask 1-2c) | no usable two-sided book (decided game), mid out of band |
| eligible (mid 60-70c at halftime) | **83** games (mid buckets of all 925 two-sided contracts: <=40c 416, 40-50 51, 50-55 28, 55-60 23, **60-70 83**, 70-75 33, 75-80 36, >80 255) |
Depth of the eligible books at halftime: median best bid 4 817 contracts, best ask 7 633, top-3 bid 10 324, top-3 ask 18 860, spread 1c; best ask >= 100 contracts in 93 % (bid 84 %). Depth is not the binding constraint for one lot; adverse selection is.

## Results (primary: window end = last poll before the timeout play, band 60-70c, 100-lot fee rounding)
Proportions with Wilson 95 % CI; means with 95 % CI from a 4 000-resample bootstrap over games (seed 7).
| | C conservative | O optimistic | naive touch (not a fill) |
|---|---|---|---|
| eligible games | 83 | 83 | 83 |
| entry filled | 59 = 71 % (61-80) | 62 = 75 % (64-83) | touched 63c: 75 % |
|  of which marketable taker at halftime | 26 | 26 | |
| round trip completed | **31 = 37 % (28-48)** | **40 = 48 % (38-59)** | touched 63 then 69: 59 % |
| exit rate given entry | 53 % (40-65) | 65 % (52-75) | touched 69c: 83 % |
| entry filled, exit not | 28 | 22 | |
| net per completed round trip (c/contract) | **+5.18 (4.99, 5.36)**: gross 6.61, fees 1.43 | +5.20 (5.05, 5.34) | |
| net per entry-only position, flat at `T1` (c) | -16.6 (-22.7, -11.1); 96 % lose | -17.7 (-23.4, -12.7) | |
| net per entry-only position, hold to settlement (c) | +0.9 (-17.0, +18.8) | +0.3 (-18.1, +18.5) | team won: 61 % of all eligible, 64 % of entry-only |
| **net per eligible game, flat at `T1` (c)** | **-3.68 (-6.65, -1.13)** | **-2.19 (-4.68, +0.16)** | |
| **net per eligible game, hold to settlement (c)** | **+2.25 (-3.95, +8.12)** | **+2.58 (-2.98, +7.70)** | |
Median entry wait over all filled entries is ~15 min of a ~22-min window (26 of the 59 fill instantly as takers, so resting entries fill late and leave little time to exit); median exit wait 6-7 min. All exits that completed were maker fills at 69c; 52 % of completed entries were taker fills at halftime (mean 61.7c).
Per-game rows: `docs/execution_eval/per_game_primary.csv` (83 rows: halftime book, outcomes, gross/fees/net under C and O). Other cuts by cohort: marketable-at-halftime (26 games) C flat -3.3c (-8.7, +1.3), resting bid (57 games) -3.9c (-7.6, -0.7);
period split (flat, C): 11-02..11-12 52 games -3.4c, 11-29..12-04 31 games -4.1c.

## Sensitivity
| run | eligible | C round trip | C net/game flat (CI) | O net/game flat (CI) | C hold (CI) |
|---|---|---|---|---|---|
| primary | 83 | 37 % | -3.68 (-6.65, -1.13) | -2.19 (-4.68, +0.16) | +2.25 (-3.95, +8.12) |
| band 55-75c | 141 | 31 % | -2.61 (-4.62, -0.75) | -1.44 (-3.25, +0.29) | +1.38 (-3.27, +5.85) |
| window end = first sight of the timeout (`--end seen`) | 83 | 40 % | -2.50 (-4.99, -0.29) | -1.90 (-4.48, +0.40) | +1.49 (-4.59, +7.30) |
The sign and size are stable; the optimistic model is never significantly positive.

## What this does and does not establish
* It estimates the realised economics of one mechanical rule under stated fill assumptions on 83 games from 17 dates; games, not the 1 314 contract rows, are the independent units. Dates cluster (five dates carry 8-10 eligible games each, 12 dates carry 1-7).
* The conservative fill model can understate maker fills (cancels ahead of us, partial-queue luck); the optimistic can overstate them (it ignores any queue). Truth lies between; real queue position needs our own order log, which does not exist.
* A 63c bid that is *not* marketable fills mostly because the price falls through it: those entries are adversely selected (the price that drops to 63 is the one that keeps falling), which is why entry-only positions lose 16.6c on a flat.
* Half-time clocks are receipt-based and 35-60 s late (see `LIVE_FEED.md`); a live implementation acting on the new poller's receipt would see the halftime state ~25 s earlier than this study's `T0`.
* Settlement outcomes come from the ESPN `End Game` score (2 of 83 eligible games without one are excluded from the hold columns, not from the flat ones). Hold-to-settlement mixes execution with the game result and is not an execution-quality measure.
* Not tested: other price pairs, a stop, queue-aware sizing above one lot, spreads/totals, the second 2H media timeout. The 63c/69c levels come from the owner's idea, not from this data; no level was optimised.

## Reproduce
Pull + filter (read-only, run on hz-1 under `nice`/`ionice` inside a 700 MB / 50 % CPU scope; `hz_filter.py` copies one hour of `topbook`/`trades` from the Storage Box, keeps only the listed tickers and times, deletes the copy), then locally:
`python execeval/windows.py RAW windows.json` -> `make_jobs.py` -> `hz_filter.py` (on hz-1) -> `run_all.sh EXEC_DIR 0000` -> `extras.py EXEC_DIR`. Local data: `~/MomentoArchive/ncaab/machine/exec_eval/` (1.9 GB filtered parquet, `eval.duckdb`, per-contract CSVs).
Side effect on hz-1: a transient `/var/tmp/ncaab-evalpull/` (filtered parquet + logs, 1.9 GB) existed during the run and was removed afterwards (the local copy is complete: 335 files); no service touched. The filter ran at load average ~5 on 4 cores without any collector error visible to it; the owner may prefer to do future pulls from the Storage Box directly.

## Latency sensitivity (added 2026-12-04)
`evaluate.py --latency-s N`: orders go live at `T0+N` s; eligibility (mid 60-70c) and the entry/exit state are taken from the book at `T0+N`; window end unchanged (primary rules, end=prev). N=0 reproduces the primary table. Net c/contract per eligible game, 95 % game-bootstrap CI.
| latency | eligible | C round trip | O round trip | C flat | O flat | C hold | O hold |
|---|---|---|---|---|---|---|---|
| 0 s | 83 | 37 % | 48 % | -3.68 (-6.65, -1.12) | -2.19 (-4.68, +0.16) | +2.25 (-3.95, +8.12) | +2.58 (-2.97, +7.70) |
| 30 s | 85 | 36 % | 49 % | -3.77 (-6.67, -1.15) | -2.02 (-4.65, +0.25) | +1.87 (-4.34, +7.66) | +2.63 (-2.83, +7.82) |
| 60 s | 86 | 37 % | 50 % | -3.78 (-6.63, -1.26) | -2.09 (-4.65, +0.17) | +0.74 (-5.46, +6.64) | +1.92 (-3.87, +7.06) |
| 120 s | 86 | 35 % | 48 % | -4.28 (-7.22, -1.63) | -2.45 (-5.04, -0.15) | +1.47 (-4.70, +7.46) | +3.39 (-2.01, +8.51) |
Latency up to two minutes does not change the conclusion: the flat result stays negative and the hold result stays indistinguishable from zero. Summaries: `docs/execution_eval/contracts_lat{0,30,60,120}_summary.json`. The second-timeout variant was not run.
